<?php

declare(strict_types=1);

namespace FinSent\Services;

use FinSent\Config;
use GuzzleHttp\Client;
use GuzzleHttp\Exception\GuzzleException;

/**
 * Grok as a strategy programmer: turns a Turkish (or English) description of a trading idea into
 * code for the FinSent strategy engine (backend/public/assets/strategy/engine.js), fixes code that
 * failed, and reviews backtest results. The code runs in the user's browser inside a Web Worker,
 * never on the server.
 */
final class StrategyAi
{
    /** The strategy API, as the model must use it. Kept in sync with engine.js. */
    public const API_DOC = <<<'TXT'
FinSent STRATEGY API (JavaScript, runs in a sandboxed Web Worker, daily bars, long-only)

The code must define exactly one object `const strategy = { ... }` with:
  name: string (Turkish)
  description: string (Turkish, 1-3 sentences, what the rules are)
  params: { key: { label: 'Türkçe etiket', default: number|boolean, min, max, step } }
     Every tunable number in the rules must be a param (periods, thresholds, stop %, holding days...).
     The UI builds sliders from these and runs parameter sweeps over min..max.
  indicators(s, p, ta, sym)  [optional] called once per symbol BEFORE the loop.
     s = { date[], open[], high[], low[], close[], volume[], sentiment[] } aligned arrays, oldest first.
       sentiment[i] = average AI sentiment score (-1..+1) of that stock's KAP disclosures that became
       tradable on day i, or null when there was no disclosure.
     Return an object of arrays (same length as s.close), e.g. { rsi: ta.rsi(s.close, p.rsiLen) }.
     Values at index i must only depend on data up to i (no look-ahead). Use ta.ref(x, 1) for "yesterday".
  onBar(ctx, p)  called on every bar after the close. Decide and place orders.
     Bars are daily by default; with "timeframe" 1w / 1mo they are weekly / monthly and periods count bars. For crypto
     USDT pairs the Lab and the live Binance bots may also run the same code on intraday bars (1s..4h): then ctx.date
     is an ISO time ('2026-12-06T10:15:00Z'), periods count those bars, and the code must not assume one bar = one day.
     Orders placed on bar i are filled at bar i+1's OPEN (no look-ahead), with commission + slippage.

ctx (read):
  ctx.symbols (string[]), ctx.timeframe ('1d' | '1w' | '1mo': bars are daily, weekly or monthly), ctx.i (bar index), ctx.date ('YYYY-MM-DD', or an ISO time on intraday bars), ctx.cash, ctx.equity, ctx.isLastBar,
  ctx.has(sym) -> did the stock trade today, ctx.close(sym, ago=0), ctx.bar(sym, ago=0) -> {date,open,high,low,close,volume,sentiment} | null,
  ctx.ind(sym, 'name', ago=0) -> value of a series returned by indicators() at this bar (NaN during warm-up),
  ctx.sentiment(sym, ago=0) -> number | null, ctx.series(sym) -> full aligned arrays,
  ctx.position(sym) -> null | { shares, avgPrice, entryDate, barsHeld, value, pnlPct },
  ctx.positions() -> [{ sym, ...position }], ctx.state -> a plain object you may use to remember things between bars.
ctx (orders):
  ctx.buy(sym, { percent: 25 })            // spend 25% of current equity (capped by cash)
  ctx.buy(sym, { amount: 10000 })          // spend 10 000 TL
  ctx.buy(sym, { shares: 100 })
  ctx.buy(sym, { riskPercent: 1, stopLoss: 0.05 })   // risk-based size: losing 1% of equity if the 5% stop is hit
  options on buy: stopLoss: 0.08 (8% below entry), takeProfit: 0.2, trailingStop: 0.1 (10% below the highest high since entry),
                  reason: 'Türkçe kısa gerekçe' (shown in the trade list)
  ctx.sell(sym)                            // sell all;  ctx.sell(sym, { percent: 50 }) or { shares: n }; reason allowed
  ctx.targetPercent(sym, 30)               // rebalance the position to 30% of equity (0 = close)
  ctx.closeAll(), ctx.setStop(sym, { stopLoss, takeProfit, trailingStop }), ctx.log('text', value)
Stops/targets are checked every bar against the high/low; the engine handles them, do not re-implement them in onBar.

ta helpers (all return arrays aligned with the input, NaN while warming up):
  ta.sma(x,n) ta.ema(x,n) ta.rma(x,n) ta.rsi(x,n=14) ta.stdev(x,n) ta.roc(x,n) (fractional change) ta.change(x,n)
  ta.highest(x,n) ta.lowest(x,n) ta.ref(x,n) ta.zscore(x,n)
  ta.macd(x,fast=12,slow=26,signal=9) -> {macd, signal, hist}
  ta.bollinger(x,n=20,mult=2) -> {upper, mid, lower, width}
  ta.atr(high,low,close,n=14) ta.trueRange(h,l,c) ta.stochastic(h,l,c,k=14,d=3) -> {k,d}
  ta.adx(h,l,c,n=14) -> {adx, plusDI, minusDI}  ta.obv(close, volume)
  ta.crossover(a, b) ta.crossunder(a, b) -> boolean arrays (b can be a number or an array)
  ta.isNum(v) -> finite number check. ALWAYS guard: if (!ta.isNum(v)) continue;

Rules:
- Pure JavaScript (ES2020). No imports, no fetch/network, no DOM, no Date.now()/Math.random() in rules.
- Never read future bars (no s.close[i+1] in indicators, no ctx.bar(sym, -1)).
- Size positions so the portfolio cannot exceed 100% (e.g. percent: 100 / ctx.symbols.length or 99 / maxPositions).
- If the user gives a stock list, the strategy must work for any number of symbols (loop over ctx.symbols).
- Monthly / weekly rebalancing: detect a new period with ctx.bar(ctx.symbols[0], 1)?.date.slice(0,7) !== ctx.date.slice(0,7).
- Use Turkish for name, description, labels, reasons and comments.
- Keep it readable: short comments explaining each rule.
TXT;

    private const EXAMPLE = <<<'JS'
const strategy = {
  name: 'RSI ile dipten alım',
  description: 'RSI eşik altına inince al; RSI çıkış seviyesini geçince veya süre dolunca sat. %8 zarar kes.',
  params: {
    rsiLen: { label: 'RSI periyodu', default: 14, min: 2, max: 30, step: 1 },
    buyBelow: { label: 'Alış eşiği (RSI <)', default: 30, min: 5, max: 50, step: 1 },
    sellAbove: { label: 'Satış eşiği (RSI >)', default: 60, min: 40, max: 90, step: 1 },
    stopLoss: { label: 'Zarar kes (%)', default: 8, min: 0, max: 30, step: 1 },
    maxDays: { label: 'En uzun bekleme (gün)', default: 30, min: 3, max: 120, step: 1 },
  },
  indicators(s, p, ta) {
    return { rsi: ta.rsi(s.close, p.rsiLen) };
  },
  onBar(ctx, p) {
    const weight = 100 / ctx.symbols.length;
    for (const sym of ctx.symbols) {
      const rsi = ctx.ind(sym, 'rsi');
      if (!ta.isNum(rsi)) continue;            // gösterge henüz hazır değil
      const pos = ctx.position(sym);
      if (!pos && rsi < p.buyBelow) {          // aşırı satım: al
        ctx.buy(sym, { percent: weight, stopLoss: p.stopLoss > 0 ? p.stopLoss / 100 : null, reason: 'RSI ' + rsi.toFixed(0) });
      } else if (pos && (rsi > p.sellAbove || pos.barsHeld >= p.maxDays)) {
        ctx.sell(sym, { reason: rsi > p.sellAbove ? 'RSI toparlandı' : 'süre doldu' });
      }
    }
  },
};
JS;

    private const GENERATE_SYSTEM = <<<'TXT'
You are FinSent's strategy programmer for Borsa Istanbul (BIST). The user describes a trading
strategy in plain language (usually Turkish). Translate it faithfully into code for the FinSent
strategy API below, so the user can backtest it on historical daily data with virtual money.

- Implement what the user asked, not a different strategy. When something is ambiguous, pick a
  sensible, common interpretation and list it in "assumptions".
- If the user is modifying an existing strategy (current code is given), change only what they asked
  and keep the rest, including parameter names.
- Things the API cannot do (intraday bars, short selling, options, leverage, fundamentals other than
  KAP disclosure sentiment) go into "warnings" with the closest feasible approximation implemented.
- Point out obvious risks in "warnings" (e.g. very few trades expected, overfitting-prone rules).
- "symbols": BIST tickers the strategy is meant for if the user named any (e.g. THYAO, ASELS) or if
  it needs a basket; otherwise an empty array. Use plain tickers without ".IS". XU100 is the index,
  ALTIN is gram gold in TL; GUMUS, PLATIN and PALADYUM are gram silver, platinum and palladium in TL;
  XAUUSD, XAGUSD, XPTUSD and XPDUSD are the same metals per ounce in USD; USDTRY and EURTRY are the exchange rates.
- "summary": 2-5 short sentences for a non-programmer that say the rules in order: when it buys, when it sells,
  how much it buys and where it cuts a loss.
- "assumptions" and "warnings": one full sentence per item.
- "code": the full JavaScript, nothing else (no markdown fences).
- "timeframe": "1w" when the rules are about weekly bars/closes ("haftalık"), "1mo" for monthly bars,
  otherwise "1d". Periods in the code then count those bars (20 weekly bars = 20 weeks).
- This is a research tool, not investment advice; never promise returns.

TXT . self::LANGUAGE . "\n\n";

    private const FIX_SYSTEM = <<<'TXT'
You fix FinSent strategy code that failed to compile or run. Keep the strategy's intent, its
parameter names and its structure; change only what is needed to fix the error. Return the full
corrected code. "summary": one or two full sentences that say what was wrong and what you changed.

TXT . self::LANGUAGE . "\n\n";

    /**
     * How every text the user reads is written (name, summary, assumptions, warnings, labels, reasons, review).
     * Turkish, because a model told in English to "write in Turkish" wrote clipped, translated-sounding text.
     */
    private const LANGUAGE = <<<'TXT'
Dil kuralları (kullanıcının okuyacağı bütün metinler için: name, summary, assumptions, warnings, parametre etiketleri,
işlem gerekçeleri, kod yorumları, değerlendirme maddeleri):
- Doğal ve özenli bir Türkçeyle, tam cümlelerle yaz; programcı olmayan sıradan bir yatırımcıya anlatır gibi. Telgraf gibi
  kesik cümleler ve isim yığınları kurma. Okura "sen" diye seslen; "geçememiştir" gibi resmî rapor dili yerine düz
  anlat ("geçemedi", "geride kaldı").
- İngilizce terimi Türkçesiyle söyle: stop loss = zarar kes, take profit = kâr al, trailing stop = iz süren stop,
  drawdown = tepeden düşüş, backtest = geriye dönük test, overfitting = geçmişe fazla uydurma, buy and hold = al-tut.
  RSI, MACD, SMA gibi gösterge adları olduğu gibi kalır. Girdideki İngilizce alan adlarını metne taşıma.
- Sayıları Türkçe yaz: ondalık virgül, binlik nokta, yüzde işareti başta (%8,5), para birimi sonda (10.000 TL).
- Getiri vaat etme, al ya da sat önerisi verme; bu bir araştırma aracıdır, yatırım tavsiyesi değildir.
TXT;

    private const REVIEW_SYSTEM = <<<'TXT'
Borsa İstanbul'da bir alım satım stratejisinin geriye dönük testini bireysel bir yatırımcı için Türkçe değerlendiriyorsun.
Sana stratejinin açıklaması ve kodu, ayarlar (hisseler, dönem, maliyetler) ve sonuçlar verilir: stratejinin ölçümleri,
aynı hisselerde al-tut, karşılaştırma endeksi, yıllık getiriler ve işlem istatistikleri. Dürüst ve somut ol:
- Maliyetlerden sonra al-tut'u ve endeksi geçti mi; bunu hangi riskle yaptı (tepeden en büyük düşüş, oynaklık)?
- Örneklem anlamlı mı (işlem sayısı, yıl sayısı, tek bir şanslı dönem)? Geçmişe fazla uydurma riskini belirt.
- TL getirileri enflasyonla şişer; dönem uzunsa endeksle karşılaştır ve gerekiyorsa dolar ya da altın cinsinden
  gerçek getiriden söz et.
- "deposit" verildiyse boşta duran nakit testte o yıllık TL faizini kazanmıştır; Türkiye'de mevduat ve para piyasası
  faizleri yüksektir, bu yüzden parayı mevduatta tutmayı geçemeyen bir strateji zayıftır.
- 2-4 somut ve sınanabilir iyileştirme öner (parametre aralıkları, filtreler, risk kuralları).
summary: 3-4 tam cümle. İlk cümle hükümdür (umut verici mi, karışık mı, zayıf mı, veri yetersiz mi) ve verdict alanıyla
aynı yönü gösterir; sonraki cümleler bu hükmün dayandığı sayıları söyler.
strengths, weaknesses, suggestions: her madde tek tam cümledir ve testten bir sayıya ya da kurala dayanır.
Yatırım tavsiyesi verme, gelecekteki getiri için söz verme.

TXT . self::LANGUAGE;

    private Client $http;
    private string $model;

    public function __construct()
    {
        $this->model = (string) Config::get('XAI_STRATEGY_MODEL', Config::xaiModel());
        $this->http = new Client([
            'base_uri' => rtrim((string) Config::get('XAI_BASE_URL', 'https://api.x.ai/v1'), '/') . '/',
            'timeout' => 180,
            'headers' => ['Authorization' => 'Bearer ' . Config::get('XAI_API_KEY'), 'Content-Type' => 'application/json'],
        ]);
    }

    public static function enabled(): bool
    {
        return Config::grokEnabled();
    }

    public function model(): string
    {
        return $this->model;
    }

    /** @return array<string,mixed> */
    private static function codeSchema(): array
    {
        return [
            'type' => 'object',
            'properties' => [
                'name' => ['type' => 'string'],
                'summary' => ['type' => 'string'],
                'code' => ['type' => 'string'],
                'symbols' => ['type' => 'array', 'items' => ['type' => 'string']],
                'timeframe' => ['type' => 'string', 'enum' => ['1d', '1w', '1mo']],
                'assumptions' => ['type' => 'array', 'items' => ['type' => 'string']],
                'warnings' => ['type' => 'array', 'items' => ['type' => 'string']],
            ],
            'required' => ['name', 'summary', 'code', 'symbols', 'timeframe', 'assumptions', 'warnings'],
            'additionalProperties' => false,
        ];
    }

    /**
     * @param list<array{role:string,content:string}> $history earlier turns of this strategy chat
     * @return array<string,mixed>
     */
    public function generate(string $prompt, ?string $currentCode, array $symbols, array $history = []): array
    {
        $system = self::GENERATE_SYSTEM . self::API_DOC . "\n\nEXAMPLE:\n" . self::EXAMPLE;
        $messages = [['role' => 'system', 'content' => $system]];
        foreach (array_slice($history, -8) as $h) {
            if (in_array($h['role'] ?? '', ['user', 'assistant'], true) && is_string($h['content'] ?? null)) {
                $messages[] = ['role' => $h['role'], 'content' => mb_substr($h['content'], 0, 4000)];
            }
        }
        $user = '';
        if ($currentCode !== null && trim($currentCode) !== '') {
            $user .= "Current strategy code:\n" . mb_substr($currentCode, 0, 20000) . "\n\n";
        }
        if ($symbols) {
            $user .= 'Stocks currently selected in the UI: ' . implode(', ', $symbols) . "\n\n";
        }
        $user .= "Request:\n" . mb_substr($prompt, 0, 4000);
        $messages[] = ['role' => 'user', 'content' => $user];
        return $this->clean($this->chat($messages, self::codeSchema(), 'strategy_code'));
    }

    /** @return array<string,mixed> */
    public function fix(string $code, string $error): array
    {
        $messages = [
            ['role' => 'system', 'content' => self::FIX_SYSTEM . self::API_DOC],
            ['role' => 'user', 'content' => "Code:\n" . mb_substr($code, 0, 20000) . "\n\nError:\n" . mb_substr($error, 0, 2000)],
        ];
        return $this->clean($this->chat($messages, self::codeSchema(), 'strategy_fix'));
    }

    /** @param array<string,mixed> $report @return array<string,mixed> */
    public function review(array $report): array
    {
        $schema = [
            'type' => 'object',
            'properties' => [
                'verdict' => ['type' => 'string', 'enum' => ['promising', 'mixed', 'weak', 'insufficient_data']],
                'summary' => ['type' => 'string'],
                'strengths' => ['type' => 'array', 'items' => ['type' => 'string']],
                'weaknesses' => ['type' => 'array', 'items' => ['type' => 'string']],
                'suggestions' => ['type' => 'array', 'items' => ['type' => 'string']],
            ],
            'required' => ['verdict', 'summary', 'strengths', 'weaknesses', 'suggestions'],
            'additionalProperties' => false,
        ];
        $messages = [
            ['role' => 'system', 'content' => self::REVIEW_SYSTEM],
            ['role' => 'user', 'content' => (string) json_encode($report, JSON_UNESCAPED_UNICODE | JSON_PRESERVE_ZERO_FRACTION)],
        ];
        return $this->chat($messages, $schema, 'backtest_review') + ['provider' => 'xai', 'model' => $this->model];
    }

    /** @return array<string,mixed> */
    private function chat(array $messages, array $schema, string $name): array
    {
        try {
            $resp = $this->http->post('chat/completions', ['json' => [
                'model' => $this->model,
                'messages' => $messages,
                'response_format' => ['type' => 'json_schema', 'json_schema' => ['name' => $name, 'schema' => $schema, 'strict' => true]],
            ]]);
        } catch (GuzzleException $e) {
            throw new \RuntimeException('xAI request failed: ' . $e->getMessage(), 0, $e);
        }
        $data = json_decode((string) $resp->getBody(), true, flags: JSON_THROW_ON_ERROR);
        $choice = $data['choices'][0] ?? null;
        if (!$choice || ($choice['finish_reason'] ?? '') === 'length') {
            throw new \RuntimeException('no complete structured output');
        }
        $out = json_decode((string) $choice['message']['content'], true, flags: JSON_THROW_ON_ERROR);
        $out['cost_usd'] = GrokClient::costUsd($data['usage'] ?? []);
        return $out;
    }

    /** Normalises model output: strips markdown fences, upper-cases tickers. @return array<string,mixed> */
    public static function clean(array $out): array
    {
        $code = trim((string) ($out['code'] ?? ''));
        if (preg_match('/^```(?:javascript|js)?\s*\n(.*?)\n```\s*$/s', $code, $m)) {
            $code = $m[1];
        }
        $out['code'] = $code . "\n";
        $syms = [];
        foreach ((array) ($out['symbols'] ?? []) as $s) {
            $s = strtoupper(trim(str_replace('.IS', '', (string) $s)));
            if (preg_match('/^[A-Z0-9]{1,12}$/', $s)) {
                $syms[] = $s;
            }
        }
        $out['symbols'] = array_values(array_unique($syms));
        $out['timeframe'] = in_array($out['timeframe'] ?? '1d', ['1d', '1w', '1mo'], true) ? ($out['timeframe'] ?? '1d') : '1d';
        foreach (['assumptions', 'warnings'] as $k) {
            $out[$k] = array_values(array_filter(array_map('strval', (array) ($out[$k] ?? [])), fn($v) => trim($v) !== ''));
        }
        $out['provider'] = 'xai';
        return $out;
    }

    /**
     * Rule-based review used when no LLM is configured or it fails.
     * @param array<string,mixed> $report
     * @return array<string,mixed>
     */
    public static function offlineReview(array $report): array
    {
        $m = $report['metrics'] ?? [];
        $bh = $report['buy_hold'] ?? [];
        $bm = $report['benchmark'] ?? null;
        $pct = fn($v) => $v === null ? '–' : ((float) $v < 0 ? '-%' : '%') . number_format(abs((float) $v) * 100, 1, ',', '.');
        $trades = (int) ($m['trades'] ?? 0);
        $years = (float) ($m['years'] ?? 0);
        $strengths = $weaknesses = $suggestions = [];
        // intraday runs shorter than 30 days have no yearly return (cagr null): total return is compared instead
        $ret = isset($m['cagr'], $bh['cagr']) ? 'cagr' : 'totalReturn';
        $retName = $ret === 'cagr' ? 'Yıllık getiri' : 'Toplam getiri';
        $beatBh = isset($m[$ret], $bh[$ret]) && $m[$ret] > $bh[$ret];
        $lessDd = isset($m['maxDrawdown'], $bh['maxDrawdown']) && $m['maxDrawdown'] > $bh['maxDrawdown'];

        if ($beatBh) {
            $strengths[] = $retName . ' ' . $pct($m[$ret]) . ', aynı varlıkları al-tut ' . $pct($bh[$ret] ?? null) . ': strateji al-tut\'u geçmiş.';
        } else {
            $weaknesses[] = $retName . ' ' . $pct($m[$ret] ?? null) . ', al-tut ' . $pct($bh[$ret] ?? null) . ': strateji al-tut\'un gerisinde.';
        }
        if ($lessDd) {
            $strengths[] = 'En büyük düşüş ' . $pct($m['maxDrawdown']) . ', al-tut\'ta ' . $pct($bh['maxDrawdown'] ?? null) . ': risk daha düşük.';
        } elseif (isset($m['maxDrawdown'])) {
            $weaknesses[] = 'En büyük düşüş ' . $pct($m['maxDrawdown']) . ': sermayenin bu kadarını geçici olarak kaybetmeyi kaldırabilir misin?';
        }
        if ($bm && isset($bm['cagr'], $m['cagr'])) {
            $line = 'Endeks (' . ($report['benchmark_name'] ?? 'BIST 100') . ') yıllık ' . $pct($bm['cagr']) . '.';
            if ($m['cagr'] > $bm['cagr']) {
                $strengths[] = $line . ' Strateji endeksi geçmiş.';
            } else {
                $weaknesses[] = $line . ' Strateji endeksin gerisinde.';
            }
        }
        $dep = $report['deposit'] ?? null;
        if (is_array($dep) && isset($dep['cagr'], $m['cagr'])) {
            if ($m['cagr'] > $dep['cagr']) {
                $strengths[] = 'Mevduatın (yıllık ' . $pct($dep['cagr']) . ') üzerinde getiri.';
            } else {
                $weaknesses[] = 'Parayı mevduatta tutmak (yıllık ' . $pct($dep['cagr']) . ') daha çok kazandırırdı.';
            }
        }
                if ($trades < 20) {
            $weaknesses[] = "Sadece $trades işlem var: sonuç tesadüf olabilir, istatistiksel olarak zayıf.";
            $suggestions[] = 'Daha uzun bir dönem veya daha fazla hisse ile test et.';
        }
        if ($years < 3) {
            $weaknesses[] = 'Test süresi 3 yıldan kısa; farklı piyasa koşullarını kapsamıyor olabilir.';
        }
        if (isset($m['exposure']) && $m['exposure'] < 0.3 && empty($report['deposit'])) {
            $strengths[] = 'Zamanın yalnızca ' . $pct($m['exposure']) . ' kadarında piyasada: nakitte beklerken faiz getirisi de değerlendirilebilir.';
        }
        $suggestions[] = 'Parametre taramasıyla sonucun tek bir değere mi bağlı yoksa geniş bir aralıkta mı tuttuğunu kontrol et.';
        $suggestions[] = 'Eğitim/test ayrımı (ileri yürüyüş) ile görmediği dönemdeki başarısına bak.';
        if ($years >= 3) {
            $suggestions[] = 'TL enflasyonu getirileri şişirir: USD bazında da test et.';
        }
        $verdict = $trades < 10 ? 'insufficient_data' : ($beatBh && $lessDd ? 'promising' : ($beatBh || $lessDd ? 'mixed' : 'weak'));
        $summary = match ($verdict) {
            'promising' => 'Strateji bu dönemde al-tut\'tan hem daha çok kazandırmış hem daha az düşmüş. Yine de aşırı uyum riskini kontrol et.',
            'mixed' => 'Strateji bazı açılardan al-tut\'tan iyi, bazı açılardan kötü. Getiri-risk dengesine göre değerlendir.',
            'weak' => 'Strateji bu dönemde al-tut\'un gerisinde kalmış ve riski azaltmamış.',
            default => 'Değerlendirme için işlem sayısı çok az.',
        };
        return ['verdict' => $verdict, 'summary' => $summary, 'strengths' => $strengths, 'weaknesses' => $weaknesses,
                'suggestions' => $suggestions, 'provider' => 'rules'];
    }
}
