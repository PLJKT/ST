# -*- coding: utf-8 -*-
"""计划 vs 实际：成交之前有没有先做过「模拟 / 纪律预检」。

- 本地服务上每次调用 /api/simulate 或 /api/positions/check 都会在 plan_log 记一笔计划；
- 每日同步时 audit() 把新的买卖成交逐笔对上计划：同一代码、成交前 PLAN_WINDOW_DAYS 天内有计划 → 计划内，
  否则 → 计划外；
- 只核对「开始追踪」之后的成交（meta.plan_tracking_since，首次调用时写入），历史成交不会被一股脑判成计划外。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import db

PLAN_WINDOW_DAYS = 3
TRADE_TYPES = ("股票买入成交", "股票卖出成交", "ETFs买入成交", "ETFs卖出成交")


def _key(sym: str) -> str:
    s = (sym or "").upper().strip()
    for p in ("US.", "HK.", "SH.", "SZ."):
        if s.startswith(p):
            s = s[len(p):]
    for suf in (".HK", ".JK", ".SS", ".SZ", ".SG"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return s.lstrip("0") or s


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def tracking_since() -> str:
    v = db.get_meta("plan_tracking_since")
    if not v:
        v = _now()
        db.set_meta("plan_tracking_since", v)
    return v


def log_plan(account: str, symbol: str, side: str, qty: float, source: str, verdict: str = "",
             note: str = "") -> bool:
    """记一笔计划。失败不影响主流程。"""
    try:
        db.init_db()
        tracking_since()
        db.execute("INSERT INTO plan_log(created_at,account_id,symbol,side,qty,source,verdict,note)"
                   " VALUES (?,?,?,?,?,?,?,?)",
                   (_now(), account or "", _key(symbol), (side or "").upper(), float(qty or 0),
                    source, verdict or "", note or ""))
        return True
    except Exception:
        return False


def audit() -> dict:
    """把追踪开始后、尚未核对的成交逐笔对上计划。返回本次新核对的结果。"""
    db.init_db()
    since = tracking_since()
    done = {r["cash_flow_id"] for r in db.query("SELECT cash_flow_id FROM trade_plan_audit")}
    ph = ",".join("?" * len(TRADE_TYPES))
    trades = db.query(f"SELECT * FROM cash_flows WHERE trade_type IN ({ph}) AND occurred_at>=? "
                      "ORDER BY occurred_at", list(TRADE_TYPES) + [since])
    plans = db.query("SELECT * FROM plan_log ORDER BY created_at")
    new = []
    for t in trades:
        if t["id"] in done:
            continue
        at = datetime.strptime(t["occurred_at"][:19], "%Y-%m-%d %H:%M:%S")
        lo = (at - timedelta(days=PLAN_WINDOW_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
        hi = (at + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        sym = _key(t["symbol"])
        hit = next((p for p in reversed(plans)
                    if p["symbol"] == sym and lo <= p["created_at"] <= hi), None)
        rec = {"cash_flow_id": t["id"], "account_id": t["account_id"], "symbol": sym,
               "trade_type": t["trade_type"], "amount": t["amount"], "ccy": t["ccy"],
               "occurred_at": t["occurred_at"], "planned": 1 if hit else 0,
               "plan_id": hit["id"] if hit else None, "checked_at": _now()}
        db.replace_into("trade_plan_audit", rec)
        new.append(rec)
    return {"since": since, "new": new, "new_unplanned": [r for r in new if not r["planned"]]}


def summary(limit: int = 20) -> dict:
    db.init_db()
    since = db.get_meta("plan_tracking_since")
    rows = db.query("SELECT * FROM trade_plan_audit ORDER BY occurred_at DESC")
    n = len(rows)
    planned = sum(1 for r in rows if r["planned"])
    return {"since": since, "trades": n, "planned": planned, "unplanned": n - planned,
            "planned_ratio": round(planned / n, 4) if n else None,
            "plans_logged": (db.one("SELECT COUNT(*) AS n FROM plan_log") or {}).get("n", 0),
            "recent_unplanned": [r for r in rows if not r["planned"]][:limit],
            "window_days": PLAN_WINDOW_DAYS}
