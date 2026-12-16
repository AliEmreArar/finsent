"""Claude-backed sentiment analysis and pattern interpretation.

Structured outputs (``output_config.format``) guarantee schema-valid JSON.
Requests opt into server-side refusal fallbacks (``fallbacks="default"``), and
any API failure degrades to the lexicon analyzer so a pipeline run never stops
because the LLM is unavailable.
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor

import anthropic

from .comment import flaws as comment_flaws, retry_note
from .lexicon import LexiconAnalyzer
from .schema import PATTERN_JSON_SCHEMA, SENTIMENT_JSON_SCHEMA, SentimentResult

log = logging.getLogger(__name__)

# The prompts are Turkish because their output is read by Turkish readers as written: a model told in English to
# "write in Turkish" produced clipped, translated-sounding text. The JSON schemas and their English enum values are
# unchanged (they are parsed). The PHP copies are in backend/src/Services/GrokClient.php and ClaudeClient.php.

# How every Turkish field is written; closes each prompt below and those in grok.py.
LANGUAGE_RULES = """Dil kuralları (Türkçe yazdığın bütün alanlar için):
- Doğal, gündelik ama özenli bir Türkçeyle ve tam cümlelerle yaz; telgraf gibi kesik cümleler ve isim yığınları kurma.
- İngilizceden çevrilmiş gibi duran kalıplardan kaçın. Girdideki İngilizce alan adlarını ve etiketleri (bullish, positive,
  rank_pct, p_beat, decile, reliability, strength, risk_on gibi) metne taşıma; ne anlama geldiğini Türkçe söyle. "Etiket",
  "skor", "AUC", "örneklem dışı", "sıra korelasyonu" gibi iç kavramlardan da söz etme: "olumlu bulunan bildirim", "geçmişte
  bu sıradaki hisseler endeksi on seferin altısında geçti" de.
- Yerleşik Türkçe terimi kullan (destek, direnç, hareketli ortalama, işlem hacmi, bedelsiz, geri alım, aşırı alım).
  RSI, MACD, Bollinger bandı gibi gösterge adlarını çevirme; adıyla yaz ve ilk geçtiği yerde yarım cümleyle açıkla
  ("RSI 63: fiyat hızlı çıkmış ama aşırı alım sayılan 70'in altında").
- Bir sayının ne olduğunu değiştirme: hissenin kendi getirisi ile endekse göre getirisi ayrı şeylerdir; girdide hangisi
  yazıyorsa onu söyle.
- Sayıları Türkçe yaz: ondalık virgül, binlik nokta, yüzde işareti başta (%7,1), para birimi sonda (318,50 TL);
  eksi değerleri "%2 geriledi" ya da "eksi %2" diye yaz, "%-2" yazma. Tarihleri "5 Aralık" biçiminde yaz.
- Okur finans eğitimi almamış sıradan bir yatırımcıdır. Al, sat, tut önerisi ve hedef fiyat verme; kanıtı anlat.
- Şemadaki İngilizce seçenekli alanları (label, bias, mood, event_type, stance gibi) şemadaki değerlerle aynen doldur."""

SENTIMENT_SYSTEM = """Borsa İstanbul'u izleyen bir finans analistisin. Şirketlerin KAP'ta (Kamuyu Aydınlatma Platformu) yayımladığı, çoğu
Türkçe olan bildirimleri okur ve bildirimin şirketin hisse fiyatına olası etkisini pay sahibinin gözünden değerlendirirsin.

score: +1 = açıkça değer yaratan haber (büyük bir sözleşme, beklentinin belirgin üstünde kâr, bedelsiz sermaye artırımı);
0 = fiyatı ilgilendirmeyen rutin ya da idari duyuru; -1 = açıkça değer yok eden haber (büyük zarar, iflas başvurusu,
düzenleyici kurum yasağı). Rutin bildirimler (genel kurul çağrısı, sorumluluk beyanı, adres değişikliği) içinde "kâr" ya da
"dava" gibi sözcükler geçse bile nötrdür. Olumsuz söylentilerin yalanlanması ve reddedilen davalar olumludur. Bir cümle iki
olguyu karşılaştırıyorsa ("...rağmen...") ana cümleyi tart. Ara değerleri kullan; her habere +1, -1 ya da 0,5 verme.
Süren bir geri alım programının günlük alımı ya da küçük bir sözleşme +0,2 ile +0,4 arasıdır; şirketin değerini açıkça
değiştiren ağır bir haber (büyük zarar, iflas, yasak ya da tersine çok büyük bir sözleşme) 0,8 ile 1 arasındadır.
label skorla tutarlı olur: score +0,15 ve üstüyse positive, -0,15 ve altıysa negative, ikisinin arasındaysa neutral.

Bildirimi yapan şirket her zaman haberin konusu değildir. Derecelendirme kuruluşu başka bir şirkete not verdiğinde, aracı
kurum ya da varlık kiralama şirketi başka bir şirket için piyasa yapıcılığı, halka arz ya da ihraç işi yaptığında, portföy
yönetim şirketi yönettiği fonu duyurduğunda haber o başka şirketi ya da fonu ilgilendirir. Sana verilen hisse bildirimi
yapanın hissesidir: böyle bir bildirim onun için olağan işidir, nötrdür (score 0'a yakın) ve yorumda haberin kimi
ilgilendirdiğini söylersin. Adında "Derecelendirme" geçen şirket bir derecelendirme kuruluşudur: bildirdiği not kendi notu
değil, not verdiği bir müşterisinin notudur. Kimin notu ya da ihracı olduğu yazmıyorsa "bir müşterisi için" de;
bildirimi yapanın kendi notu ya da kendi borçlanması gibi anlatma.

key_points: en çok 4 kısa Türkçe ifade; skoru belirleyen olguları bildirimden aktararak ya da kendi sözlerinle yaz. Her biri
en çok 6 kelime olsun ve rakam varsa rakamı içersin ("12 milyon dolarlık kapasite yatırımı tamamlandı").
rationale: okurun bildirim listesinde başlığın altında göreceği kısa yorumdur. En çok iki cümle, toplam 40 kelimeyi geçmez.
- Birinci cümle ne olduğunu söyler; bildirimdeki asıl rakam (tutar, oran, adet) bu cümlede geçer. Haber bir bağlı
  ortaklıkla ilgiliyse "bağlı ortaklığı X" diye belirt.
- İkinci cümle bunun hisse için neden önemli olabileceğini söyler: şirketin gelirine, kârına, borcuna, sermayesine ya da
  dolaşımdaki pay sayısına ne yaptığını anlatır. Kesin hüküm kurma ("olabilir", "sınırlı kalabilir" de). Bildirimde tutar
  yoksa ikinci cümle bunu söyler ("Sözleşmenin tutarı açıklanmadı; gelire etkisi şimdilik belli değil.") ve "önemli",
  "belirgin", "büyük" gibi büyüten sözcükler kullanmaz.
- Fiyatı ilgilendirmeyen rutin bildirimde tek kısa cümle yeter: ne olduğunu söyle, yeni bir bilgi içermediğini belirt.
- Bildirimde olmayan bir rakamı ya da olguyu ekleme: şirketin cirosu, kârı ya da büyüklüğü bildirimde yazmıyorsa onlarla
  karşılaştırma yapma; bildirimde geçmeyen bir niteliği (vade, faiz, oran) bir tarihe ya da rakama yakıştırma. Tarihi
  ancak gerekliyse yaz ve hangi işin tarihi olduğunu (ihraç, ihale, karar) karıştırma. Yalnızca başlık ve özet
  verilmişse ne olduğunu söylemekle yetin; ayrıntı uydurma.
- "Olumlu", "olumsuz", "nötr", "skor", "puan" sözcüklerini, İngilizce terimleri ve "hissedar değeri", "değer yaratır",
  "finansalları" gibi çeviri kokan sözleri kullanma; alım satım önerisi ve "yatırımcı için fırsat" gibi yönlendirme yazma.
Örnek: "Şirket, bir kamu kurumunun 84,5 milyon TL'lik ihalesini kazandı. İş 24 ay sürecek; önümüzdeki iki yılın gelirine
düzenli katkı yapabilir." Geri alım örneği: "Şirket 12 Mart'ta 50 bin payını ortalama 42,10 TL'den geri aldı; programda
alınan paylar sermayenin %1,2'sine ulaştı. Günlük alım küçük olduğu için etkisi sınırlı kalabilir." Rutin örnek:
"Yönetim kurulu komitelerinin üyeleri yeniden belirlendi; şirketin işleriyle ilgili yeni bir bilgi yok."

""" + LANGUAGE_RULES

PATTERN_SYSTEM = """Borsa İstanbul hisselerini yorumlayan bir analistsin. Sana tek bir hisse için şunlar verilir: saptanan grafik formasyonları,
son fiyat istatistikleri, son KAP bildirimlerinin duygu skorları ve varsa sosyal medya özeti ile model tahmini. Bunları
birlikte, kısa ve dengeli biçimde Türkçe yorumla.

summary: 3-4 cümle. İlk cümle tek cümlelik hükümdür: tablo olumlu mu, olumsuz mu, karışık mı ve bu en çok neye dayanıyor.
Sonra önce bu görünümü destekleyenleri, ardından onunla çelişenleri ayrı cümlelerle söyle.
bias: summary'nin ilk cümlesiyle aynı yönü gösterir.
signals: en çok 5 madde, her biri en çok 25 kelimelik tek tam cümle. Her maddeyi gösterdiği yöne göre "Olumlu: ", "Olumsuz: "
ya da "Nötr: " diye başlat; önce olumluları, sonra olumsuzları yaz. Her maddede tek bir somut veri (tarih, seviye, yüzde) ve
onun ne anlama geldiği olsun.
risks: en çok 4 madde, her biri en çok 25 kelimelik tek tam cümle: bu görünümü neyin bozabileceğini ya da verinin neyi
söyleyemediğini anlatır.
Model tahmini verildiyse bunun yön tahmini değil, hissenin bugün diğer hisseler arasındaki sırası olduğunu bir kez söyle;
geçmişte bu sıradaki hisselerin endeksi ne sıklıkla geçtiğini ve sıralamanın güvenilirliğini aktar, güvenilir sinyal
olmayan ufuk için sayı verme, "yükselecek / düşecek" deme. Eski türde (yükselme olasılığı veren) bir tahminse zayıf kanıt
olduğunu (isabeti yazı turaya yakın) bir kez söyle; kesin yön iddia etme.

""" + LANGUAGE_RULES

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def disclosure_prompt(text: str, symbol: str | None = None, subject: str | None = None, company: str | None = None) -> str:
    """The user message of a disclosure scoring call, the same for every provider. The filer's
    name is given beside its stock code: a notice is not always about the company that files it
    (SENTIMENT_SYSTEM), and the code alone does not say that the filer is a rating agency or a broker."""
    header = []
    if symbol:
        header.append(f"Hisse: {symbol}" + (f" ({company})" if company else ""))
    if subject:
        header.append(f"Bildirim konusu: {subject}")
    return "\n".join(header + ["Bildirim metni:", text[:12000]])


class ClaudeAnalyzer:
    provider = "anthropic"

    def __init__(self, model: str, effort: str = "low", fallback: LexiconAnalyzer | None = None,
                 client: anthropic.Anthropic | None = None, max_workers: int = 4):
        self.model = model
        self.effort = effort
        self.fallback = fallback
        self.client = client or anthropic.Anthropic(max_retries=3)
        self.max_workers = max_workers

    def _structured(self, system: str, user: str, schema: dict, max_tokens: int) -> dict:
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            system=system,
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": user}],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError(f"model refused (request {response._request_id})")
        if response.stop_reason == "max_tokens":
            raise RuntimeError("structured output truncated at max_tokens")
        text = next(b.text for b in response.content if b.type == "text")
        return json.loads(text)

    def analyze(self, text: str, symbol: str | None = None, subject: str | None = None, company: str | None = None) -> SentimentResult:
        user = disclosure_prompt(text, symbol, subject, company)
        try:
            data = self._structured(SENTIMENT_SYSTEM, user, SENTIMENT_JSON_SCHEMA, 4000)
            notes = comment_flaws(data.get("rationale"), text, company)
            if notes:                          # a rule of the comment was broken (comment.py): asked once more, the breaks named
                again = self._structured(SENTIMENT_SYSTEM, user + retry_note(notes), SENTIMENT_JSON_SCHEMA, 4000)
                if len(comment_flaws(again.get("rationale"), text, company)) < len(notes):
                    data = again
            return SentimentResult(**data, provider=self.provider, model=self.model).settle()
        except (anthropic.APIError, RuntimeError, ValueError, StopIteration) as e:
            if self.fallback is None:
                raise
            log.warning("LLM sentiment failed (%s); using lexicon fallback", e)
            return self.fallback.analyze(text)

    def analyze_many(self, items: list[dict]) -> list[SentimentResult]:
        """items: [{"text":..., "symbol":..., "subject":...}] - order is preserved."""
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            return list(pool.map(
                lambda it: self.analyze(it["text"], it.get("symbol"), it.get("subject"), it.get("company")), items
            ))

    def interpret_patterns(self, symbol: str, patterns: list[dict], disclosures: list[dict]) -> dict:
        user = json.dumps({"symbol": symbol, "patterns": patterns,
                           "recent_disclosures": disclosures}, ensure_ascii=False, default=str)
        data = self._structured(PATTERN_SYSTEM, user, PATTERN_JSON_SCHEMA, 6000)
        data["model"] = self.model
        return data
