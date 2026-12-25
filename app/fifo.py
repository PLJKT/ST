# -*- coding: utf-8 -*-
"""富途逐笔成交 → FIFO 平仓事件（trade_events, source='futu:fills'）。

为什么：资金流水只有金额、没有数量和价格，原来的平仓事件停在 2026-09-17（ST 台账导出），
之后的成交都进不了胜率 / 赔率 / 期望 / 交易归因。fills_history 有逐笔数量、价格、时间，
按 FIFO 配对就能自动产出平仓事件和真实持有天数。

规则：
- 方向：BUY / BUY_BACK 为 +，SELL / SELL_SHORT 为 −；多空共用一条有符号的 FIFO 队列；
- 只产出「分界日」之后的平仓事件，分界日 = 非 futu:fills 来源的平仓事件最后一天，
  之前的仍以 ST 台账为准，不重复记；但 FIFO 队列用全部成交建，保证分界后的成本正确；
- 2024-08-03 同号迁移随迁的持仓（01519 / AVGO）作为期初批次预置；
- 平仓时队列里找不到对应开仓（开仓早于成交数据覆盖范围）→ 这部分记 quality=reject，
  不编造成本，不进任何统计；
- 盈亏为毛盈亏（费用在「成本侵蚀」里单独统计，与 ST 台账事件口径一致）；
- 每次全量重建（先删 futu:fills 再写），幂等；结束后用券商持仓核对队列余量。
"""
from __future__ import annotations

import json
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from . import db

ACCOUNT = "futu_main"
SOURCE = "futu:fills"
FUTU_TZ = timezone(timedelta(hours=8))          # 富途流水时间按 UTC+8 记，成交时间与之对齐
CARRIED = [  # 2024-08-03 子账户迁移随迁持仓（见 tools/import_futu_hist.py CARRIED）
    {"symbol": "01519", "market": "HK", "ccy": "HKD", "qty": 8000.0, "price": 7.39},
    {"symbol": "AVGO", "market": "US", "ccy": "USD", "qty": -10.0, "price": 130.03},
]
CARRIED_AT = "2024-08-03 00:00:00"
SIGN = {"BUY": 1, "BUY_BACK": 1, "SELL": -1, "SELL_SHORT": -1}
SKIP_STATUS = {"CANCELLED", "CANCELED", "FAILED", "DELETED", "DISABLED"}


def _ts(v) -> str:
    """微秒时间戳 / 秒 / 字符串 → 'YYYY-MM-DD HH:MM:SS'（UTC+8）。"""
    if v in (None, ""):
        return ""
    s = str(v).strip()
    if s.replace(".", "").isdigit():
        x = float(s)
        x = x / 1e6 if x > 1e12 else (x / 1e3 if x > 1e10 else x)
        return datetime.fromtimestamp(x, FUTU_TZ).strftime("%Y-%m-%d %H:%M:%S")
    return s.replace("T", " ").replace("/", "-")[:19]


def _num(v) -> float:
    try:
        return float(str(v or "0").replace(",", ""))
    except ValueError:
        return 0.0


def ingest(raw_fills: list[dict]) -> int:
    """把采集到的原始成交写进 futu_fills（按 deal_id 去重）。返回写入条数。"""
    db.init_db()
    n = 0
    with db.db() as conn:
        for f in raw_fills or []:
            did = str(f.get("deal_id") or "").strip()
            code = str(f.get("code") or "")
            if not did or "." not in code:
                continue
            mk, sym = code.split(".", 1)
            conn.execute(
                "INSERT OR REPLACE INTO futu_fills(deal_id,account_id,order_id,code,symbol,market,ccy,side,qty,price,"
                "filled_at,status,raw) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (did, ACCOUNT, str(f.get("order_id") or ""), code, sym, mk, "HKD" if mk == "HK" else "USD",
                 str(f.get("trd_side") or "").upper(), _num(f.get("qty")), _num(f.get("price")),
                 _ts(f.get("create_time") or f.get("updated_time")), str(f.get("status") or "").upper(),
                 json.dumps(f, ensure_ascii=False)))
            n += 1
    return n


def cutoff() -> str:
    r = db.one("SELECT MAX(substr(occurred_at,1,10)) AS d FROM trade_events WHERE account_id=? "
               "AND COALESCE(source,'')<>?", [ACCOUNT, SOURCE]) or {}
    return r.get("d") or "0000-00-00"


def _days(a: str, b: str) -> float:
    try:
        return round((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 86400, 2)
    except ValueError:
        return None


def replay(fills: list[dict], seeds: list[dict] | None = None):
    """纯函数：返回 (平仓事件, 期末队列 {symbol: [(qty, price, at)]})。fills 需按时间排序。

    seeds：期初批次 [{symbol, market, ccy, qty(有符号), price(None=成本未知), at}]。
    与成本未知的批次配对的数量，记 quality=reject（不编造成本、不进统计）。
    """
    lots = defaultdict(deque)                     # symbol → deque[[signed_qty, price, at]]
    for c in seeds or []:
        lots[c["symbol"]].append([c["qty"], c.get("price"), c.get("at") or CARRIED_AT])
    events = []
    for f in fills:
        s = SIGN.get(f["side"])
        if s is None or f["qty"] <= 0 or f["status"] in SKIP_STATUS:
            continue
        sym = f["symbol"]
        q = s * f["qty"]
        dq = lots[sym]
        ok_q, ok_pnl, hold_w, bad_q = 0.0, 0.0, 0.0, 0.0
        while q and dq and (dq[0][0] > 0) != (q > 0):      # 与队首方向相反 → 平仓
            lot = dq[0]
            take = min(abs(q), abs(lot[0]))
            if lot[1] is None:
                bad_q += take
            else:
                ok_pnl += ((f["price"] - lot[1]) if lot[0] > 0 else (lot[1] - f["price"])) * take
                hold_w += (_days(lot[2], f["filled_at"]) or 0) * take
                ok_q += take
            lot[0] += take if lot[0] < 0 else -take
            q += -take if q > 0 else take
            if abs(lot[0]) < 1e-9:
                dq.popleft()
        closing_long = s < 0                                 # 卖出 → 平的是多头
        base = {"deal_id": f["deal_id"], "symbol": sym, "market": f["market"], "ccy": f["ccy"],
                "event_type": "close_long" if closing_long else "close_short",
                "side": "SELL" if closing_long else "BUY", "price": f["price"], "occurred_at": f["filled_at"]}
        if ok_q:
            events.append({**base, "qty": ok_q, "pnl": round(ok_pnl, 2), "holding_days": round(hold_w / ok_q, 2),
                           "quality": "ok", "quality_note": ""})
        if bad_q:
            events.append({**base, "qty": bad_q, "pnl": 0.0, "holding_days": None, "quality": "reject",
                           "quality_note": "开仓早于逐笔成交覆盖范围，成本未知，不计盈亏"})
        if q:                                                # 剩余数量 = 新开仓（或反手）
            dq.append([q, f["price"], f["filled_at"]])
    end = {sym: [tuple(x) for x in dq] for sym, dq in lots.items() if dq}
    return events, end


def seed_lots(fills: list[dict], live: dict, first_at: str) -> list[dict]:
    """期初批次：
    1) 成交覆盖到 2024-08-05（综合户开户）→ 预置迁移随迁持仓（成本已知）；
    2) 其余差额 = 券商现持仓 − 成交净额（− 随迁），数量是精确的，但成本未知 → price=None。
    这样不管接口能回溯多远，期末余量都和券商对得上，覆盖范围外的开仓只会被标成 reject。"""
    seeds = []
    net = defaultdict(float)
    meta = {}
    for f in fills:
        s = SIGN.get(f["side"])
        if s is None or f["qty"] <= 0 or f["status"] in SKIP_STATUS:
            continue
        net[f["symbol"]] += s * f["qty"]
        meta[f["symbol"]] = (f["market"], f["ccy"])
    if first_at[:10] <= "2024-08-05":
        for c in CARRIED:
            seeds.append({**c, "at": CARRIED_AT})
            net[c["symbol"]] += c["qty"]
    before = (datetime.fromisoformat(first_at) - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
    for sym in set(net) | set(live):
        gap = round(live.get(sym, 0) - net.get(sym, 0), 6)
        if abs(gap) > 1e-6:
            mk, ccy = meta.get(sym, ("HK" if sym.isdigit() else "US", "HKD" if sym.isdigit() else "USD"))
            seeds.append({"symbol": sym, "market": mk, "ccy": ccy, "qty": gap, "price": None, "at": before})
    return seeds


def build(write: bool = True) -> dict:
    db.init_db()
    fills = db.query("SELECT * FROM futu_fills WHERE account_id=? ORDER BY filled_at, deal_id", [ACCOUNT])
    if not fills:
        return {"fills": 0, "events": 0, "note": "还没有逐笔成交数据（fills_history 未采集到）"}
    first = fills[0]["filled_at"]
    live = {r["symbol"]: (r["qty"] * (-1 if r["side"] == "SHORT" else 1))
            for r in db.query("SELECT symbol, side, qty FROM positions WHERE account_id=? AND status='open'", [ACCOUNT])}
    seeds = seed_lots(fills, live, first)
    events, end = replay(fills, seeds)
    cut = cutoff()
    new = [e for e in events if e["occurred_at"][:10] > cut]
    # 核对：FIFO 期末余量 vs 券商在场持仓（按构造应为 0 差；不为 0 说明有成交缺失或券商持仓口径变了）
    fifo_end = {s: round(sum(x[0] for x in lots), 6) for s, lots in end.items()}
    diffs = {s: {"fifo": fifo_end.get(s, 0), "broker": live.get(s, 0)}
             for s in set(fifo_end) | set(live) if abs(fifo_end.get(s, 0) - live.get(s, 0)) > 1e-6}
    check = {"at": datetime.now().strftime("%Y-%m-%d %H:%M"), "fills": len(fills), "first_fill": first,
             "cutoff": cut, "events_total": len(events), "events_new": len(new),
             "rejected": sum(1 for e in new if e["quality"] == "reject"),
             "position_diffs": diffs,
             "seeds": [{k: v for k, v in x.items() if k != "at"} for x in seeds]}
    if write:
        with db.db() as conn:
            conn.execute("DELETE FROM trade_events WHERE source=?", [SOURCE])
            for i, e in enumerate(new):
                conn.execute(
                    "INSERT OR REPLACE INTO trade_events(id,account_id,symbol,name,market,ccy,event_type,side,qty,price,"
                    "pnl,occurred_at,source,quality,quality_note,holding_days) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f"futu_fill:{e['deal_id']}:{i}", ACCOUNT, e["symbol"], "", e["market"], e["ccy"],
                     e["event_type"], e["side"], e["qty"], e["price"], e["pnl"], e["occurred_at"], SOURCE,
                     e["quality"], e["quality_note"], e["holding_days"]))
        db.set_meta("fifo_check", check)
    return check
