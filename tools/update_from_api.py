# -*- coding: utf-8 -*-
"""把富途 OpenAPI 快照并入台账（可重复执行）。

做三件事，全部幂等：
  1. 把 `data/futu_api/latest.json` 里「晚于台账最后一条流水」的记录补进 cash_flows；
     英文交易类型按白名单映射成台账的中文类型，**映射不到的整行跳过并报出来**，
     不做猜测式归类。
  2. 用券商侧 positions 覆盖 futu_main 的在场持仓，并把 positions_snapshot 更新到快照时间。
  3. 由 cash_flows 末尾余额重算 cash_balances（与 statement.import_file 同一逻辑）。

用法：
    python -X utf8 tools/update_from_api.py --dry-run
    python -X utf8 tools/update_from_api.py
"""
import argparse
import hashlib
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import db, statement  # noqa: E402

SNAPSHOT = os.path.join(ROOT, "data", "futu_api", "latest.json")
ACCOUNT = "futu_main"

# 英文交易类型 → 台账中文类型（只列确认过的，缺了就跳过）
TYPE_MAP = {
    "Bank Transfer Deposit": "银行转存",
    "Bank Transfer Withdrawal": "银行转取",
    "Asset Transfer": "资产迁移",
    "Currency Exchange": "货币兑换",
    "Auto Currency Exchange": "货币兑换",
    "Stock Buy Execution": "股票买入成交",
    "Stock Sell Execution": "股票卖出成交",
    "Stock Buy Fee": "股票买入费用",
    "Stock Sell Fee": "股票卖出费用",
    "ETFs Buy Execution": "ETFs买入成交",
    "ETFs Sell Execution": "ETFs卖出成交",
    "ETFs Buy Fee": "ETFs买入费用",
    "ETFs Sell Fee": "ETFs卖出费用",
    "Cash Dividend": "现金股息",
    "Stock Dividend": "现金分红",
    "Dividend Tax": "股息税",
    "Withholding Tax": "非美国居民预扣税",
    "Financing Interest": "融资/欠款利息",
    "Interest": "融资/欠款利息",
    "Borrowing Fee": "融券费用",
    "Short Sale Fee": "融券费用",
    "Fund Subscription": "基金申购",
    "Fund Redemption": "基金赎回",
    # 同一类型的复数写法（API 里两种拼法都存在）
    "Bank Transfer Deposits": "银行转存",
    "Bank Transfer Withdrawals": "银行转取",
    "Margin/Debit Interest": "融资/欠款利息",
    "NRA Withholding Tax": "非美国居民预扣税",
    "Securities Borrowing Fee": "融券费用",
    "Short Sale Dividend": "卖空股息",
}


def _parse_balance(s: str):
    """"Balance: 31,415.22 USD" → (31415.22, "USD")"""
    txt = (s or "").replace("Balance:", "").strip()
    parts = txt.split()
    if len(parts) < 2:
        return None, ""
    try:
        return float(parts[0].replace(",", "")), parts[1].upper()
    except ValueError:
        return None, ""


def _num(s: str) -> float:
    return float((s or "0").replace(",", "").replace("+", "").strip() or 0)


def _row_id(account: str, r: dict) -> str:
    """同一行流水永远得到同一个 id，重复导入不会重复记账。"""
    key = (f"{account}|{r['occurred_at']}|{r['trade_type']}|{r['symbol']}|"
           f"{r['amount']}|{r['balance']}|{r['ccy']}")
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    raw = json.load(open(SNAPSHOT, encoding="utf-8"))
    generated = raw.get("generated_at") or ""
    logs = raw.get("cash_logs") or []

    db.init_db()  # 确保隔离区等新表存在
    rows = []
    unknown = []
    quarantine = []   # 进隔离区的原始行：不猜类型，也不阻塞其余行入账

    def _q(r, name, reason):
        unknown.append(f"{name} ({reason})" if reason != "类型未映射" else name)
        quarantine.append((r, name, reason))

    for r in logs:
        name = (r.get("transaction_name") or "").strip()
        t = TYPE_MAP.get(name)
        if not t:
            _q(r, name, "类型未映射")
            continue
        bal, ccy = _parse_balance(r.get("balance"))
        if bal is None or not ccy:
            _q(r, name, "余额无法解析")
            continue
        try:
            ts = datetime.strptime(r["created_time"], "%m/%d/%Y %H:%M:%S")
        except (KeyError, ValueError):
            _q(r, name, "时间无法解析")
            continue
        rows.append({
            "trade_type": t, "symbol": (r.get("symbol") or "").strip(),
            "name": (r.get("stock_name") or "").strip(),
            "amount": _num(r.get("cash_change")),
            "balance": bal, "ccy": ccy,
            "occurred_at": ts.strftime("%Y-%m-%d %H:%M:%S"),
        })

    # 分界：CSV 导入覆盖到哪一天。API 只补这天之后的行，避免与 CSV 历史重复记账。
    csv_end = db.query("SELECT MAX(occurred_at) AS m FROM cash_flows "
                       "WHERE account_id=? AND source_file LIKE '%.csv'", (ACCOUNT,))[0]["m"] or ""
    last = db.query("SELECT MAX(occurred_at) AS m FROM cash_flows WHERE account_id=?", (ACCOUNT,))[0]["m"] or ""
    have = {r["id"] for r in db.query("SELECT id FROM cash_flows WHERE account_id=?", (ACCOUNT,))}
    new_rows = []
    for r in sorted(rows, key=lambda x: x["occurred_at"]):
        if r["occurred_at"] <= csv_end:
            continue
        if _row_id(ACCOUNT, r) in have:
            continue
        new_rows.append(r)
    backfill = [r for r in new_rows if r["occurred_at"] <= last]
    print(f"快照 {generated}：可映射 {len(rows)} 行，台账尾 {last}，待补 {len(new_rows)} 行"
          + (f"（其中 {len(backfill)} 行补历史跳过）" if backfill else ""))
    if unknown:
        print(f"跳过 {len(unknown)} 行（类型或余额无法确定，不猜）：")
        for u in sorted(set(unknown)):
            print("   -", u)
    from collections import Counter
    print("待补行类型：", dict(Counter(f"{r['trade_type']}/{r['ccy']}" for r in new_rows)))

    # ── 隔离区：只收 CSV 分界之后的行（之前的历史由 CSV 台账负责）──
    def _qts(r):
        try:
            return datetime.strptime(r.get("created_time") or "", "%m/%d/%Y %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return ""
    known_q = {x["id"] for x in db.query("SELECT id FROM cash_flows_pending")}
    fresh_q = []
    for r, name, reason in quarantine:
        ts = _qts(r)
        if ts and ts <= csv_end:
            continue
        qid = hashlib.sha1(json.dumps(r, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
        if qid in known_q:
            continue
        fresh_q.append((qid, r, name, reason, ts))
    open_q = db.one("SELECT COUNT(*) AS n FROM cash_flows_pending WHERE resolved=0")["n"] + len(fresh_q)
    print(f"隔离区：新增 {len(fresh_q)} 行，未处理合计 {open_q} 行")
    if not args.dry_run and fresh_q:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with db.db() as conn:
            for qid, r, name, reason, ts in fresh_q:
                conn.execute(
                    "INSERT OR IGNORE INTO cash_flows_pending"
                    "(id,account_id,transaction_name,reason,symbol,amount,balance,occurred_at,raw,first_seen,resolved)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                    (qid, ACCOUNT, name, reason, (r.get("symbol") or "").strip(),
                     str(r.get("cash_change") or ""), str(r.get("balance") or ""), ts,
                     json.dumps(r, ensure_ascii=False), now))

    src = os.path.basename(SNAPSHOT)
    if not args.dry_run and new_rows:
        with db.db() as conn:
            for r in new_rows:
                rid = _row_id(ACCOUNT, r)
                conn.execute(
                    "INSERT OR REPLACE INTO cash_flows"
                    "(id,account_id,trade_type,symbol,name,amount,balance,ccy,occurred_at,source_file)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (rid, ACCOUNT, r["trade_type"], r["symbol"], r["name"],
                     r["amount"], r["balance"], r["ccy"], r["occurred_at"], src))
            conn.execute(
                "INSERT OR REPLACE INTO statement_files"
                "(account_id,file,sha1,rows,period_start,period_end,cash_end,imported_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (ACCOUNT, src, hashlib.sha1(json.dumps(raw, sort_keys=True).encode()).hexdigest(),
                 len(new_rows), new_rows[0]["occurred_at"], new_rows[-1]["occurred_at"],
                 "", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))

    # 现金余额：与 import_file 同源，取流水末尾余额
    cash = {}
    for r in db.query("SELECT ccy, balance FROM cash_flows WHERE account_id=? ORDER BY occurred_at", (ACCOUNT,)):
        cash[r["ccy"]] = float(r["balance"])
    print("流水末尾余额：", {k: round(v, 2) for k, v in cash.items()})

    # ── 持仓：按券商最新持仓覆盖 futu_main ──
    acc = next((a for a in raw.get("accounts") or [] if (a.get("positions") or [])), None) or {}
    live = []
    for p in acc.get("positions") or []:
        qty = float(p.get("qty") or 0)
        if not qty:
            continue
        code = (p.get("code") or "")
        market = "HK" if code.startswith("HK.") else "US"
        sym = code.split(".", 1)[-1]
        # 负数数量是空头：数量存正、方向记 SHORT，市值按负号计（否则会被 hygiene 判成坏数据）
        live.append({
            "id": f"{ACCOUNT}:{sym}:L", "symbol": sym, "market": market,
            "ccy": (p.get("currency") or "USD").upper(),
            "qty": abs(qty), "side": "SHORT" if qty < 0 else "LONG",
            # 成本价保留券商原样：富途在「累计已实现 > 剩余持仓成本」时会给出负成本，
            # 取绝对值会把这部分盈亏算错（SQQQ 曾因此少算 32.76 USD 并显示成 0.33 的正成本）
            "avg_cost": float(p.get("cost") or 0),
            "st_price": float(p.get("price") or 0),
            "name": p.get("name") or "",
        })
    print("券商在场持仓：", [(x["symbol"], ("-" if x["side"] == "SHORT" else "") + f"{x['qty']:g}", x["ccy"])
                          for x in live])

    existing = db.query("SELECT id, symbol, qty FROM positions WHERE account_id=? AND status='open'", (ACCOUNT,))
    keep = {x["id"] for x in live}
    gone = [e for e in existing if e["id"] not in keep]
    if gone:
        print("券商已无、台账仍 open：", [(g["symbol"], g["qty"]) for g in gone])

    if not args.dry_run:
        for x in live:
            db.replace_into("positions", {
                "id": x["id"], "account_id": ACCOUNT, "symbol": x["symbol"],
                "name": x["name"], "market": x["market"], "ccy": x["ccy"],
                "side": x["side"], "qty": x["qty"], "avg_cost": x["avg_cost"],
                "st_price": x["st_price"], "status": "open",
                "source": f"futu:openapi:{generated[:10]}",
                "note": f"券商快照 {generated[:16]}",
            })
        for g in gone:
            full = db.one("SELECT * FROM positions WHERE id=?", [g["id"]]) or {}
            full = {k: v for k, v in full.items() if k != "quality_note"}
            full.update({"qty": 0.0, "status": "closed", "quality": "reject",
                         "note": f"券商快照 {generated[:16]} 已无此持仓，置为平仓"})
            db.replace_into("positions", full)
        db.set_meta("positions_snapshot", generated[:16])
        # 资产构成：现金之外还有「货基/基金资产」与「待结算」，不记下来权益就会少算一大块
        f = acc.get("funds") or {}

        def _f(key):
            try:
                return round(float(f.get(key) or 0), 2)
            except (TypeError, ValueError):
                return None
        breakdown = {
            "as_of": generated[:16],
            "total_assets": _f("total_assets"),
            "cash": _f("cash"),
            "fund_assets": _f("funds_assets"),
            "pending_asset": _f("pending_asset"),
            "securities_assets": _f("securities_assets"),
            "long_mv": _f("long_mv"),
            "short_mv": _f("short_mv"),
            "frozen_cash": _f("frozen_cash"),
        }
        db.set_meta("futu_assets_breakdown", breakdown)
        print("资产构成：", breakdown)
        for ccy, amount in cash.items():
            db.replace_into("cash_balances", {
                "account_id": ACCOUNT, "ccy": ccy, "amount": amount,
                "as_of": (new_rows[-1]["occurred_at"] if new_rows else last)[:16],
                "source": f"futu:api:{src}",
            })
        print("已写入：流水 %d 行 / 持仓 %d 只 / 快照 %s" % (len(new_rows), len(live), generated[:16]))
        # ── 逐笔成交 → FIFO 平仓事件（要在持仓更新之后：期初批次靠券商现持仓反推）──
        try:
            from app import fifo
            n = fifo.ingest(raw.get("fills") or [])
            if raw.get("fill_errors"):
                print(f"逐笔成交采集报错 {len(raw['fill_errors'])} 处（首条：{raw['fill_errors'][0][:100]}）")
            chk = fifo.build()
            if chk.get("fills"):
                print(f"FIFO：成交 {chk['fills']} 笔（{chk['first_fill'][:10]} 起，本次写入 {n}），"
                      f"分界 {chk['cutoff']} 之后平仓事件 {chk['events_new']} 条（成本未知 {chk['rejected']} 条），"
                      f"持仓核对差异 {len(chk['position_diffs'])} 只")
            else:
                print("FIFO：" + chk.get("note", "无成交数据"))
        except Exception as e:  # 成交重建失败不阻塞资金流水与持仓入账
            print(f"FIFO 重建失败（不影响入账）：{type(e).__name__}: {e}")
    else:
        print("（dry-run，未写入）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
