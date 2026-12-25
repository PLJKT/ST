/* ST v5 · 多空胜率引擎（纯函数，浏览器与 Node 共用；静态站也能实时调参）
 *
 * 问题：现在按某个止损 / 止盈 / 持有期做多（或做空）这只票，
 *       「先碰止盈」「先碰止损」「到期都没碰」的概率各是多少？扣掉成本后每笔期望赚/亏多少？
 *
 * 两条独立证据，再做收缩合并：
 *   A. 历史同条件回放 —— 过去一年每个交易日按同样规则进场，逐日用最高/最低价判断先碰哪条线；
 *      跳空越过止损按开盘价成交（比止损更差），同一天两条线都碰到按「先止损」保守处理。
 *      反映这只票过去一年真实走出来的结果（含趋势），但样本重叠：有效样本 ≈ 天数 / 持有期。
 *   B. 去趋势块自助蒙特卡洛 —— 把每日 (开/高/低/收 相对前收) 打包成 5 日一块重抽样，
 *      并减去平均日收益（不假设方向）。保留真实的波动、肥尾、跳空与波动聚集，但不预测涨跌。
 *   合并：p = (n_eff·p_A + K·p_B) / (n_eff + K)，K = 12 —— 历史证据越多越信历史，
 *        越少越向「无方向」基准收缩，避免把一年的单边行情当成规律。
 * 成本：双边佣金/印花税/交易费 + 做空的借券费与应付股息（按平均实际持有天数计）。
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Odds = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  // ───────────────────────── 市场规则（可操作性 + 成本）
  const LEVERED = new Set(["SQQQ", "SOXL", "SOXS", "TQQQ", "TSLL", "LABU", "TNA", "FAS", "TZA",
    "YINN", "YANG", "SPXL", "SPXU", "UVXY", "SVXY", "NUGT", "DUST"]);

  const MARKETS = {
    US: { name: "美股", feeBps: 5, stampBps: 0, lot: 1, borrowBase: 0.005, shortable: "yes",
      shortNote: "需保证金账户；能否借到券以下单时券商为准" },
    HK: { name: "港股", feeBps: 8, stampBps: 10, lot: null, borrowBase: 0.03, shortable: "conditional",
      shortNote: "只限港交所「指定可进行卖空的证券」；须遵守提价规则（不得低于当前最佳卖价沽空）" },
    ID: { name: "印尼股", feeBps: 20, stampBps: 10, lot: 100, borrowBase: null, shortable: "no",
      shortNote: "IDX 卖空只限指定证券、且须经核准券商的保证金账户；POEMS ID 为现金户，无法做空" },
    CN: { name: "A股（参考）", feeBps: 3, stampBps: 5, lot: 100, borrowBase: null, shortable: "no",
      shortNote: "参考市场，系统内不交易" },
  };

  const REF_ONLY = new Set(["CN"]);

  /** 可操作性：返回 {long, short}，各含 ok / level(ok|warn|danger|off) / reasons / accounts */
  function operability(market, accounts, info, symbol) {
    const m = MARKETS[market] || { name: market, shortable: "no", shortNote: "未知市场" };
    const raw = (info && info.raw) || info || {};
    const act = (accounts || []).filter(a => a.status === "active" && (a.markets || []).includes(market));
    const sym = String(symbol || "").toUpperCase().replace(/\.(HK|JK|SS|SZ)$/, "");
    const price = Number(raw.currentPrice) || null;
    const res = {
      long: { ok: act.length > 0 && !REF_ONLY.has(market), level: "ok", reasons: [], accounts: act.map(a => a.id) },
      short: { ok: false, level: "off", reasons: [], accounts: [] },
    };
    if (REF_ONLY.has(market)) {
      res.long.level = "off";
      res.long.reasons.push("参考市场，概率仅供参考，不能下单");
    } else if (!act.length) {
      res.long.level = "off";
      res.long.reasons.push(`没有活跃账户能交易${m.name}`);
    }
    if (market === "ID") res.long.reasons.push("现金户 T+2 交收；每手 100 股");
    const halt = info && info.suspended;
    if (halt) {                                     // 停牌：两个方向都不能下单，数字只作参考
      const why = `停牌中（自 ${halt.since || "?"}）${halt.note ? "：" + halt.note : ""}`;
      res.long.ok = false; res.long.level = "off"; res.long.reasons.unshift(why);
      res.short.ok = false; res.short.level = "off"; res.short.reasons.unshift(why);
      res.short.accounts = [];
      return res;
    }
    if (LEVERED.has(sym)) {
      res.long.level = res.long.level === "off" ? "off" : "warn";
      res.long.reasons.push("3 倍杠杆/反向 ETF 每日重置，持有越久越被波动损耗吃掉");
    }

    const marginAcc = act.filter(a => a.margin_enabled);
    res.short.accounts = marginAcc.map(a => a.id);
    if (m.shortable === "no") {
      res.short.reasons.push(m.shortNote);
    } else if (!marginAcc.length) {
      res.short.reasons.push(`没有能交易${m.name}的保证金账户`);
    } else {
      res.short.ok = true;
      res.short.level = m.shortable === "yes" ? "ok" : "warn";
      res.short.reasons.push(m.shortNote);
      const spf = Number(raw.shortPercentOfFloat);
      if (market === "US" && price != null && price < 5) {
        res.short.level = "danger";
        res.short.reasons.push("股价 < 5 美元：多数券商不提供融券");
      }
      if (spf > 0.3) { res.short.level = "danger"; res.short.reasons.push(`空头占流通股 ${(spf * 100).toFixed(0)}%：极难借券、费率高、有逼空风险`); }
      else if (spf > 0.15) { if (res.short.level === "ok") res.short.level = "warn"; res.short.reasons.push(`空头占流通股 ${(spf * 100).toFixed(0)}%：借券偏紧`); }
      if (market === "HK" && Number(raw.marketCap) && Number(raw.marketCap) < 3e9) {
        res.short.level = "danger";
        res.short.reasons.push("市值 < 30 亿港元，大概率不在可卖空名单");
      }
      if (LEVERED.has(sym)) res.short.reasons.push("做空杠杆 ETF：波动损耗对空头有利，但单日暴涨风险大");
      res.short.reasons.push("空头亏损无上限，跳空可能越过止损");
    }
    return res;
  }

  /** 年化借券费估算（无券商实时报价时的保守假设） */
  function borrowRate(market, info) {
    const m = MARKETS[market];
    if (!m || m.borrowBase == null) return null;
    const spf = Number(((info && info.raw) || info || {}).shortPercentOfFloat);
    if (spf > 0.3) return 0.15;
    if (spf > 0.15) return 0.05;
    return m.borrowBase;
  }

  // ───────────────────────── 工具
  function rng(seedStr) {                         // mulberry32，按代码定种子 → 同一只票结果稳定
    let h = 1779033703 ^ String(seedStr).length;
    for (let i = 0; i < String(seedStr).length; i++) {
      h = Math.imul(h ^ String(seedStr).charCodeAt(i), 3432918353);
      h = (h << 13) | (h >>> 19);
    }
    let a = h >>> 0;
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function cleanBars(bars) {
    return (bars || []).filter(b => b && b.c > 0 && b.h > 0 && b.l > 0 && b.h >= b.l)
      .map(b => ({ t: b.t, o: b.o > 0 ? b.o : b.c, h: Math.max(b.h, b.c, b.o || 0), l: Math.min(b.l, b.c, b.o > 0 ? b.o : b.c), c: b.c }));
  }

  function atrPct(bars, n = 14) {
    const b = cleanBars(bars);
    if (b.length < n + 2) return null;
    let atr = null;
    for (let i = 1; i < b.length; i++) {
      const tr = Math.max(b[i].h - b[i].l, Math.abs(b[i].h - b[i - 1].c), Math.abs(b[i].l - b[i - 1].c));
      atr = atr == null ? tr : (atr * (n - 1) + tr) / n;      // Wilder 平滑
    }
    return atr / b[b.length - 1].c;
  }

  /** 最小报价单位（tick）：IDX / 港交所分档，美股 0.01 */
  function tickSize(market, price) {
    if (!(price > 0)) return 0;
    if (market === "ID") return price < 200 ? 1 : price < 500 ? 2 : price < 2000 ? 5 : price < 5000 ? 10 : 25;
    if (market === "HK") {
      const t = [[0.25, 0.001], [0.5, 0.005], [10, 0.01], [20, 0.02], [100, 0.05], [200, 0.1], [500, 0.2], [1000, 0.5], [2000, 1], [5000, 2]];
      for (const [lim, tk] of t) if (price < lim) return tk;
      return 5;
    }
    return 0.01;
  }

  /** 末尾连续「开=高=低=收且等于前收」的天数：≥5 天视为疑似停牌 / 数据未更新 */
  function staleRun(bars) {
    let n = 0;
    for (let i = bars.length - 1; i > 0; i--) {
      const b = bars[i];
      if (b.o === b.c && b.h === b.c && b.l === b.c && b.c === bars[i - 1].c) n++;
      else break;
    }
    return n;
  }

  /** 波动尺度：ATR14 与「全样本日收益 σ × 1.25」取大者的下限保护（停牌、长时间横盘会把 ATR 平滑到 0） */
  function volScale(b) {
    const atr = atrPct(b);
    const r = [];
    for (let i = 1; i < b.length; i++) if (!(b[i].h === b[i].l && b[i].c === b[i - 1].c)) r.push(Math.log(b[i].c / b[i - 1].c));
    if (r.length < 20) return atr;
    const m = r.reduce((s, x) => s + x, 0) / r.length;
    const sd = Math.sqrt(r.reduce((s, x) => s + (x - m) ** 2, 0) / (r.length - 1));
    return Math.max(atr || 0, 0.8 * 1.25 * sd);
  }

  function pctile(sorted, q) {
    if (!sorted.length) return null;
    const i = (sorted.length - 1) * q, lo = Math.floor(i), hi = Math.ceil(i);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (i - lo);
  }

  /** 一条路径按规则走完：返回 {ret, kind, days}。ret 为方向调整后的收益率（做空涨了为负） */
  function walk(entry, steps, side, stop, target) {
    const L = side === "LONG";
    const stopPx = L ? entry * (1 - stop) : entry * (1 + stop);
    const tgtPx = L ? entry * (1 + target) : entry * (1 - target);
    const dir = L ? 1 : -1;
    for (let k = 0; k < steps.length; k++) {
      const s = steps[k];
      // 跳空：开盘已越过止损/止盈，按开盘价成交
      if (L ? s.o <= stopPx : s.o >= stopPx) return { ret: dir * (s.o / entry - 1), kind: "loss", days: k + 1 };
      if (L ? s.o >= tgtPx : s.o <= tgtPx) return { ret: dir * (s.o / entry - 1), kind: "win", days: k + 1 };
      const hitS = L ? s.l <= stopPx : s.h >= stopPx;
      const hitT = L ? s.h >= tgtPx : s.l <= tgtPx;
      if (hitS) return { ret: -stop, kind: "loss", days: k + 1 };       // 同日都碰：保守算先止损
      if (hitT) return { ret: target, kind: "win", days: k + 1 };
    }
    const last = steps[steps.length - 1];
    return { ret: dir * (last.c / entry - 1), kind: "time", days: steps.length };
  }

  function summarize(outs) {
    const n = outs.length;
    if (!n) return null;
    const win = outs.filter(o => o.kind === "win").length;
    const loss = outs.filter(o => o.kind === "loss").length;
    const time = outs.filter(o => o.kind === "time");
    const rets = outs.map(o => o.ret).sort((a, b) => a - b);
    const mean = rets.reduce((s, x) => s + x, 0) / n;
    const sd = Math.sqrt(rets.reduce((s, x) => s + (x - mean) ** 2, 0) / Math.max(1, n - 1));
    return {
      n, pWin: win / n, pLoss: loss / n, pTime: time.length / n,
      timeRet: time.length ? time.reduce((s, o) => s + o.ret, 0) / time.length : 0,
      ev: mean, sd, days: outs.reduce((s, o) => s + o.days, 0) / n,
      p05: pctile(rets, 0.05), p50: pctile(rets, 0.5), p95: pctile(rets, 0.95),
    };
  }

  // A. 历史同条件回放
  function historical(bars, side, H, stop, target) {
    const b = cleanBars(bars);
    const outs = [];
    for (let t = 0; t + H < b.length; t++) outs.push(walk(b[t].c, b.slice(t + 1, t + 1 + H), side, stop, target));
    return summarize(outs);
  }

  // B. 去趋势块自助蒙特卡洛
  function montecarlo(bars, side, H, stop, target, opts = {}) {
    const b = cleanBars(bars);
    const N = opts.paths || 4000, block = opts.block || 5, rand = rng(opts.seed || "st");
    const rel = [];
    for (let i = 1; i < b.length; i++) {
      const pc = b[i - 1].c;
      rel.push({ o: Math.log(b[i].o / pc), h: Math.log(b[i].h / pc), l: Math.log(b[i].l / pc), c: Math.log(b[i].c / pc) });
    }
    if (rel.length < 30) return null;
    const mu = rel.reduce((s, r) => s + r.c, 0) / rel.length;   // 去趋势：不假设方向
    const outs = [];
    for (let p = 0; p < N; p++) {
      const steps = [];
      let lp = 0;
      while (steps.length < H) {
        const st = Math.floor(rand() * rel.length);
        for (let j = 0; j < block && steps.length < H; j++) {
          const r = rel[(st + j) % rel.length];
          steps.push({ o: Math.exp(lp + r.o - mu), h: Math.exp(lp + r.h - mu), l: Math.exp(lp + r.l - mu), c: Math.exp(lp + r.c - mu) });
          lp += r.c - mu;
        }
      }
      outs.push(walk(1, steps, side, stop, target));
    }
    return summarize(outs);
  }

  function wilson(p, n, z = 1.96) {
    if (!n) return [0, 1];
    const d = 1 + z * z / n, c = p + z * z / (2 * n), r = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n));
    return [Math.max(0, (c - r) / d), Math.min(1, (c + r) / d)];
  }

  const K_PRIOR = 12;

  /**
   * 主入口。
   * params: {side:'LONG'|'SHORT', horizon, stop, target}（小数，例如 0.05 = 5%）；stop/target 缺省按 ATR 自动
   * ctx:    {market, symbol, info, divYield(小数/年)}
   */
  function analyze(bars, params, ctx = {}) {
    const b = cleanBars(bars);
    const H = Math.max(2, Math.round(params.horizon || 20));
    const atrRaw = atrPct(b);
    if (b.length < H + 40 || atrRaw == null) return { error: `历史数据不足（需要至少 ${H + 40} 个交易日，现有 ${b.length}）` };
    const atr = volScale(b);
    const px = b[b.length - 1].c;
    const tickPct = tickSize(ctx.market, px) / px;
    const floor = 3 * tickPct;                                   // 止损/止盈至少隔 3 个最小价位
    const stop = params.stop > 0 ? params.stop : +Math.max(2 * atr, floor).toFixed(4);
    const target = params.target > 0 ? params.target : +Math.max(3 * atr, 1.5 * floor).toFixed(4);
    const warnings = [];
    const stale = staleRun(b);
    if (stale >= 5) warnings.push(`最近 ${stale} 个交易日价格完全不动（疑似停牌或数据源未更新），成交前先确认能否交易`);
    if (atrRaw < 0.5 * atr) warnings.push(`近期 ATR ${(atrRaw * 100).toFixed(2)}% 远低于全年波动，已按全年波动设止损/止盈`);
    if (stop < floor || target < floor) warnings.push(`止损/止盈小于 3 个最小价位（${(tickPct * 100).toFixed(2)}%/格），实际成交会被价位跳动吃掉`);
    const side = params.side === "SHORT" ? "SHORT" : "LONG";

    const A = historical(b, side, H, stop, target);
    const B = montecarlo(b, side, H, stop, target, { seed: `${ctx.symbol}|${side}|${H}|${stop}|${target}` });
    const nEff = A.n / H;
    const w = nEff / (nEff + K_PRIOR);
    const mix = k => w * A[k] + (1 - w) * B[k];

    const m = MARKETS[ctx.market] || MARKETS.US;
    const roundTrip = (2 * m.feeBps + m.stampBps * (ctx.market === "ID" ? 1 : 2)) / 1e4;
    const days = mix("days");
    const borrow = side === "SHORT" ? (borrowRate(ctx.market, ctx.info) || 0) : 0;
    const divCarry = side === "SHORT" ? (Number(ctx.divYield) || 0) : 0;
    const carry = (borrow + divCarry) * days / 252;
    const cost = roundTrip + carry;

    const pWin = mix("pWin"), pLoss = mix("pLoss"), pTime = mix("pTime");
    const evGross = mix("ev"), evNet = evGross - cost;
    const sd = mix("sd");
    const se = sd / Math.sqrt(nEff + K_PRIOR);
    const breakeven = (stop + cost) / (stop + target);           // 只看止盈/止损两种结局时的盈亏平衡胜率
    const pResolved = pWin + pLoss;
    const pCond = pResolved ? pWin / pResolved : 0;
    const bRatio = target / stop;
    const kelly = pCond - (1 - pCond) / bRatio;
    const ciHist = wilson(A.pWin, nEff);
    const verdict = evNet > se ? "positive" : evNet < -se ? "negative" : "flat";

    return {
      side, horizon: H, stop, target, atr, atrRaw, tickPct, warnings, staleDays: stale, autoStop: !(params.stop > 0), autoTarget: !(params.target > 0),
      pWin, pLoss, pTime, timeRet: mix("timeRet"), days,
      evGross, evNet, se, cost, roundTrip, carry, borrow, divCarry,
      payoff: bRatio, breakeven, edge: pCond - breakeven, kelly, halfKelly: Math.max(0, kelly / 2),
      p05: mix("p05"), p50: mix("p50"), p95: mix("p95"),
      verdict, weightHist: w, nEff,
      hist: { ...A, ci: ciHist }, mc: B, bars: b.length, last: b[b.length - 1].t,
    };
  }

  /**
   * 输赢面：按「止损时亏掉权益的 riskPct」反推仓位，给出赢/输/期望金额（USD）。
   * price 为本币价；fx 为本币→USD；lot 为每手股数（null = 未知，按 1 股取整并提示）
   */
  function sizing(res, { equityUsd, riskPct = 0.02, price, fx = 1, lot = 1, caps = [] }) {
    if (!res || res.error || !(equityUsd > 0) || !(price > 0)) return null;
    const riskUsd = equityUsd * riskPct;
    const perShareLossUsd = price * fx * (res.stop + res.cost);
    const step = lot || 1;
    // 三个上限取最小：按风险反推 / 单票集中度 / 现金户的可用现金（caps 由调用方给：[{usd, label}]）
    let limit = { usd: riskUsd / (res.stop + res.cost), label: `单笔风险 ${(riskPct * 100).toFixed(1)}%` };
    for (const c of caps) if (c && c.usd >= 0 && c.usd < limit.usd) limit = c;
    let qty = Math.floor(limit.usd / (price * fx));
    qty = Math.floor(qty / step) * step;
    const notional = qty * price * fx;
    return {
      qty, lot: step, notionalUsd: notional, riskUsd, boundBy: limit.label,
      actualRiskUsd: notional * (res.stop + res.cost),
      winUsd: notional * (res.target - res.cost),
      lossUsd: -notional * (res.stop + res.cost),
      timeUsd: notional * (res.timeRet - res.cost),
      evUsd: notional * res.evNet,
      weightOfEquity: notional / equityUsd,
    };
  }

  return { MARKETS, LEVERED, operability, borrowRate, analyze, sizing, atrPct, tickSize, historical, montecarlo, wilson, _walk: walk };
});
