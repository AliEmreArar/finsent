// Turns a backtest's "today's signals" into paper-portfolio orders with the same meaning as in the
// backtest: target weights become a buy or a sell of the difference, partial sells keep their
// share, fixed amounts / share counts pass through. Used by the lab page, the portfolio page and
// the server-side strategy runner, so all three apply a strategy identically.
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.FinSentApply = api;
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  /**
   * @param signals  [{sym, side: 'buy'|'sell'|'target', percent, targetPercent, shares, amount, reason}]
   * @param account  {value, positions: [{symbol, shares, value, price}], fractional?: boolean}
   *                  fractional: the account's market trades fractions of a unit (crypto), so share
   *                  counts keep six decimals instead of being rounded down to whole shares
   * @param symbolCount number of symbols the strategy trades (default sizing for a bare buy)
   * @returns orders [{symbol, side: 'buy'|'sell', shares?, amount?, reason}], sells first
   */
  function signalsToOrders(signals, account, symbolCount) {
    const value = Number(account && account.value) || 0;
    const positions = (account && account.positions) || [];
    const held = (sym) => positions.find((p) => p.symbol === sym);
    const whole = account && account.fractional ? (x) => Math.floor(x * 1e6 + 1e-9) / 1e6 : Math.floor;
    const toOrder = (s) => {
      const h = held(s.sym);
      if (s.side === 'sell') {
        if (!h) return null;
        if (s.shares) return { side: 'sell', shares: whole(s.shares) };
        if (s.percent) return { side: 'sell', shares: whole((h.shares * s.percent) / 100) };
        return { side: 'sell' };
      }
      if (s.side === 'target') {
        const diff = (value * s.targetPercent) / 100 - (h ? h.value : 0);
        if (Math.abs(diff) < value * 0.002) return null;   // already at target (within 0.2 %)
        if (diff > 0) return { side: 'buy', amount: Math.floor(diff) };
        return h && h.price > 0 ? { side: 'sell', shares: whole(-diff / h.price) } : null;
      }
      if (s.shares) return { side: 'buy', shares: whole(s.shares) };
      if (s.amount) return { side: 'buy', amount: Math.floor(s.amount) };
      return { side: 'buy', amount: Math.floor((value * (s.percent != null ? s.percent : 100 / Math.max(1, symbolCount || 1))) / 100) };
    };
    const out = [];
    for (const s of signals || []) {
      const o = toOrder(s);
      if (!o || o.shares === 0 || o.amount === 0) continue;
      out.push({ symbol: s.sym, ...o, reason: s.reason || '' });
    }
    out.sort((a, b) => (a.side === 'sell' ? 0 : 1) - (b.side === 'sell' ? 0 : 1));   // sells fund buys
    return out;
  }

  /**
   * The portfolio a backtest wants to hold once today's signals are carried out, as weights of its value: what a live
   * account (the Binance follower) is brought to. Starting from the backtest's last state (open positions and cash),
   * today's signals are applied the way signalsToOrders sizes them, at the last close.
   * @param result    a backtest result (equity, finalCash, openPositions [{sym, shares, value}], signals, symbols)
   * @param lastClose {sym: last close}, for a buy given in shares of a symbol not held yet
   * @returns {sym: weight between 0 and 1}, weights summing to at most 1 (the rest is cash); {} when there is no value
   */
  function targetWeights(result, lastClose) {
    const r = result || {};
    const eq = Array.isArray(r.equity) && r.equity.length ? Number(r.equity[r.equity.length - 1]) : 0;
    if (!(eq > 0)) return {};
    const hold = {};
    let cash = Number(r.finalCash) || 0;
    for (const p of r.openPositions || []) {
      const shares = Number(p.shares) || 0, value = Number(p.value) || 0;
      hold[p.sym] = { shares, value, price: shares > 0 ? value / shares : Number((lastClose || {})[p.sym]) || 0 };
    }
    const positions = Object.keys(hold).map((s) => ({ symbol: s, shares: hold[s].shares, value: hold[s].value, price: hold[s].price }));
    const orders = signalsToOrders(r.signals || [], { value: eq, positions, fractional: true }, (r.symbols || []).length);
    for (const o of orders) {
      const h = hold[o.symbol] || (hold[o.symbol] = { shares: 0, value: 0, price: Number((lastClose || {})[o.symbol]) || 0 });
      if (o.side === 'sell') {
        const sh = o.shares != null ? Math.min(o.shares, h.shares) : h.shares;
        const v = h.shares > 0 ? h.value * (sh / h.shares) : 0;
        h.shares -= sh; h.value -= v; cash += v;
      } else {
        let v = o.amount != null ? o.amount : (o.shares != null ? o.shares * h.price : 0);
        v = Math.max(0, Math.min(v, cash));
        h.value += v; h.shares += h.price > 0 ? v / h.price : 0; cash -= v;
      }
    }
    const out = {};
    let sum = 0;
    for (const s of Object.keys(hold).sort()) {
      const w = Math.round((hold[s].value / eq) * 1e4) / 1e4;
      if (w > 0) { out[s] = w; sum += w; }
    }
    if (sum > 1) for (const s of Object.keys(out)) out[s] = Math.floor((out[s] / sum) * 1e4) / 1e4;
    return out;
  }

  return { signalsToOrders, targetWeights };
});
