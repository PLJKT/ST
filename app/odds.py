# -*- coding: utf-8 -*-
"""多空胜率引擎（Python 版）—— web/odds.js 的逐行移植，供服务端自动复盘使用。

两边必须给出同一个结果：随机数（mulberry32）、浮点运算顺序都照搬，
tests/test_invariants.py 会用 node 跑 odds.js 与本模块在同一组行情上比对。
算法说明见 web/odds.js 文件头与 DEVELOPMENT §8.11。
"""
from __future__ import annotations

import math

LEVERED = {"SQQQ", "SOXL", "SOXS", "TQQQ", "TSLL", "LABU", "TNA", "FAS", "TZA",
           "YINN", "YANG", "SPXL", "SPXU", "UVXY", "SVXY", "NUGT", "DUST"}
MARKETS = {
    "US": {"feeBps": 5, "stampBps": 0, "lot": 1, "borrowBase": 0.005},
    "HK": {"feeBps": 8, "stampBps": 10, "lot": None, "borrowBase": 0.03},
    "ID": {"feeBps": 20, "stampBps": 10, "lot": 100, "borrowBase": None},
    "CN": {"feeBps": 3, "stampBps": 5, "lot": 100, "borrowBase": None},
}
K_PRIOR = 12


# ── 32 位整数运算（复刻 JS 的 |0、>>>、Math.imul）
def _i32(x: int) -> int:
    x &= 0xFFFFFFFF
    return x - 0x100000000 if x & 0x80000000 else x


def _u32(x: int) -> int:
    return x & 0xFFFFFFFF


def _imul(a: int, b: int) -> int:
    return _i32((_u32(a) * _u32(b)) & 0xFFFFFFFF)


def _js_str(v) -> str:
    """复刻 JS String(number)：整数不带 .0。"""
    if isinstance(v, float):
        if v.is_integer() and abs(v) < 1e21:
            return str(int(v))
        r = repr(v)
        return r
    return str(v)


def rng(seed: str):
    s = str(seed)
    units = s.encode("utf-16-le")
    codes = [units[i] | (units[i + 1] << 8) for i in range(0, len(units), 2)]
    h = _i32(1779033703 ^ len(codes))
    for c in codes:
        h = _imul(h ^ c, 3432918353)
        h = _i32((h << 13) | (_u32(h) >> 19))
    a = _u32(h)

    def nxt() -> float:
        nonlocal a
        a = _i32(a)
        a = _i32(a + 0x6D2B79F5)
        t = _imul(a ^ (_u32(a) >> 15), 1 | a)
        t = _i32(_i32(t + _imul(t ^ (_u32(t) >> 7), 61 | t)) ^ t)
        return _u32(t ^ (_u32(t) >> 14)) / 4294967296
    return nxt


def clean_bars(bars):
    out = []
    for b in bars or []:
        if not b or not (b.get("c") or 0) > 0 or not (b.get("h") or 0) > 0 or not (b.get("l") or 0) > 0 \
                or b["h"] < b["l"]:
            continue
        o = b["o"] if (b.get("o") or 0) > 0 else b["c"]
        out.append({"t": b.get("t"), "o": o, "h": max(b["h"], b["c"], b.get("o") or 0),
                    "l": min(b["l"], b["c"], o), "c": b["c"]})
    return out


def atr_pct(bars, n=14):
    b = clean_bars(bars)
    if len(b) < n + 2:
        return None
    atr = None
    for i in range(1, len(b)):
        tr = max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i - 1]["c"]), abs(b[i]["l"] - b[i - 1]["c"]))
        atr = tr if atr is None else (atr * (n - 1) + tr) / n
    return atr / b[-1]["c"]


def tick_size(market, price):
    if not price or price <= 0:
        return 0
    if market == "ID":
        return 1 if price < 200 else 2 if price < 500 else 5 if price < 2000 else 10 if price < 5000 else 25
    if market == "HK":
        for lim, tk in ((0.25, 0.001), (0.5, 0.005), (10, 0.01), (20, 0.02), (100, 0.05), (200, 0.1),
                        (500, 0.2), (1000, 0.5), (2000, 1), (5000, 2)):
            if price < lim:
                return tk
        return 5
    return 0.01


def stale_run(bars):
    n = 0
    for i in range(len(bars) - 1, 0, -1):
        b = bars[i]
        if b["o"] == b["c"] and b["h"] == b["c"] and b["l"] == b["c"] and b["c"] == bars[i - 1]["c"]:
            n += 1
        else:
            break
    return n


def vol_scale(b):
    atr = atr_pct(b)
    r = [math.log(b[i]["c"] / b[i - 1]["c"]) for i in range(1, len(b))
         if not (b[i]["h"] == b[i]["l"] and b[i]["c"] == b[i - 1]["c"])]
    if len(r) < 20:
        return atr
    m = sum(r) / len(r)
    sd = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1))
    return max(atr or 0, 0.8 * 1.25 * sd)


def _pctile(srt, q):
    if not srt:
        return None
    i = (len(srt) - 1) * q
    lo, hi = math.floor(i), math.ceil(i)
    return srt[lo] + (srt[hi] - srt[lo]) * (i - lo)


def walk(entry, steps, side, stop, target):
    L = side == "LONG"
    stop_px = entry * (1 - stop) if L else entry * (1 + stop)
    tgt_px = entry * (1 + target) if L else entry * (1 - target)
    d = 1 if L else -1
    for k, s in enumerate(steps):
        if (s["o"] <= stop_px) if L else (s["o"] >= stop_px):
            return {"ret": d * (s["o"] / entry - 1), "kind": "loss", "days": k + 1}
        if (s["o"] >= tgt_px) if L else (s["o"] <= tgt_px):
            return {"ret": d * (s["o"] / entry - 1), "kind": "win", "days": k + 1}
        hit_s = (s["l"] <= stop_px) if L else (s["h"] >= stop_px)
        hit_t = (s["h"] >= tgt_px) if L else (s["l"] <= tgt_px)
        if hit_s:
            return {"ret": -stop, "kind": "loss", "days": k + 1}
        if hit_t:
            return {"ret": target, "kind": "win", "days": k + 1}
    last = steps[-1]
    return {"ret": d * (last["c"] / entry - 1), "kind": "time", "days": len(steps)}


def summarize(outs):
    n = len(outs)
    if not n:
        return None
    win = sum(1 for o in outs if o["kind"] == "win")
    loss = sum(1 for o in outs if o["kind"] == "loss")
    time_ = [o for o in outs if o["kind"] == "time"]
    rets = sorted(o["ret"] for o in outs)
    mean = 0.0
    for x in rets:
        mean += x
    mean /= n
    var = 0.0
    for x in rets:
        var += (x - mean) ** 2
    sd = math.sqrt(var / max(1, n - 1))
    tr = 0.0
    for o in time_:
        tr += o["ret"]
    days = 0.0
    for o in outs:
        days += o["days"]
    return {"n": n, "pWin": win / n, "pLoss": loss / n, "pTime": len(time_) / n,
            "timeRet": tr / len(time_) if time_ else 0, "ev": mean, "sd": sd, "days": days / n,
            "p05": _pctile(rets, 0.05), "p50": _pctile(rets, 0.5), "p95": _pctile(rets, 0.95)}


def historical(bars, side, H, stop, target):
    b = clean_bars(bars)
    return summarize([walk(b[t]["c"], b[t + 1: t + 1 + H], side, stop, target) for t in range(0, len(b) - H)])


def montecarlo(bars, side, H, stop, target, paths=4000, block=5, seed="st"):
    b = clean_bars(bars)
    rnd = rng(seed)
    rel = []
    for i in range(1, len(b)):
        pc = b[i - 1]["c"]
        rel.append({"o": math.log(b[i]["o"] / pc), "h": math.log(b[i]["h"] / pc),
                    "l": math.log(b[i]["l"] / pc), "c": math.log(b[i]["c"] / pc)})
    if len(rel) < 30:
        return None
    mu = 0.0
    for r in rel:
        mu += r["c"]
    mu /= len(rel)
    outs = []
    for _ in range(paths):
        steps, lp = [], 0.0
        while len(steps) < H:
            st = math.floor(rnd() * len(rel))
            j = 0
            while j < block and len(steps) < H:
                r = rel[(st + j) % len(rel)]
                steps.append({"o": math.exp(lp + r["o"] - mu), "h": math.exp(lp + r["h"] - mu),
                              "l": math.exp(lp + r["l"] - mu), "c": math.exp(lp + r["c"] - mu)})
                lp += r["c"] - mu
                j += 1
        outs.append(walk(1, steps, side, stop, target))
    return summarize(outs)


def _to_fixed4(x: float) -> float:
    return float(f"{x:.4f}")


def analyze(bars, side="LONG", horizon=20, stop=None, target=None, market="US", symbol="", div_yield=0.0,
            borrow=None, paths=4000):
    b = clean_bars(bars)
    H = max(2, round(horizon or 20))
    atr_raw = atr_pct(b)
    if len(b) < H + 40 or atr_raw is None:
        return {"error": f"历史数据不足（需要至少 {H + 40} 个交易日，现有 {len(b)}）"}
    atr = vol_scale(b)
    px = b[-1]["c"]
    tick = tick_size(market, px) / px
    floor = 3 * tick
    stop = stop if stop and stop > 0 else _to_fixed4(max(2 * atr, floor))
    target = target if target and target > 0 else _to_fixed4(max(3 * atr, 1.5 * floor))
    side = "SHORT" if side == "SHORT" else "LONG"
    A = historical(b, side, H, stop, target)
    B = montecarlo(b, side, H, stop, target, paths=paths,
                   seed=f"{symbol}|{side}|{H}|{_js_str(stop)}|{_js_str(target)}")
    n_eff = A["n"] / H
    w = n_eff / (n_eff + K_PRIOR)

    def mix(k):
        return w * A[k] + (1 - w) * B[k]
    m = MARKETS.get(market, MARKETS["US"])
    round_trip = (2 * m["feeBps"] + m["stampBps"] * (1 if market == "ID" else 2)) / 1e4
    days = mix("days")
    br = (borrow if borrow is not None else (m["borrowBase"] or 0)) if side == "SHORT" else 0
    carry = (br + (div_yield or 0 if side == "SHORT" else 0)) * days / 252 if side == "SHORT" else 0
    cost = round_trip + carry
    p_win, p_loss, p_time = mix("pWin"), mix("pLoss"), mix("pTime")
    ev_gross = mix("ev")
    ev_net = ev_gross - cost
    se = mix("sd") / math.sqrt(n_eff + K_PRIOR)
    breakeven = (stop + cost) / (stop + target)
    resolved = p_win + p_loss
    p_cond = p_win / resolved if resolved else 0
    kelly = p_cond - (1 - p_cond) / (target / stop)
    verdict = "positive" if ev_net > se else "negative" if ev_net < -se else "flat"
    return {"side": side, "horizon": H, "stop": stop, "target": target, "atr": atr, "pWin": p_win,
            "pLoss": p_loss, "pTime": p_time, "evGross": ev_gross, "evNet": ev_net, "se": se, "cost": cost,
            "breakeven": breakeven, "kelly": kelly, "verdict": verdict, "weightHist": w,
            "staleDays": stale_run(b), "bars": len(b), "last": b[-1]["t"],
            "hist": A, "mc": B}
