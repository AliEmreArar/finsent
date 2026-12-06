<?php

declare(strict_types=1);

namespace FinSent\Services;

use Anthropic\Client;
use FinSent\Config;

/**
 * Real-time LLM calls for the web app (official Anthropic PHP SDK).
 * Structured outputs guarantee schema-valid JSON; callers fall back to the
 * lexicon / rule-based path when this throws.
 */
final class ClaudeClient
{
    /**
     * How every Turkish field is written: the register, no field names or labels carried over, Turkish number and
     * date formats, a lay reader, no advice. The same block closes each prompt here and in pipeline/finsent/sentiment.
     */
    private const LANGUAGE = <<<'TXT'
Dil kuralları (Türkçe yazdığın bütün alanlar için):
- Doğal, gündelik ama özenli bir Türkçeyle ve tam cümlelerle yaz; telgraf gibi kesik cümleler ve isim yığınları kurma.
- İngilizceden çevrilmiş gibi duran kalıplardan kaçın. Girdideki İngilizce alan adlarını ve etiketleri (bullish, positive,
  p_up, strength, risk_on gibi) metne taşıma; ne anlama geldiğini Türkçe söyle. "Etiket", "skor", "AUC", "örneklem dışı" gibi
  iç kavramlardan da söz etme: "olumlu bulunan bildirim", "modelin isabeti yazı turaya yakın" de.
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

key_points: en çok 4 kısa Türkçe ifade; skoru belirleyen olguları bildirimden aktararak ya da kendi sözlerinle yaz. Her biri
en çok 6 kelime olsun ve rakam varsa rakamı içersin ("12 milyon dolarlık kapasite yatırımı tamamlandı").
rationale: Türkçe tek tam cümle; bildirimin hisse için neden olumlu, olumsuz ya da nötr olduğunu söyler.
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
Model tahmini verildiyse zayıf kanıt olduğunu (isabeti yazı turaya yakın) bir kez söyle; kesin yön iddia etme.
TXT . "\n\n" . self::LANGUAGE;

    private const EVENT_TYPES = ['financial_report', 'dividend', 'capital_increase', 'buyback', 'new_business',
        'legal', 'rating', 'm_and_a', 'debt', 'governance', 'operations', 'investment', 'regulatory', 'other'];

    private Client $client;

    public function __construct(private readonly string $model)
    {
        $this->client = new Client(apiKey: (string) Config::get('ANTHROPIC_API_KEY'));
    }

    /** @return array<string,mixed> */
    private function structured(string $system, string $user, array $schema, int $maxTokens): array
    {
        $message = $this->client->messages->create(
            model: $this->model,
            maxTokens: $maxTokens,
            system: $system,
            messages: [['role' => 'user', 'content' => $user]],
            outputConfig: [
                'effort' => Config::get('FINSENT_LLM_EFFORT', 'low'),
                'format' => ['type' => 'json_schema', 'schema' => $schema],
            ],
        );
        if ($message->stopReason === 'refusal') {
            throw new \RuntimeException('model refused the request');
        }
        if ($message->stopReason === 'max_tokens') {
            throw new \RuntimeException('structured output truncated');
        }
        foreach ($message->content as $block) {
            if ($block->type === 'text') {
                return json_decode($block->text, true, flags: JSON_THROW_ON_ERROR);
            }
        }
        throw new \RuntimeException('no text block in response');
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
        $data = $this->structured(self::SENTIMENT_SYSTEM, $user, $schema, 4000);
        $data['score'] = max(-1.0, min(1.0, (float) $data['score']));
        $data['confidence'] = max(0.0, min(1.0, (float) $data['confidence']));
        $data['provider'] = 'anthropic';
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
        $user = json_encode($context, JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION);
        $data = $this->structured(self::INSIGHT_SYSTEM, (string) $user, $schema, 6000);
        $data['provider'] = 'anthropic';
        $data['model'] = $this->model;
        return $data;
    }
}
