# -*- coding: utf-8 -*-
"""自动复盘：每一笔富途成交，下单那一刻模型怎么看、踩没踩纪律、事后结果如何。

取代「手动记计划」（12-12 → 12-23 共 25 笔成交、0 条计划）：不需要事前操作，
每日同步在 FIFO 重建之后跑 run()，对还没复盘的成交逐笔补上：

- 动作：开多 / 加多 / 减多 / 平多 / 开空 / 加空 / 减空 / 平空（由成交前的净持仓推断）；
- 开仓、加仓：用「成交日之前」最近一年日线跑胜率引擎（app/odds.py，与选股页同一算法），
  记下当时的判定（正期望 / 负期望 / 不显著）、止盈先到概率、净期望；
- 减仓、平仓：记 FIFO 已实现盈亏与持有天数；
- 标记：负期望下单、逆势空头加仓、杠杆 ETF、杠杆 ETF 隔夜、计划外（成交前 3 天没有模拟/预检/记计划）。
digest() 汇总最近 N 天，供每周推送与分析页使用。
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta

from . import db, fifo, odds

REVIEW_SINCE = "2026-09-18"      # 与 ST 台账平仓事件的分界衔接；更早的成交不复盘
HORIZON = 20


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _planned(symbol: str, at: str) -> bool:
    try:
        lo = (datetime.fromisoformat(at) - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
        hi = (datetime.fromisoformat(at) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    r = db.one("SELECT COUNT(*) AS n FROM plan_log WHERE symbol=? AND created_at BETWEEN ? AND ?",
               [symbol.lstrip("0") or symbol, lo, hi]) or {}
    r2 = db.one("SELECT COUNT(*) AS n FROM plan_log WHERE symbol=? AND created_at BETWEEN ? AND ?",
                [symbol, lo, hi]) or {}
    return bool((r.get("n") or 0) + (r2.get("n") or 0))


def classify(fills: list[dict], seeds: list[dict]) -> dict:
    """逐笔推断动作。返回 {deal_id: (action, direction, net_before)}。"""
    net = defaultdict(float)
    for s in seeds or []:
        net[s["symbol"]] += s["qty"]
    out = {}
    for f in fills:
        sgn = fifo.SIGN.get(f["side"])
        if sgn is None or f["qty"] <= 0 or f["status"] in fifo.SKIP_STATUS:
            continue
        before = net[f["symbol"]]
        after = before + sgn * f["qty"]
        if before == 0 or (before > 0) == (sgn > 0):
            direction = "LONG" if sgn > 0 else "SHORT"
            action = ("开" if before == 0 else "加") + ("多" if sgn > 0 else "空")
        else:
            direction = "LONG" if before > 0 else "SHORT"
            if (before > 0 and after < 0) or (before < 0 and after > 0):
                action = "反手" + ("空" if sgn < 0 else "多")
            else:
                action = ("平" if abs(after) < 1e-9 else "减") + ("多" if before > 0 else "空")
        out[f["deal_id"]] = (action, direction, before)
        net[f["symbol"]] = after
    return out


def run(history_fn=None, limit: int = 300) -> dict:
    """对还没复盘的成交补复盘。history_fn(symbol, market) → 2 年日线 bars，缺省走 market.history。"""
    db.init_db()
    if history_fn is None:
        from . import market

        def history_fn(sym, mk):
            return (market.history(sym, mk, period="2y", interval="1d") or {}).get("bars") or []
    fills = db.query("SELECT * FROM futu_fills WHERE account_id=? ORDER BY filled_at, deal_id", [fifo.ACCOUNT])
    if not fills:
        return {"new": [], "note": "没有逐笔成交数据"}
    live = {r["symbol"]: (r["qty"] * (-1 if r["side"] == "SHORT" else 1))
            for r in db.query("SELECT symbol, side, qty FROM positions WHERE account_id=? AND status='open'",
                              [fifo.ACCOUNT])}
    seeds = fifo.seed_lots(fills, live, fills[0]["filled_at"])
    acts = classify(fills, seeds)
    done = {r["deal_id"] for r in db.query("SELECT deal_id FROM trade_reviews")}
    closes = defaultdict(lambda: {"pnl": 0.0, "qty": 0.0, "hold_w": 0.0, "ok": False})
    for e in db.query("SELECT id, pnl, qty, holding_days, quality FROM trade_events WHERE source=?", [fifo.SOURCE]):
        did = e["id"].split(":")[1]
        c = closes[did]
        if e["quality"] == "ok":
            c["pnl"] += e["pnl"] or 0
            c["qty"] += e["qty"] or 0
            c["hold_w"] += (e["holding_days"] or 0) * (e["qty"] or 0)
            c["ok"] = True
    bars_cache: dict = {}
    new = []
    for f in fills:
        if f["deal_id"] in done or f["filled_at"][:10] < REVIEW_SINCE or f["deal_id"] not in acts:
            continue
        if len(new) >= limit:
            break
        action, direction, before = acts[f["deal_id"]]
        sym = f["symbol"]
        flags, rec = [], {"deal_id": f["deal_id"], "account_id": f["account_id"], "symbol": sym,
                          "market": f["market"], "filled_at": f["filled_at"], "action": action,
                          "side": f["side"], "qty": f["qty"], "price": f["price"], "direction": direction,
                          "verdict": None, "p_win": None, "p_loss": None, "ev_net": None, "stop": None,
                          "target": None, "realized_pnl": None, "holding_days": None, "note": ""}
        lev = sym in odds.LEVERED
        if action.startswith(("开", "加", "反手")):
            key = (sym, f["market"])
            if key not in bars_cache:
                try:
                    bars_cache[key] = history_fn(sym, f["market"])
                except Exception as e:  # noqa: BLE001
                    bars_cache[key] = []
                    rec["note"] = f"取行情失败：{type(e).__name__}"
            day = f["filled_at"][:10]
            past = [b for b in bars_cache[key] if (b.get("t") or "") < day][-252:]
            side = "SHORT" if action.endswith("空") else "LONG"
            r = odds.analyze(past, side, HORIZON, market=f["market"], symbol=sym) if past else {"error": "无行情"}
            if r.get("error"):
                rec["note"] = (rec["note"] + "；" if rec["note"] else "") + r["error"]
            else:
                rec.update({"verdict": r["verdict"], "p_win": round(r["pWin"], 4), "p_loss": round(r["pLoss"], 4),
                            "ev_net": round(r["evNet"], 5), "stop": r["stop"], "target": r["target"]})
                if r["verdict"] == "negative":
                    flags.append("负期望下单")
            if side == "SHORT" and action.startswith("加"):
                flags.append("空头加仓")
            if lev:
                flags.append("杠杆ETF")
        c = closes.get(f["deal_id"])
        if c and c["ok"]:
            rec["realized_pnl"] = round(c["pnl"], 2)
            rec["holding_days"] = round(c["hold_w"] / c["qty"], 2) if c["qty"] else None
            # 美股常规时段 6.5 小时：持有超过 0.3 天（7.2 小时）必然跨过一次收盘
            if lev and (rec["holding_days"] or 0) >= 0.3:
                flags.append("杠杆ETF隔夜")
        planned = _planned(sym, f["filled_at"])
        if not planned and action.startswith(("开", "加", "反手")):   # 计划只对开仓/加仓有意义
            flags.append("计划外")
        rec.update({"flags": json.dumps(flags, ensure_ascii=False), "planned": 1 if planned else 0,
                    "reviewed_at": _now()})
        db.replace_into("trade_reviews", rec)
        new.append(rec)
    return {"new": new, "reviewed_total": len(done) + len(new)}


def _rows(since: str) -> list[dict]:
    rows = db.query("SELECT * FROM trade_reviews WHERE filled_at>=? ORDER BY filled_at DESC", [since])
    for r in rows:
        try:
            r["flags"] = json.loads(r.get("flags") or "[]")
        except ValueError:
            r["flags"] = []
    return rows


def digest(days: int = 7) -> dict:
    db.init_db()
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    rows = _rows(since)
    opens = [r for r in rows if (r["action"] or "").startswith(("开", "加", "反手"))]
    closes = [r for r in rows if r["realized_pnl"] is not None]
    verdicts = defaultdict(int)
    for r in opens:
        verdicts[r["verdict"] or "无判定"] += 1
    flags = defaultdict(int)
    for r in rows:
        for x in r["flags"]:
            flags[x] += 1
    wins = [r for r in closes if r["realized_pnl"] > 0]
    pnl = round(sum(r["realized_pnl"] for r in closes), 2)
    out = {"days": days, "since": since[:10], "trades": len(rows), "opens": len(opens), "closes": len(closes),
           "verdicts": dict(verdicts), "flags": dict(flags), "realized_pnl": pnl,
           "close_win_rate": round(len(wins) / len(closes), 4) if closes else None,
           "planned": sum(1 for r in rows if r["planned"]),
           "symbols": sorted({r["symbol"] for r in rows})}
    lines = [f"近 {days} 天成交 {len(rows)} 笔（{'、'.join(out['symbols']) or '—'}）：开/加仓 {len(opens)}，减/平仓 {len(closes)}"]
    if opens:
        lines.append("开/加仓时模型判定：" + "，".join(f"{({'positive': '正期望', 'negative': '负期望', 'flat': '不显著'}).get(k, k)} {v}"
                                              for k, v in sorted(verdicts.items(), key=lambda kv: -kv[1])))
    if closes:
        lines.append(f"已实现 {pnl:+,.2f}（{len(wins)}/{len(closes)} 笔盈利）")
    if flags:
        lines.append("标记：" + "，".join(f"{k} {v}" for k, v in sorted(flags.items(), key=lambda kv: -kv[1])))
    out["text"] = "\n".join(lines)
    return out


def summary(limit: int = 40) -> dict:
    db.init_db()
    rows = _rows("0000")[:limit]
    chk = db.get_meta("fifo_check") or {}
    return {"recent": rows, "week": digest(7), "month": digest(30), "fifo": chk,
            "total": (db.one("SELECT COUNT(*) AS n FROM trade_reviews") or {}).get("n", 0)}
