<?php

declare(strict_types=1);

namespace FinSent\Services;

use FinSent\Config;
use GuzzleHttp\Client;
use GuzzleHttp\Exception\GuzzleException;

/**
 * xAI Grok over its REST API: structured sentiment / insights via chat
 * completions, and social sentiment via the Responses API with the
 * server-side x_search / web_search tools.
 */
final class GrokClient
{
    /**
     * How every Turkish field is written: the register, no field names or labels carried over, Turkish number and
     * date formats, a lay reader, no advice. The same block closes each prompt here and in pipeline/finsent/sentiment.
     */
    private const LANGUAGE = <<<'TXT'
Dil kuralları (Türkçe yazdığın bütün alanlar için):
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
- Şemadaki İngilizce seçenekli alanları (label, bias, mood, event_type, stance gibi) şemadaki değerlerle aynen doldur.
TXT;

    private const SENTIMENT_SYSTEM = <<<'TXT'
Borsa İstanbul'u izleyen bir finans analistisin. Şirketlerin KAP'ta (Kamuyu Aydınlatma Platformu) yayımladığı, çoğu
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
TXT . "\n\n" . self::LANGUAGE;

    private const INSIGHT_SYSTEM = <<<'TXT'
Borsa İstanbul hisselerini yorumlayan bir analistsin. Sana tek bir hisse için şunlar verilir: saptanan grafik formasyonları,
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
TXT . "\n\n" . self::LANGUAGE;

    private const SOCIAL_SYSTEM = <<<'TXT'
Borsa İstanbul için piyasa duygusu analistisin. Arama araçlarıyla, verilen hisse hakkında verilen dönemde yazılmış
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
TXT . "\n\n" . self::LANGUAGE;

    /**
     * The read's search plan and budget, as pipeline/finsent/sentiment/grok.py words them. The API bills every
     * post a search fetches and `max_tool_calls` does not bound the searches, so the prompt names the budget;
     * at low effort the model stops after two searches unless it is told which ones to make.
     */
    private const SOCIAL_PLAN = 'Arama planı: önce #%s için en yeni gönderileri, sonra en çok etkileşim alanları ara; ardından şirket adıyla '
        . 'bir arama yap ve öne çıkan bir iki konuyu kodla birlikte ayrıca ara. Tek aramayla yetinme.';
    private const SOCIAL_BUDGET = 'Arama bütçen: toplam en çok 5 arama, her aramada en çok 10 gönderi (limit 10). Bütçe bitince elindekiyle yaz.';

    private const EVENT_TYPES = ['financial_report', 'dividend', 'capital_increase', 'buyback', 'new_business',
        'legal', 'rating', 'm_and_a', 'debt', 'governance', 'operations', 'investment', 'regulatory', 'other'];

    private Client $http;

    public function __construct(private readonly string $model, private readonly string $searchModel)
    {
        $this->http = new Client([
            'base_uri' => rtrim((string) Config::get('XAI_BASE_URL', 'https://api.x.ai/v1'), '/') . '/',
            'timeout' => 180,
            'headers' => [
                'Authorization' => 'Bearer ' . Config::get('XAI_API_KEY'),
                'Content-Type' => 'application/json',
            ],
        ]);
    }

    /** @return array<string,mixed> */
    private function post(string $path, array $body): array
    {
        try {
            $resp = $this->http->post($path, ['json' => $body]);
        } catch (GuzzleException $e) {
            throw new \RuntimeException('xAI request failed: ' . $e->getMessage(), 0, $e);
        }
        return json_decode((string) $resp->getBody(), true, flags: JSON_THROW_ON_ERROR);
    }

    /** @return array<string,mixed> */
    private function chatJson(string $model, string $system, string $user, array $schema, string $name): array
    {
        $body = [
            'model' => $model,
            'messages' => [['role' => 'system', 'content' => $system], ['role' => 'user', 'content' => $user]],
            'response_format' => ['type' => 'json_schema',
                'json_schema' => ['name' => $name, 'schema' => $schema, 'strict' => true]],
        ];
        // A reasoning model left at its own effort thought for about two minutes over one interpretation (7,000
        // reasoning tokens) and ran into the timeout; at "low" the same text comes in about 12 s.
        // FINSENT_LLM_EFFORT: low (default) | medium | high; any other value leaves it to the model.
        $effort = strtolower((string) Config::get('FINSENT_LLM_EFFORT', 'low'));
        if (in_array($effort, ['low', 'medium', 'high'], true) && !str_contains($model, 'non-reasoning')) {
            $body['reasoning_effort'] = $effort;
        }
        try {
            $data = $this->post('chat/completions', $body);
        } catch (\RuntimeException $e) {
            $prev = $e->getPrevious();
            if (!isset($body['reasoning_effort']) || !$prev instanceof \GuzzleHttp\Exception\ClientException || $prev->getResponse()->getStatusCode() !== 400) {
                throw $e;
            }
            unset($body['reasoning_effort']);          // a model that takes no effort setting answers 400: ask again without it
            $data = $this->post('chat/completions', $body);
        }
        $choice = $data['choices'][0] ?? null;
        if (!$choice || ($choice['finish_reason'] ?? '') === 'length') {
            throw new \RuntimeException('no complete structured output');
        }
        return json_decode((string) $choice['message']['content'], true, flags: JSON_THROW_ON_ERROR);
    }

    /** @return array{0: array<string,mixed>, 1: list<array{url:string,title:string}>, 2: array<string,mixed>} */
    private function searchJson(string $system, string $user, array $schema, string $name, array $tools, int $maxToolCalls, ?string $effort = null): array
    {
        $body = [
            'model' => $this->searchModel,
            'instructions' => $system,
            'input' => [['role' => 'user', 'content' => $user]],
            'tools' => $tools,
            'max_tool_calls' => $maxToolCalls,
            'text' => ['format' => ['type' => 'json_schema', 'name' => $name, 'schema' => $schema, 'strict' => true]],
        ];
        if (in_array($effort, ['low', 'medium', 'high'], true) && !str_contains($this->searchModel, 'non-reasoning')) {
            $body['reasoning'] = ['effort' => $effort];
        }
        try {
            $data = $this->post('responses', $body);
        } catch (\RuntimeException $e) {
            $prev = $e->getPrevious();
            if (!isset($body['reasoning']) || !$prev instanceof \GuzzleHttp\Exception\ClientException || $prev->getResponse()->getStatusCode() !== 400) {
                throw $e;
            }
            unset($body['reasoning']);                 // a model that takes no effort setting answers 400: ask again without it
            $data = $this->post('responses', $body);
        }
        $text = null;
        $citations = [];
        foreach ($data['output'] ?? [] as $item) {
            if (($item['type'] ?? '') !== 'message') {
                continue;
            }
            foreach ($item['content'] ?? [] as $c) {
                if (($c['type'] ?? '') === 'output_text') {
                    $text = $c['text'];
                    foreach ($c['annotations'] ?? [] as $a) {
                        if (($a['type'] ?? '') === 'url_citation' && !empty($a['url'])) {
                            $citations[$a['url']] = ['url' => $a['url'], 'title' => $a['title'] ?? $a['url']];
                        }
                    }
                }
            }
        }
        if ($text === null) {
            throw new \RuntimeException('no output_text in xAI response');
        }
        return [self::stripMarkup(json_decode($text, true, flags: JSON_THROW_ON_ERROR)), array_values($citations), $data['usage'] ?? []];
    }

    /**
     * A search answer without Grok's own citation tags (<grok type="render_inline_citation" citation_id="19" />):
     * now and then they come inside a text field, and the page would show them as text. Every string, at any
     * depth; also applied to rows stored before this was done.
     */
    public static function stripMarkup(mixed $value): mixed
    {
        if (is_string($value)) {
            return str_contains($value, '<') ? trim((string) preg_replace('/\s*<\/?grok\b[^>]*>/u', '', $value)) : $value;
        }
        return is_array($value) ? array_map([self::class, 'stripMarkup'], $value) : $value;
    }

    public static function costUsd(array $usage): ?float
    {
        return isset($usage['cost_in_usd_ticks']) ? round($usage['cost_in_usd_ticks'] / 1e10, 4) : null;
    }

    /** @return array<string,mixed> */
    public function sentiment(string $text, ?string $symbol = null): array
    {
        $schema = [
            'type' => 'object',
            'properties' => [
                'label' => ['type' => 'string', 'enum' => ['positive', 'negative', 'neutral']],
                'score' => ['type' => 'number', 'description' => '-1 (very negative) to +1 (very positive)'],
                'confidence' => ['type' => 'number', 'description' => '0 to 1'],
                'event_type' => ['type' => 'string', 'enum' => self::EVENT_TYPES],
                'key_points' => ['type' => 'array', 'items' => ['type' => 'string']],
                'rationale' => ['type' => 'string'],
            ],
            'required' => ['label', 'score', 'confidence', 'event_type', 'key_points', 'rationale'],
            'additionalProperties' => false,
        ];
        $user = ($symbol ? "Hisse: $symbol\n" : '') . "Bildirim metni:\n" . mb_substr($text, 0, 12000);
        $data = $this->chatJson($this->model, self::SENTIMENT_SYSTEM, $user, $schema, 'disclosure_sentiment');
        $data['score'] = max(-1.0, min(1.0, (float) $data['score']));
        $data['confidence'] = max(0.0, min(1.0, (float) $data['confidence']));
        $data['provider'] = 'xai';
        $data['model'] = $this->model;
        return $data;
    }

    /** @param array<string,mixed> $context @return array<string,mixed> */
    public function insight(array $context): array
    {
        $schema = [
            'type' => 'object',
            'properties' => [
                'summary' => ['type' => 'string'],
                'bias' => ['type' => 'string', 'enum' => ['bullish', 'bearish', 'neutral', 'mixed']],
                'signals' => ['type' => 'array', 'items' => ['type' => 'string']],
                'risks' => ['type' => 'array', 'items' => ['type' => 'string']],
            ],
            'required' => ['summary', 'bias', 'signals', 'risks'],
            'additionalProperties' => false,
        ];
        $user = (string) json_encode($context, JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION);
        $data = $this->chatJson($this->searchModel, self::INSIGHT_SYSTEM, $user, $schema, 'pattern_insight');
        $data['provider'] = 'xai';
        $data['model'] = $this->searchModel;
        return $data;
    }

    /** Live X (+ optional web) search for one stock. @return array<string,mixed> */
    public function social(string $symbol, ?string $company, string $from, string $to, bool $web = false): array
    {
        $schema = [
            'type' => 'object',
            'properties' => [
                'label' => ['type' => 'string', 'enum' => ['positive', 'negative', 'neutral', 'mixed']],
                'score' => ['type' => 'number'],
                'bullish_share' => ['type' => 'number'],
                'bearish_share' => ['type' => 'number'],
                'post_volume' => ['type' => 'string', 'enum' => ['none', 'low', 'medium', 'high']],
                'summary' => ['type' => 'string'],
                'themes' => ['type' => 'array', 'items' => ['type' => 'string']],
                'notable_posts' => ['type' => 'array', 'items' => [
                    'type' => 'object',
                    'properties' => ['text' => ['type' => 'string'], 'url' => ['type' => 'string'],
                        'stance' => ['type' => 'string', 'enum' => ['bullish', 'bearish', 'neutral']]],
                    'required' => ['text', 'url', 'stance'], 'additionalProperties' => false]],
            ],
            'required' => ['label', 'score', 'bullish_share', 'bearish_share', 'post_volume', 'summary', 'themes', 'notable_posts'],
            'additionalProperties' => false,
        ];
        $tools = [['type' => 'x_search', 'from_date' => $from, 'to_date' => $to]];
        if ($web) {
            $tools[] = ['type' => 'web_search'];
        }
        $who = "#$symbol / \$$symbol" . ($company ? " ($company)" : '');
        $user = "Hisse: $who, Borsa İstanbul. Dönem: $from - $to. Bu dönemde X'te (ve gerekiyorsa haberlerde) bu hisse hakkında ne konuşuluyor?"
            . "\n" . sprintf(self::SOCIAL_PLAN, $symbol) . "\n" . self::SOCIAL_BUDGET;
        // A visitor waits for this answer. At the model's own effort the read took 100 to 184 s (the timeout here
        // is 180 s, and a search that times out has been paid for); at "low" with the plan above it took 17 s
        // for a text with the same topics and fewer dated facts. The host's scheduled reads keep the model's own effort.
        // FINSENT_SOCIAL_WEB_EFFORT: low (default) | medium | high; any other value leaves it to the model.
        $effort = strtolower((string) Config::get('FINSENT_SOCIAL_WEB_EFFORT', 'low'));
        [$data, $citations, $usage] = $this->searchJson(self::SOCIAL_SYSTEM, $user, $schema, 'social_sentiment', $tools, 5, $effort);
        $data['score'] = max(-1.0, min(1.0, (float) $data['score']));
        $data['citations'] = $citations;
        $data['provider'] = 'xai';
        $data['model'] = $this->searchModel;
        $data['posts_fetched'] = $usage['server_side_tool_usage_details']['x_posts_fetched'] ?? null;
        $data['cost_usd'] = self::costUsd($usage);
        return $data;
    }
}
