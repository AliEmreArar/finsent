"""xAI Grok provider: disclosure sentiment, pattern interpretation and social
(X / web) sentiment via Grok's server-side search tools.

* Sentiment / interpretation use ``POST /v1/chat/completions`` with a strict
  JSON schema (``response_format``).
* Social sentiment uses ``POST /v1/responses`` with the ``x_search`` (and
  optionally ``web_search``) tools plus ``text.format`` structured output, so
  the answer is schema-valid JSON and the cited posts come back as
  ``url_citation`` annotations.

Any API failure falls back to the lexicon analyzer for sentiment, so a run
never stops because the LLM is unavailable.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import requests

from .comment import flaws as comment_flaws, retry_note
from .lexicon import LexiconAnalyzer
from .llm import LANGUAGE_RULES, PATTERN_SYSTEM, SENTIMENT_SYSTEM, disclosure_prompt
from .schema import PATTERN_JSON_SCHEMA, SENTIMENT_JSON_SCHEMA, SentimentResult

log = logging.getLogger(__name__)

API_BASE = os.environ.get("XAI_BASE_URL", "https://api.x.ai/v1")

SOCIAL_SYSTEM = """Borsa İstanbul için piyasa duygusu analistisin. Arama araçlarıyla, verilen hisse hakkında verilen dönemde yazılmış
gönderileri ve haberleri bul ve yatırımcıların ne konuştuğunu özetle. Yalnızca borsada işlem gören şirketle (hisse kodu ve
şirket adı) ilgilen, aynı sözcüğün ilgisiz kullanımlarını at; açık reklamı, botları ve ücretli tanıtımı ("VIP grup",
"sinyal kanalı") sayma.

summary: Türkçe 3-4 tam cümle. Önce genel hava (ağırlık olumlu mu, olumsuz mu, konuşan az mı), sonra en çok konuşulan iki
üç konu, biliniyorsa tarihleriyle. X'teki yorum kanıt değildir: "konuşuluyor", "öne sürülüyor" diye aktar, doğrulanmış bilgi
gibi yazma. Kişi ve kurumlar hakkındaki suçlamaları yalnızca "iddia" sözcüğüyle aktar ve kişi adı yazma.
score: -1 (çok olumsuz) ile +1 (çok olumlu) arası. label: genel ton. bullish_share / bearish_share: görüş bildiren gönderiler
içinde yükseliş ve düşüş bekleyenlerin kabaca payı (0..1).
themes: 2-6 kısa Türkçe konu başlığı, her biri birkaç kelime.
notable_posts: en çok 5 temsil edici ve bilgi veren gönderi, bağlantısıyla (url); text alanına gönderinin ne dediğini tek
Türkçe cümleyle yaz. Küfür, hakaret ve içi boş övgü içerenleri, yapay zekâ hesaplarının (@grok gibi) yanıtlarını alma.
Dönemde gönderi bulamadıysan post_volume "none" olsun ve summary bunu açıkça söylesin; eski gönderileri güncelmiş gibi aktarma.
Metne kaynak işareti, köşeli ya da açılı parantezli etiket koyma; bağlantılar yalnızca url alanlarına yazılır.

""" + LANGUAGE_RULES

# What a search may spend is said in the prompt: ``max_tool_calls`` does not bound it (sent 3, the
# model searched 6 times; sent 5, it searched 21 times), and the API bills every post it fetches.
SOCIAL_BUDGET = ("Arama bütçen: toplam en çok {searches} arama, her aramada en çok 10 gönderi (limit 10). "
                 "Bütçe bitince elindekiyle yaz.")
# The read's search plan. At low effort the model stopped after two searches (13 posts) and missed
# half of what was talked about; told which searches to make, it uses its budget without thinking long.
SOCIAL_PLAN = ("Arama planı: önce #{symbol} için en yeni gönderileri, sonra en çok etkileşim alanları ara; ardından şirket adıyla "
               "bir arama yap ve öne çıkan bir iki konuyu kodla birlikte ayrıca ara. Tek aramayla yetinme.")

SOCIAL_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "label": {"type": "string", "enum": ["positive", "negative", "neutral", "mixed"]},
        "score": {"type": "number"},
        "bullish_share": {"type": "number"},
        "bearish_share": {"type": "number"},
        "post_volume": {"type": "string", "enum": ["none", "low", "medium", "high"]},
        "summary": {"type": "string"},
        "themes": {"type": "array", "items": {"type": "string"}},
        "notable_posts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "url": {"type": "string"},
                               "stance": {"type": "string", "enum": ["bullish", "bearish", "neutral"]}},
                "required": ["text", "url", "stance"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["label", "score", "bullish_share", "bearish_share", "post_volume", "summary",
                 "themes", "notable_posts"],
    "additionalProperties": False,
}

# Which Borsa İstanbul stocks X talks about most (host_social): one call, seeded with our own
# candidates. X search returns samples of up to ten posts a query and no counts, so the order is
# an impression from a few dozen posts; the prompt says so to the model and the page to the reader.
DISCOVER_SYSTEM = """Borsa İstanbul için sosyal medya gözlemcisisin. X aramasıyla, verilen dönemde X'te en çok konuşulan Borsa İstanbul
hisselerini bul ve en çok konuşulandan aza doğru sırala.

Nasıl ara: önce genel aramalarla dönemin gündemini çıkar (#bist100, #borsa, "hisse", "tavan", "taban", "bilanço", "bedelsiz",
"halka arz" gibi sözcükler; hem en yeni hem en çok etkileşim alan gönderiler). Gönderilerde tekrar tekrar geçen hisse kodlarını
ve şirket adlarını say. Türkiye'de hisse kodu X'te çoğunlukla # ile yazılır (#THYAO); aramalarında bunu kullan.
Sonra öne çıkan kodları birlikte arayarak ("#AAAAA OR #BBBBB OR #CCCCC") sıralamayı sına.

Kurallar:
- Yalnızca Borsa İstanbul'da işlem gören hisse senetleri. Endeks (XU100, XBANK), döviz, altın, kripto, fon, VİOP sözleşmesi ve
  yabancı hisse sayılmaz.
- symbol: hissenin BIST kodu, büyük harfle ve .IS olmadan (THYAO). Kodu bir gönderide görmediysen o hisseyi listeye alma;
  kod uydurma.
- Reklamı, botları ve ücretli tanıtımı ("VIP grup", "sinyal kanalı", aynı metni yineleyen hesaplar) sayma. Bir hisse yalnızca
  böyle gönderilerde geçiyorsa listeye alma.
- Liste gönderileri (işlem hacmi, para girişi, yatırımcı sayısı, tavan ve taban listeleri) tek başına bir hisseyi konuşulan
  yapmaz: bir hisse yalnızca böyle listelerde geçiyorsa volume "low" olsun ve hakkında görüş yazılan hisselerin arkasında
  kalsın.
- Aynı hesabın art arda paylaşımlarını tek gönderi say.
- Yalnızca verilen dönemde yazılmış gönderileri say; eski gönderileri güncelmiş gibi aktarma.
- En çok {max_stocks} hisse. Azını bulduysan azını yaz; listeyi doldurmak için hisse ekleme.

Her hisse için:
- name_seen: gönderilerde geçen şirket adı (kısa).
- volume: gördüğün gönderi yoğunluğu (high: dönemin gündeminde, çok sayıda ayrı hesap yazıyor; medium: düzenli konuşuluyor;
  low: birkaç gönderi).
- posts_seen: aramalarında bu hisseyi anan ve saydığın gönderi sayısı (kabaca; tahmin yürütme, gördüğünü yaz).
- stance: konuşanların ağırlıklı beklentisi.
- reason: neden konuşulduğunu anlatan tek Türkçe cümle (haber, fiyat hareketi, bilanço, iddia). X'teki yorum kanıt değildir:
  "konuşuluyor", "öne sürülüyor" diye aktar; kişi ve kurumlar hakkındaki suçlamaları yalnızca "iddia" sözcüğüyle aktar ve
  kişi adı yazma. Al, sat, tut önerisi ve hedef fiyat yazma.
- example_urls: bu hisseyi anan, dönemde yazılmış temsil edici bir ya da iki gönderinin bağlantısı
  (https://x.com/.../status/...). Yapay zekâ hesaplarının (@grok gibi) yanıtlarını örnek gösterme.
note: aramanın sınırını tek cümleyle söyle (hafta sonu, az gönderi, sayımın kabalığı gibi).
Metne kaynak işareti, köşeli ya da açılı parantezli etiket koyma; bağlantılar yalnızca example_urls alanına yazılır.

""" + LANGUAGE_RULES

DISCOVER_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "stocks": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "name_seen": {"type": "string"},
                "volume": {"type": "string", "enum": ["low", "medium", "high"]},
                "posts_seen": {"type": "integer"},
                "stance": {"type": "string", "enum": ["bullish", "bearish", "mixed", "neutral"]},
                "reason": {"type": "string"},
                "example_urls": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["symbol", "name_seen", "volume", "posts_seen", "stance", "reason", "example_urls"],
            "additionalProperties": False}},
        "note": {"type": "string"},
    },
    "required": ["stocks", "note"],
    "additionalProperties": False,
}

# Grok's answers now and then carry its own citation tags inside a text field
# (<grok type="render_inline_citation" citation_id="19" />): 2 of 21 stored reads had them, and the
# page showed them as text. They are taken out of every string of a search answer before it is kept.
MARKUP = re.compile(r"\s*</?grok\b[^>]*>")


def strip_markup(value):
    """A search answer without Grok's citation tags: every string of it, at any depth."""
    if isinstance(value, str):
        return MARKUP.sub("", value).strip() if "<" in value else value
    if isinstance(value, list):
        return [strip_markup(v) for v in value]
    if isinstance(value, dict):
        return {k: strip_markup(v) for k, v in value.items()}
    return value


BRIEF_SYSTEM = """Borsa İstanbul piyasa stratejistisin. Web ve X aramasıyla, verilen günde Türkiye hisse senedi piyasasını (BIST 100) neyin
hareket ettirdiğini ve yatırımcıların ne konuştuğunu özetle: makro ve politika haberleri (TCMB, enflasyon, kur), küresel
etkenler, sektör hareketleri ve öne çıkan hisseler. Yalnızca bulduğunu yaz; bulamadığın bir şeyi uydurma.

summary: Türkçe 3-4 tam cümle. İlk cümle günün sonucudur (endeks ne yaptı, hangi seviyede kapandı); sonraki cümleler bunun
nedenini ve yatırımcının bundan ne anlaması gerektiğini söyler. Yükselen ve düşen hisse sayısı ya da işlem hacmi
yazarsan hangi hisselerin sayıldığını da yaz ("BIST 100'de 41 hisse yükseldi", "borsa genelinde işlem hacmi"): sayfada
yanındaki kart borsanın tümünü sayıyor, ikisi karışmasın.
mood: genel risk iştahı.
drivers: en çok 4 madde, her biri tek tam cümle: önce etken, sonra yatırımcı için ne anlama geldiği ("TCMB faizi sabit
tuttu; bu, banka hisselerindeki faiz baskısının süreceği anlamına geliyor").
sectors_in_focus: öne çıkan sektörlerin Türkçe adları.
stocks_in_focus: BIST kodları (.IS olmadan) ve her biri için tek cümlelik Türkçe gerekçe (reason).
risks: en çok 3 madde, her biri tek tam cümle.

""" + LANGUAGE_RULES

BRIEF_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "mood": {"type": "string", "enum": ["risk_on", "risk_off", "neutral", "mixed"]},
        "drivers": {"type": "array", "items": {"type": "string"}},
        "sectors_in_focus": {"type": "array", "items": {"type": "string"}},
        "stocks_in_focus": {
            "type": "array",
            "items": {"type": "object",
                      "properties": {"symbol": {"type": "string"}, "reason": {"type": "string"}},
                      "required": ["symbol", "reason"], "additionalProperties": False},
        },
        "risks": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "mood", "drivers", "sectors_in_focus", "stocks_in_focus", "risks"],
    "additionalProperties": False,
}


class GrokError(RuntimeError):
    pass


class GrokClient:
    def __init__(self, api_key: str | None = None, timeout: float = 300, max_retries: int = 3):
        self.api_key = api_key or os.environ.get("XAI_API_KEY", "")
        if not self.api_key:
            raise GrokError("XAI_API_KEY is not set")
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {self.api_key}",
                                     "Content-Type": "application/json"})

    def post(self, path: str, body: dict) -> dict:
        delay = 2.0
        for attempt in range(1, self.max_retries + 2):
            try:
                resp = self.session.post(f"{API_BASE}{path}", json=body, timeout=self.timeout)
            except requests.RequestException as e:
                if attempt > self.max_retries:
                    raise GrokError(f"network error: {e}") from e
                time.sleep(delay)
                delay *= 2
                continue
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code in (408, 409, 429, 500, 502, 503, 504) and attempt <= self.max_retries:
                wait = float(resp.headers.get("retry-after", delay))
                log.warning("xAI HTTP %s, retry %d in %.0fs", resp.status_code, attempt, wait)
                time.sleep(wait)
                delay *= 2
                continue
            raise GrokError(f"xAI HTTP {resp.status_code}: {resp.text[:300]}")
        raise GrokError("xAI retries exhausted")

    def chat_json(self, model: str, system: str, user: str, schema: dict, name: str,
                  temperature: float | None = None) -> tuple[dict, dict]:
        body = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": name, "schema": schema, "strict": True}},
        }
        if temperature is not None:
            body["temperature"] = temperature
        # A reasoning model at its own effort spent about two minutes on one interpretation; "low" gives the
        # same text in about 12 s. FINSENT_LLM_EFFORT: low (default) | medium | high; anything else leaves it out.
        effort = os.environ.get("FINSENT_LLM_EFFORT", "low").lower()
        if effort in ("low", "medium", "high") and "non-reasoning" not in model:
            body["reasoning_effort"] = effort
        try:
            data = self.post("/chat/completions", body)
        except GrokError as e:
            if "reasoning_effort" not in body or "HTTP 400" not in str(e):
                raise
            body.pop("reasoning_effort")        # a model that takes no effort setting: ask again without it
            data = self.post("/chat/completions", body)
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            raise GrokError("structured output truncated")
        return json.loads(choice["message"]["content"]), data.get("usage", {})

    def search_json(self, model: str, system: str, user: str, schema: dict, name: str,
                    tools: list[dict], max_tool_calls: int = 4, effort: str | None = None) -> tuple[dict, list[dict], dict]:
        body = {
            "model": model,
            "instructions": system,
            "input": [{"role": "user", "content": user}],
            "tools": tools,
            "max_tool_calls": max_tool_calls,
            "text": {"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
        }
        # ``effort``: low | medium | high; None leaves the model at its own (the API echoes "high").
        if effort in ("low", "medium", "high") and "non-reasoning" not in model:
            body["reasoning"] = {"effort": effort}
        try:
            data = self.post("/responses", body)
        except GrokError as e:
            if "reasoning" not in body or "HTTP 400" not in str(e):
                raise
            body.pop("reasoning")               # a model that takes no effort setting: ask again without it
            data = self.post("/responses", body)
        if data.get("error"):
            raise GrokError(str(data["error"]))
        text, citations = None, []
        for item in data.get("output", []):
            if item.get("type") != "message":
                continue
            for c in item.get("content", []):
                if c.get("type") == "output_text":
                    text = c.get("text")
                    for a in c.get("annotations") or []:
                        if a.get("type") == "url_citation" and a.get("url"):
                            citations.append({"url": a["url"], "title": a.get("title") or a["url"]})
        if text is None:
            raise GrokError("no output_text in response")
        seen, unique = set(), []
        for c in citations:
            if c["url"] not in seen:
                seen.add(c["url"])
                unique.append(c)
        return strip_markup(json.loads(text)), unique, data.get("usage", {})


def usage_cost_usd(usage: dict) -> float | None:
    ticks = usage.get("cost_in_usd_ticks")
    return round(ticks / 1e10, 4) if ticks else None


SOCIAL_SEARCHES = 5                    # the detailed read's search budget, named in its prompt (5 x 10 posts: $0.25 at most)
# One stock read four ways on 2026-12-06 (KTLEV, the same window and budget): the model's own effort
# 101 s, 33 posts, dated facts and six topics; medium 85 s, 37 posts, as good; low 14 s, 13 posts,
# two searches, half the topics and a wrong date; low with the search plan 17 s, 28 posts, the
# topics there but fewer dated facts. A scheduled read has the time, so it stays at the model's
# own effort; the page's "Şimdi ara" must answer before its visitor gives up and uses low
# (backend/src/Services/GrokClient.php).
SOCIAL_EFFORT = "default"


def social_effort() -> str | None:
    """The reasoning effort of the scheduled detailed read: FINSENT_SOCIAL_EFFORT, low | medium |
    high; any other value ("default", the default) leaves the model at its own."""
    effort = os.environ.get("FINSENT_SOCIAL_EFFORT", SOCIAL_EFFORT).strip().lower()
    return effort if effort in ("low", "medium", "high") else None


class GrokAnalyzer:
    provider = "xai"

    def __init__(self, model: str, search_model: str | None = None, fallback: LexiconAnalyzer | None = None,
                 client: GrokClient | None = None, max_workers: int = 4):
        self.model = model
        self.search_model = search_model or model
        self.fallback = fallback
        self.client = client or GrokClient()
        self.max_workers = max_workers
        self.cost_ticks = 0                    # what the scoring calls of this analyzer cost so far (xAI's own count, 1e10 ticks a dollar)
        self.calls = 0
        self.asked_again = 0                   # disclosures whose comment broke a rule and was asked for once more

    def spent(self, usage: dict) -> None:
        self.calls += 1
        self.cost_ticks += int((usage or {}).get("cost_in_usd_ticks") or 0)

    # --- disclosure sentiment ---------------------------------------------------------
    # Scored at temperature 0: the same notice asked twice changed its label in 2 of 20 cases at the model's own
    # setting (2026-12-06), and a label that depends on the hour a row was scored is no measurement.
    def analyze(self, text: str, symbol: str | None = None, subject: str | None = None, company: str | None = None) -> SentimentResult:
        user = disclosure_prompt(text, symbol, subject, company)

        def ask(note: str = "") -> dict:
            data, usage = self.client.chat_json(self.model, SENTIMENT_SYSTEM, user + note,
                                                SENTIMENT_JSON_SCHEMA, "disclosure_sentiment", temperature=0)
            self.spent(usage)
            return data

        try:
            data = ask()
            notes = comment_flaws(data.get("rationale"), text, company)
            if notes:                          # a rule of the comment was broken (comment.py): asked once more, the breaks named
                again = ask(retry_note(notes))
                self.asked_again += 1
                if len(comment_flaws(again.get("rationale"), text, company)) < len(notes):
                    data = again
            return SentimentResult(**data, provider=self.provider, model=self.model).settle()
        except (GrokError, ValueError, KeyError, TypeError) as e:
            if self.fallback is None:
                raise
            log.warning("Grok sentiment failed (%s); using lexicon fallback", e)
            return self.fallback.analyze(text)

    def analyze_batch(self, items: list[dict]) -> list[SentimentResult]:
        """Score up to ~25 disclosures in one request (same rubric, one result per id).

        Items: [{"id", "text", "symbol"?, "subject"?}]. Missing or malformed results fall back
        to single scoring, so the output always has one result per input, in order."""
        item_schema = {**SENTIMENT_JSON_SCHEMA,
                       "properties": {"id": {"type": "string"}, **SENTIMENT_JSON_SCHEMA["properties"]},
                       "required": ["id", *SENTIMENT_JSON_SCHEMA["required"]]}
        schema = {"type": "object", "properties": {"results": {"type": "array", "items": item_schema}},
                  "required": ["results"], "additionalProperties": False}
        payload = [{"id": str(it["id"]), "symbol": it.get("symbol"), "company": it.get("company"), "subject": it.get("subject"),
                    "text": it["text"][:3000]} for it in items]
        user = ("Aşağıdaki bildirimlerin her birini aynı ölçütle, birbirinden bağımsız puanla. Her id için tam bir sonuç "
                "döndür ve id değerlerini aynen koru. Kısa tut: en çok 2 key_points (her biri birkaç kelime) ve rationale "
                "olarak en çok 20 kelimelik tek tam cümle.\n" + json.dumps(payload, ensure_ascii=False))
        by_id: dict[str, SentimentResult] = {}
        try:
            data, usage = self.client.chat_json(self.model, SENTIMENT_SYSTEM, user, schema, "disclosure_sentiment_batch", temperature=0)
            self.spent(usage)
            for r in data.get("results", []):
                rid = str(r.pop("id", ""))
                try:
                    by_id[rid] = SentimentResult(**r, provider=self.provider, model=self.model).settle()
                except (ValueError, TypeError):
                    continue
        except (GrokError, ValueError, KeyError, TypeError) as e:
            log.warning("Grok batch failed (%s); scoring items one by one", e)
        return [by_id.get(str(it["id"])) or self.analyze(it["text"], it.get("symbol"), it.get("subject"), it.get("company")) for it in items]

    def analyze_many(self, items: list[dict]) -> list[SentimentResult]:
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            return list(pool.map(
                lambda it: self.analyze(it["text"], it.get("symbol"), it.get("subject"), it.get("company")), items))

    def interpret_patterns(self, symbol: str, patterns: list[dict], disclosures: list[dict]) -> dict:
        user = json.dumps({"symbol": symbol, "patterns": patterns, "recent_disclosures": disclosures},
                          ensure_ascii=False, default=str)
        data, _ = self.client.chat_json(self.search_model, PATTERN_SYSTEM, user, PATTERN_JSON_SCHEMA,
                                        "pattern_insight")
        data["model"] = self.search_model
        return data

    # --- social sentiment (X + web) ------------------------------------------------------
    def social_sentiment(self, symbol: str, company: str | None, start: date, end: date,
                         include_web: bool = False, max_tool_calls: int = 3,
                         effort: str | None = None, max_searches: int = SOCIAL_SEARCHES) -> dict:
        """One stock's detailed read. ``effort`` None = FINSENT_SOCIAL_EFFORT (``social_effort``);
        ``max_searches`` is the budget the prompt names (0: no budget sentence)."""
        tools = [{"type": "x_search", "from_date": start.isoformat(), "to_date": end.isoformat()}]
        if include_web:
            tools.append({"type": "web_search"})
        who = f"#{symbol} / ${symbol}" + (f" ({company})" if company else "")
        user = (f"Hisse: {who}, Borsa İstanbul. Dönem: {start.isoformat()} - {end.isoformat()}. "
                "Bu dönemde X'te (ve gerekiyorsa haberlerde) bu hisse hakkında ne konuşuluyor?")
        if max_searches > 0:
            user += "\n" + SOCIAL_PLAN.format(symbol=symbol) + "\n" + SOCIAL_BUDGET.format(searches=max_searches)
        data, citations, usage = self.client.search_json(
            self.search_model, SOCIAL_SYSTEM, user, SOCIAL_JSON_SCHEMA, "social_sentiment",
            tools, max_tool_calls=max_tool_calls, effort=social_effort() if effort is None else effort)
        data["score"] = max(-1.0, min(1.0, float(data["score"])))
        tool_usage = usage.get("server_side_tool_usage_details", {})
        return {**data, "citations": citations, "provider": self.provider, "model": self.search_model,
                "posts_fetched": tool_usage.get("x_posts_fetched"), "searches": tool_usage.get("x_search_calls"),
                "cost_usd": usage_cost_usd(usage)}

    def discussed(self, start: date, end: date, asked: str, hints: dict | None = None,
                  max_stocks: int = 12, max_searches: int = 10, effort: str | None = "low") -> dict:
        """Which Borsa İstanbul stocks X talks about most in a window: one seeded search call.
        ``asked`` is the sentence that names the day and the session ("bugün 4 Aralık 2026 Cuma;
        son seans bugün"); ``hints`` our own candidates by kind. The answer is as the model gave
        it: the caller checks every code against the stocks that trade (``host_social.validate``)."""
        tools = [{"type": "x_search", "from_date": start.isoformat(), "to_date": end.isoformat()}]
        user = (f"Dönem: {start.isoformat()} - {end.isoformat()} ({asked}). "
                "Bu dönemde X'te en çok hangi Borsa İstanbul hisseleri konuşuluyor?")
        if hints:
            user += ("\n\nBizim verimiz (son seans): " + json.dumps(hints, ensure_ascii=False) + "\n"
                     "Bu liste yalnızca ipucudur: kodları birlikte arayarak hangilerinin X'te gerçekten konuşulduğunu sına. "
                     "Listede olup X'te konuşulmayan hisseyi alma; listede olmayıp çok konuşulan bir hisse görürsen onu da ekle.")
        user += "\n" + SOCIAL_BUDGET.format(searches=max_searches)
        data, citations, usage = self.client.search_json(
            self.search_model, DISCOVER_SYSTEM.replace("{max_stocks}", str(max_stocks)), user,
            DISCOVER_JSON_SCHEMA, "x_most_discussed", tools, max_tool_calls=max_searches, effort=effort)
        tool_usage = usage.get("server_side_tool_usage_details", {})
        return {"stocks": data.get("stocks") or [], "note": data.get("note") or "", "citations": citations,
                "model": self.search_model, "posts_fetched": tool_usage.get("x_posts_fetched"),
                "searches": tool_usage.get("x_search_calls"), "cost_usd": usage_cost_usd(usage)}

    def market_brief(self, day: date, index_move: dict | None = None, max_tool_calls: int = 6) -> dict:
        user = (f"Tarih: {day.isoformat()}. Borsa İstanbul (BIST 100) bu gün nasıl kapandı, neler "
                "etkiledi ve yatırımcılar neyi konuşuyor?")
        if index_move:
            user += f" Bizim verimiz: {json.dumps(index_move, ensure_ascii=False)}"
        tools = [{"type": "web_search"},
                 {"type": "x_search", "from_date": (day - timedelta(days=1)).isoformat(),
                  "to_date": day.isoformat()}]
        data, citations, usage = self.client.search_json(
            self.search_model, BRIEF_SYSTEM, user, BRIEF_JSON_SCHEMA, "market_brief", tools,
            max_tool_calls=max_tool_calls)
        return {**data, "citations": citations, "model": self.search_model,
                "cost_usd": usage_cost_usd(usage)}
