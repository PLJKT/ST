# -*- coding: utf-8 -*-
"""停牌状态：手动标记 + 自动识别。

为什么单独建表：停牌股票按最后成交价记账没错，但它卖不掉、也可能复牌就大跌。
把它当成可交易资产，纪律检查的分母（权益）会被高估，组合风险会被低估。

- 手动：有公告依据时用 POST /api/suspensions 标记（source=manual），复牌后 active=0；
- 自动：scan() 看每只在场持仓近 3 个月日线，末尾连续 ≥ AUTO_DAYS 个交易日
  开=高=低=收=前收 → source=auto；价格恢复跳动会自动解除（只解除 auto，不动 manual）。
"""
from __future__ import annotations

from datetime import datetime

from . import db

AUTO_DAYS = 10
FUND_HINTS = ("MMF", "FUND")


def _key(sym: str) -> str:
    s = (sym or "").upper().strip()
    for suf in (".JK", ".HK", ".SS", ".SZ", ".SI", ".SG"):
        if s.endswith(suf):
            s = s[: -len(suf)]
    return s


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def active_map() -> dict:
    """{本地代码: 停牌记录}，只含 active=1。表不存在时返回空（老库兼容）。"""
    try:
        return {r["symbol"]: r for r in db.query("SELECT * FROM suspensions WHERE active=1")}
    except Exception:
        return {}


def lookup(symbol: str) -> dict | None:
    return active_map().get(_key(symbol))


def list_all() -> list[dict]:
    try:
        return db.query("SELECT * FROM suspensions ORDER BY active DESC, since DESC")
    except Exception:
        return []


def mark(symbol: str, market: str = "", since: str = "", note: str = "", active: bool = True,
         source: str = "manual") -> dict:
    db.init_db()
    rec = {"symbol": _key(symbol), "market": market or "", "since": since or _now()[:10],
           "source": source, "note": note or "", "active": 1 if active else 0, "updated_at": _now()}
    db.replace_into("suspensions", rec)
    return rec


def _flat_run(bars: list[dict]) -> tuple[int, str | None]:
    n, since = 0, None
    for i in range(len(bars) - 1, 0, -1):
        b, p = bars[i], bars[i - 1]
        if b["o"] == b["h"] == b["l"] == b["c"] == p["c"]:
            n += 1
            since = b["t"]
        else:
            break
    return n, since


def scan(history_fn=None) -> dict:
    """扫描在场持仓。history_fn(symbol, market) → bars，缺省用 market.history（3 个月日线）。"""
    db.init_db()
    if history_fn is None:
        from . import market

        def history_fn(sym, mk):
            return (market.history(sym, mk, period="3mo", interval="1d") or {}).get("bars") or []
    current = {r["symbol"]: r for r in list_all()}
    rows = db.query("SELECT DISTINCT symbol, market FROM positions WHERE status='open' "
                    "AND COALESCE(quality,'ok')<>'reject' AND symbol<>''")
    added, cleared, checked = [], [], []
    for r in rows:
        sym = _key(r["symbol"])
        if any(h in sym for h in FUND_HINTS):
            continue
        bars = history_fn(r["symbol"], r["market"])
        if len(bars) < AUTO_DAYS + 2:
            continue
        n, since = _flat_run(bars)
        checked.append({"symbol": sym, "flat_days": n})
        old = current.get(sym)
        if n >= AUTO_DAYS:
            if not old or not old.get("active"):
                rec = mark(sym, r["market"], since, f"价格自 {since} 起连续 {n} 个交易日不动（自动识别，疑似停牌）",
                           True, "auto")
                added.append(rec)
        elif old and old.get("active") and old.get("source") == "auto":
            mark(sym, old.get("market") or r["market"], old.get("since"), (old.get("note") or "") + f"；{_now()[:10]} 价格恢复跳动，自动解除",
                 False, "auto")
            cleared.append(sym)
    return {"added": added, "cleared": cleared, "checked": checked, "active": list(active_map().values())}
