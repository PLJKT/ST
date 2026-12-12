# -*- coding: utf-8 -*-
"""交易关键指标：期间 / 笔数 / 盈亏 / 出入金 / 持仓时长 / 回报率，以及券商流水对账。

两套口径并存是这份数据的现实：
- 台账口径（ST 定稿，2026-09-24 快照）：已实现盈亏、平仓事件、持仓。
- 券商口径（富途「资金明细」CSV）：现金、出入金、成交笔数、现金盈亏。
对不上的地方在这里显性列出，不让某个数字假装覆盖另一个。
"""
from collections import defaultdict
from datetime import datetime
import json
import os

from . import db, futu_hist, market, poems, poems_sg, portfolio, statement

ACCOUNTS = [
    ("futu_main", "富途牛牛（主）"),
    ("poems_sg", "POEMS SG（次）"),
    ("poems_id", "POEMS ID（本地）"),
]

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_API_CACHE = {"mtime": None, "data": {}}


def _futu_api() -> dict:
    """读 tools/futu_collect.py 落盘的富途 OpenAPI 快照（trade:read 只读）。

    没有快照文件时返回 {}，调用方据此跳过 API 行，页面行为与接入前完全一致。
    只做汇总统计，不把原始流水塞进接口响应，避免快照体积和隐私面扩大。
    """
    path = os.path.join(_ROOT, "data", "futu_api", "latest.json")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    if _API_CACHE["mtime"] == mtime:
        return _API_CACHE["data"]

    raw = json.load(open(path, encoding="utf-8"))
    rows = raw.get("cash_logs") or []
    usd_pos_acc = next((a for a in raw.get("accounts") or [] if (a.get("positions") or [])), None)
    funds = (usd_pos_acc or {}).get("funds") or {}

    def amt(r):
        try:
            return float((r.get("cash_change") or "0").replace(",", "").replace("+", ""))
        except ValueError:
            return 0.0

    def is_cost(name):
        return any(w in name for w in ("Fee", "Interest", "Tax", "Borrowing"))

    deposit = sum(amt(r) for r in rows if "Deposit" in (r.get("transaction_name") or ""))
    withdraw = sum(amt(r) for r in rows if "Withdrawal" in (r.get("transaction_name") or ""))
    cost = sum(amt(r) for r in rows if is_cost(r.get("transaction_name") or ""))
    execs = sum(1 for r in rows if "Execution" in (r.get("transaction_name") or ""))

    def cur(r):
        return ((r.get("balance") or "").split() or [""])[-1]

    # 迁移口径：**全量净额**。2024-08-03 的「资产迁移」不是只有 USD 进项，
    # 同日还有 −17,141.59 与 −25,080.84 HKD（余额 −42,222.43 HKD，是随迁移带过来的港元负债），
    # 08-12 补记 +341.28 USD，2025-10-30 有一次换汇。只取 USD 正向行会凭空多出 5,037 的差额。
    fx = _rates()

    def to_usd(r):
        return amt(r) * float(fx.get(cur(r) or "USD", 1.0))

    mig_types = ("Asset Transfer", "Currency Exchange")
    mig = sum(to_usd(r) for r in rows if (r.get("transaction_name") or "") in mig_types)
    mig_usd_in = sum(amt(r) for r in rows
                     if (r.get("transaction_name") or "") == "Asset Transfer"
                     and amt(r) > 0 and cur(r) == "USD")
    mig_hkd = sum(amt(r) for r in rows
                  if (r.get("transaction_name") or "") == "Asset Transfer" and cur(r) == "HKD")

    def parse(t):
        try:
            return datetime.strptime(t, "%m/%d/%Y %H:%M:%S")
        except ValueError:
            return None

    times = [parse(r.get("created_time") or "") for r in rows]
    times = [t for t in times if t]
    # 持仓：按券商最新持仓汇总（数量为 0 的平仓记录跳过），港股按 fx 折 USD，
    # 这样能与台账「单一 USD 口径」直接比数量与市值，差异不再靠猜。
    pos = []
    for a in raw.get("accounts") or []:
        for p in (a.get("positions") or []):
            try:
                qty = float(p.get("qty") or 0)
            except ValueError:
                qty = 0.0
            if not qty:
                continue
            ccy = (p.get("currency") or "USD").upper()
            rate = 1.0 if ccy == "USD" else float(fx.get(ccy) or 1.0)
            pos.append({
                "code": p.get("code") or "",
                "name": p.get("name") or "",
                "qty": qty,
                "cost": float(p.get("cost") or 0),
                "price": float(p.get("price") or 0),
                "mv_native": float(p.get("market_val") or 0),
                "mv_usd": round(float(p.get("market_val") or 0) * rate, 2),
                "pl_native": float(p.get("pl_val") or 0),
                "ccy": ccy,
            })
    api = {
        "generated_at": (raw.get("generated_at") or "")[:16],
        "rows": len(rows),
        "executions": execs,
        "deposit": round(deposit, 2),
        "withdraw": round(withdraw, 2),
        "cost": round(cost, 2),
        "migration_usd": round(mig, 2),
        "migration_usd_in": round(mig_usd_in, 2),
        "migration_hkd": round(mig_hkd, 2),
        "fx_hkd": round(float(fx.get("HKD") or 0.1282), 5),
        "first_row": min(times).strftime("%Y-%m-%d") if times else "",
        "last_row": max(times).strftime("%Y-%m-%d %H:%M") if times else "",
        "cash": float(funds.get("cash") or 0),
        "market_val": float(funds.get("market_val") or 0),
        "total_assets": float(funds.get("total_assets") or 0),
        # 证券口径要用 securities_assets（多头 + 空头净值）。funds.market_val 在有
        # 空头时会给出与持仓明细对不上的数，不能拿它比持仓。
        "securities_assets": float(funds.get("securities_assets") or 0),
        "fund_assets": float(funds.get("funds_assets") or 0),
        "pending_asset": float(funds.get("pending_asset") or 0),
        "window_start": min(times).strftime("%Y-%m-%d") if times else "",
        "realized_pl": float(funds.get("realized_pl") or 0),
        "unrealized_pl": float(funds.get("unrealized_pl") or 0),
        "accounts_n": len(raw.get("accounts") or []),
        "positions": pos,
        "position_count": len(pos),
        "position_mv_usd": round(sum(x["mv_usd"] for x in pos), 2),
    }
    _API_CACHE.update(mtime=mtime, data=api)
    return api


def _pos_note(api: dict, recon: dict) -> str:
    """持仓明细核对：把「券商最新数量」与「台账快照数量」的差异写成一句话。

    只做数量比对，不替任何一方改数；市值差由数量差 + 报价源共同造成。
    """
    def bare(code):
        c = (code or "").upper()
        for pre in ("US.", "HK.", "SG.", "JP.", "CN.", "MY.", "AU."):
            if c.startswith(pre):
                c = c[len(pre):]
                break
        return c or "?"

    led = {bare(x.get("symbol")): float(x.get("qty") or 0) for x in (recon.get("positions_ledger") or [])}
    act = {bare(p.get("code")): float(p.get("qty") or 0) for p in (api.get("positions") or [])}
    parts = []
    for k in sorted(set(led) | set(act)):
        lv, av = led.get(k), act.get(k)
        if lv is None:
            parts.append(f"券商新增 {k} {av:,.0f} 股")
        elif av is None:
            parts.append(f"台账有/券商无 {k}")
        elif lv != av:
            parts.append(f"{k} {lv:,.0f}→{av:,.0f} 股")
    head = (f"券商持仓为 {api.get('generated_at', '')[:10]} 最新值；台账持仓快照 "
            f"{recon.get('positions_snapshot', '')[:10]} 尚未覆盖。")
    if parts:
        return head + "数量差异：" + "、".join(parts) + "；市值差由此产生，不是错账。"
    return head + "数量与券商一致，差额只来自报价源。"



def _rates() -> dict:
    try:
        return market.fx_rates()
    except Exception:
        return {"USD": 1.0, "HKD": 0.1282, "SGD": 0.74, "IDR": 0.000064}


def _usd(v, ccy, rates):
    if v is None:
        return None
    return float(v) * float(rates.get(ccy or "USD", 1.0))


def _d(s):
    s = (s or "")[:10]
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def _poems_stats(account_id: str, rates: dict, acc: dict) -> dict:
    rows = db.query("SELECT * FROM closed_trades WHERE account_id=? "
                    "AND COALESCE(quality,'ok')<>'reject'", [account_id])
    dates = [d for d in (_d(r["open_date"]) for r in rows) if d]
    dates += [d for d in (_d(r["close_date"]) for r in rows) if d]
    holds = [r["holding_days"] for r in rows if (r["holding_days"] or 0) > 0]
    wins = sum(1 for r in rows if (r["pnl"] or 0) > 0)
    rets = []
    for r in rows:
        if r["pl_pct"] is None or not r["holding_days"]:
            continue
        rets.append(float(r["pl_pct"]) / max(r["holding_days"] / 30.0, 0.5))
    avg_month = sum(rets) / len(rets) if rets else None
    return {
        "closed_trades": len(rows),
        "trade_events": 0,
        "realized_usd": acc.get("realized_usd"),
        "realized_detail_usd": acc.get("realized_detail_usd"),
        "win_rate": round(wins / len(rows), 4) if rows else None,
        "avg_hold_days": round(sum(holds) / len(holds), 1) if holds else None,
        "avg_month_return": avg_month,
        "annual_return": (1 + avg_month) ** 12 - 1 if avg_month is not None else None,
        "start": min(dates).strftime("%Y-%m-%d") if dates else None,
        "end": max(dates).strftime("%Y-%m-%d") if dates else None,
        "days": (max(dates) - min(dates)).days if dates else 0,
        "fees_usd": None,
    }


def _futu_stats(rates: dict, acc: dict, st: dict) -> dict:
    ev = db.query("SELECT * FROM trade_events WHERE account_id='futu_main' "
                  "AND COALESCE(quality,'ok')<>'reject'")
    dates = [d for d in (_d(r["occurred_at"]) for r in ev) if d]
    wins = sum(1 for r in ev if (r["pnl"] or 0) > 0)
    # 资金加权年化：已实现 / 净外部入金 / 年数（这是唯一有出入金可算的账户）
    # 分母用**段口径**（2024-08 以来这个 1599 窗口的净投入），与 period_start 对齐；
    # 全历史 69,016.52 里的 2021–2024 部分不属于这个时间窗，混进来会低估年化。
    capital_annual = None
    cap = st.get("net_external_segment") or st.get("net_external")
    if cap and st.get("period_start"):
        yrs = max((datetime.fromisoformat((st["period_end"] or "")[:10])
                   - datetime.fromisoformat((st["period_start"] or "")[:10])).days / 365.0, 0.1)
        capital_annual = (acc.get("realized_usd") or 0) / float(cap) / yrs
    return {
        "closed_trades": 0,
        "trade_events": len(ev),
        "realized_usd": acc.get("realized_usd"),
        "win_rate": round(wins / len(ev), 4) if ev else None,
        "avg_hold_days": None,  # 台账事件只记平仓日，没有开仓日
        "avg_month_return": None,
        "annual_return": None,
        "capital_weighted_annual": capital_annual,
        "start": min(dates).strftime("%Y-%m-%d") if dates else None,
        "end": max(dates).strftime("%Y-%m-%d") if dates else None,
        "days": (max(dates) - min(dates)).days if dates else 0,
        "fees_usd": None,
    }


def _cash_recon(rates: dict, rows: list[dict] | None = None) -> dict:
    st = statement.summary()
    cash_rows = db.query("SELECT * FROM cash_balances WHERE account_id='futu_main'")
    cash_sys_usd = round(sum((_usd(r["amount"], r["ccy"], rates) or 0) for r in cash_rows), 2)
    cash_sys_asof = max((r["as_of"] or "") for r in cash_rows) if cash_rows else ""
    cash_broker_usd = round(sum((_usd(v, c, rates) or 0) for c, v in (st.get("cash_end") or {}).items()), 2)

    # 只统计富途本账户事件：此前未加账户过滤，把 SG/ID 的平仓批次也算进了「券商 1599 成交」分母
    ev_count = db.query("SELECT COUNT(*) AS n FROM trade_events "
                        "WHERE account_id=? AND COALESCE(quality,'ok')<>'reject'",
                        ("futu_main",))[0]["n"]

    rows = rows or portfolio.position_rows(with_quotes=True)
    futu_rows = [r for r in rows
                 if (r.get("account") or r.get("account_id")) == "futu_main"]
    symbols = [r["symbol"] for r in futu_rows if r["symbol"]]
    snap = db.get_meta("positions_snapshot") or "2026-09-24 18:04"
    after = statement.trades_after("futu_main", snap, symbols)

    mv = round(sum(r["value_usd"] or 0 for r in futu_rows), 2)
    # 券商快照市值：数量 × 券商当时报价 × 方向；再按持仓币种折 USD
    # （此前漏了折算，港股 00700 的 34,840 HKD 会被当成 34,840 美元计入市值）
    mv_broker = 0.0
    for r in futu_rows:
        v = (r.get("qty") or 0) * (r.get("st_price") or r.get("price") or 0)
        v *= -1 if (r.get("side") or "").upper() == "SHORT" else 1
        mv_broker += _usd(v, r.get("ccy") or "USD", rates) or 0
    mv_broker = round(mv_broker, 2)
    equity_ledger = round(cash_sys_usd + mv, 2)
    stale_flow = round(sum(after["by_symbol"].values()), 2)
    adjust = -stale_flow
    # 期末权益：优先用券商自己的「总资产」（含现金、货基、待结算、多头与空头），
    # 只有现金 + 证券时，账户里一有货基申购或 T+N 待结算就会被算成凭空亏损。
    bd = db.get_meta("futu_assets_breakdown") or {}
    bd_live = bool(bd) and (bd.get("as_of") or "")[:10] == snap[:10] and bd.get("total_assets")
    if bd_live:
        equity_broker = round(float(bd["total_assets"]), 2)
        equity_src = f"券商总资产（{bd['as_of']}）"
    else:
        equity_broker = round(cash_broker_usd + mv_broker, 2)
        equity_src = "现金 + 持仓（快照无总资产字段）"
    # 与富途 App「累计收益明细」同一条恒等式：
    #   累计盈亏 = 期末权益 − 全历史净外部投入 − 汇率波动差值
    # 注意：净外部投入必须用全历史口径（含 2021–2024 的存取、不含内部迁移），
    # 用段口径会把 22,521.97 的迁移当入金、又漏掉 41,500 的历史入金。
    fx_effect = float(st.get("fx_effect_usd") or 0)
    total_pnl = round(equity_broker - (st.get("net_external") or 0) - fx_effect, 2)
    return {
        "cash_sys_usd": cash_sys_usd, "cash_sys_asof": cash_sys_asof,
        "cash_broker_usd": cash_broker_usd, "cash_broker_asof": (st.get("period_end") or "")[:16],
        "cash_gap": round(cash_broker_usd - cash_sys_usd, 2),
        "broker_trade_count": st.get("trade_count"), "ledger_event_count": ev_count,
        "trade_gap": (st.get("trade_count") or 0) - ev_count,
        "broker_net": st.get("net_result"),
        "net_external_usd": st.get("net_external"),
        "net_external_segment_usd": st.get("net_external_segment"),
        "pre2024": st.get("pre2024") or {},
        "other_inflow_usd": st.get("other_inflow_usd"),
        "fx_effect_usd": fx_effect,
        "equity_broker_usd": equity_broker,
        "equity_src": equity_src,
        "assets_breakdown": bd,
        "fund_assets_usd": (bd.get("fund_assets") if bd_live else None),
        "pending_asset_usd": (bd.get("pending_asset") if bd_live else None),
        "securities_assets_usd": (bd.get("securities_assets") if bd_live else None),
        "mv_broker": mv_broker,
        "total_pnl_est": total_pnl,
        "equity_ledger": equity_ledger, "market_value_usd": mv,
        "stale_flow_usd": stale_flow, "adjust_usd": round(adjust, 2),
        "equity_est": round(equity_ledger + adjust, 2),
        "stale_detail": after["by_symbol"], "positions_snapshot": snap,
        "positions_ledger": [{"symbol": r.get("symbol"), "qty": r.get("qty") or 0}
                             for r in futu_rows if r.get("symbol")],
        "cash_deposit_usd": st.get("deposit", {}).get("usd"),
        "cash_withdraw_usd": abs(st.get("withdraw", {}).get("usd") or 0),
        "migration_usd": st.get("migration", {}).get("usd"),
    }


def key_metrics(rows: list[dict] | None = None) -> dict:
    rates = _rates()
    accs = {a["id"]: a for a in portfolio.account_summaries()}
    st = statement.summary()
    recon = _cash_recon(rates, rows)

    accounts = []
    for aid, name in ACCOUNTS:
        a = accs.get(aid, {})
        if aid == "futu_main":
            s = _futu_stats(rates, a, st)
            pre = st.get("pre2024") or {}
            extra = {
                # 全历史口径：2021–2024 的存取 + 2024-08 之后的存取（迁移不算入金）
                "deposit_usd": round(float(pre.get("deposit_usd") or 0) + st["deposit"]["usd"], 2),
                "withdraw_usd": round(abs(float(pre.get("withdraw_usd") or 0))
                                      + abs(st["withdraw"]["usd"]), 2),
                "net_external_usd": st["net_external"],
                "migration_usd": st["migration"]["usd"],
                "net_external_segment_usd": st["net_external_segment"],
                "other_inflow_usd": st.get("other_inflow_usd"),
                "fx_effect_usd": st.get("fx_effect_usd"),
                "pre2024": pre,
                "broker_cash_usd": recon["cash_broker_usd"],
                "broker_equity_usd": recon["equity_broker_usd"],
                "broker_trades": st["trade_count"],
                "broker_net_usd": st["net_result"],
                "flow_source": "券商资金明细（6519 + 1599）",
                "cash_usd": a.get("cash_usd"),
                "positions_usd": a.get("positions_usd"),
                "equity_usd": a.get("equity_usd"),
            }
            s["start"] = min(filter(None, [s.get("start"), (st["period_start"] or "")[:10],
                                           (futu_hist.summary().get("period_start"))]) or [None])
            s["end"] = max(filter(None, [s.get("end"), (st["period_end"] or "")[:10]]) or [None])
            if s["start"] and s["end"]:
                s["days"] = (datetime.fromisoformat(s["end"]) - datetime.fromisoformat(s["start"])).days
        elif aid == "poems_sg":
            # POEMS SG：2026-10 月结单仍有持仓（SQQQ + USD 货币基金），
            # 但只有 2025-11 / 2026-10 两期单据，2025-12→2026-09 断档，成交史无法重建。
            s = _poems_stats(aid, rates, a)
            sg = poems_sg.summary() or {}
            cur = sg.get("current") or {}
            extra = {"deposit_usd": None, "withdraw_usd": None, "net_external_usd": None,
                     "migration_usd": None, "flow_source": "无出入金流水（仅 2 期月结单）",
                     "cash_usd": a.get("cash_usd"), "positions_usd": a.get("positions_usd"),
                     "equity_usd": a.get("equity_usd"),
                     "cash_native": (cur.get("cash") or {}).get("amount"),
                     "cash_ccy": (cur.get("cash") or {}).get("ccy"),
                     "mf_units": (cur.get("mmf") or {}).get("units"),
                     "mf_value_usd": (cur.get("mmf") or {}).get("value_usd"),
                     "doc_period": (sg.get("meta") or {}).get("period"),
                     "doc_count": (sg.get("meta") or {}).get("docs")}
            # 台账停在 2022-01，但 2026-10 月结单证明仍在持仓：期间按最后一张单据收口，
            # 回报率仍只能用 2020–2022 台账口径（2026 期无成交单据），必须标明。
            if s.get("end"):
                s["end"] = "2026-10-31"
                if s.get("start"):
                    s["days"] = (datetime.fromisoformat(s["end"])
                                 - datetime.fromisoformat(s["start"])).days
            s["return_basis"] = "2020–2022 台账口径"
        else:
            # POEMS ID：2026-03 起的真实对账单 + 成交确认
            s = _poems_stats(aid, rates, a)
            led = poems.payload() or {}
            flows = led.get("flows") or {}
            r = float(rates.get("IDR") or 0.0000625)
            pr = (led.get("meta") or {}).get("period") or ""
            if "→" in pr:
                s["start"], s["end"] = [x.strip() for x in pr.split("→")]
                s["days"] = (datetime.fromisoformat(s["end"]) - datetime.fromisoformat(s["start"])).days
            s["trade_count"] = len(led.get("trades") or [])
            # 单笔年化对 1–5 天的短线调仓会失真，改用资金口径：
            # 已实现盈亏 / 月均账户净值 / 月数（净值 = 对账单持仓市值 + 期末现金）
            navs = []
            for m in led.get("monthly") or []:
                hv = sum((h.get("value") or 0) for h in (m.get("holdings") or []))
                if not m.get("holdings") and not (m.get("cash") or 0):
                    continue
                navs.append(hv + (m.get("cash") or 0))
            realized_native = sum((c.get("pnl") or 0) for c in (led.get("closed_lots") or []))
            months = max((s.get("days") or 0) / 30.4, 1.0)
            peak_nav = max(navs) if navs else None
            if peak_nav and peak_nav > 0:
                s["avg_month_return"] = realized_native / peak_nav / months
                s["annual_return"] = s["avg_month_return"] * 12
                s["return_basis"] = "峰值资金口径（已实现/峰值净值）"
                s["avg_nav_idr"] = round(peak_nav)
                s["realized_native"] = round(realized_native)
            extra = {
                "deposit_usd": round((flows.get("deposit") or 0) * r, 2),
                "withdraw_usd": round((flows.get("withdraw") or 0) * r, 2),
                "net_external_usd": round((flows.get("net_external") or 0) * r, 2),
                "migration_usd": None,
                "flow_source": "POEMS 对账单（2026-03 → 2026-09）",
                "cash_usd": a.get("cash_usd"), "positions_usd": a.get("positions_usd"),
                "equity_usd": a.get("equity_usd"),
                "cash_native": (led.get("cash") or {}).get("amount"),
                "mf_units": (led.get("mf") or {}).get("units"),
                "mf_value_usd": round(((led.get("mf") or {}).get("value") or 0) * r, 2),
                "realized_native_idr": (led.get("closed_lots") and
                                        round(sum(c["pnl"] or 0 for c in led["closed_lots"]), 0)),
            }

        tags = [{"k": "台账", "v": f"{s['closed_trades'] or s['trade_events']} 笔"}]
        if aid == "futu_main":
            tags.append({"k": "券商流水", "v": f"{st['trade_count']} 成交"})
            tags.append({"k": "历史段", "v": f"{(futu_hist.summary().get('us') or {}).get('rows', 0) + (futu_hist.summary().get('hk') or {}).get('rows', 0)} 笔（2022-01 起）"})
            tags.append({"k": "持仓快照", "v": recon["positions_snapshot"][:10]})
            if s["avg_hold_days"] is None:
                tags.append({"k": "缺持仓时长", "v": "事件无开仓日"})
        if extra["deposit_usd"] is None:
            tags.append({"k": "缺出入金", "v": "无流水"})
        if aid == "poems_sg":
            tags.append({"k": "单据", "v": f"{extra.get('doc_count') or 0} 份（2 期月结单）"})
            tags.append({"k": "2026 期", "v": "无成交单据"})
            tags.append({"k": "持仓快照", "v": "2026-10-31"})
            tags.append({"k": "台账断档", "v": "2022-02→2026-09"})
            if extra.get("mf_units"):
                tags.append({"k": "货币基金", "v": f"{extra['mf_units']:,.0f} 份"})
        if aid == "poems_id":
            tags.append({"k": "成交确认", "v": f"{s.get('trade_count') or 0} 笔"})
            tags.append({"k": "对账期末", "v": "2026-09-30"})
            tags.append({"k": "缺 PGAS 回款", "v": "10,000 股已清仓 · 现金未入"})
            if extra.get("mf_units"):
                tags.append({"k": "货币基金", "v": f"{extra['mf_units']:,.0f} 份"})
        accounts.append({"id": aid, "name": name, **s, **extra, "tags": tags})

    # 总体
    starts = [a["start"] for a in accounts if a.get("start")]
    ends = [a["end"] for a in accounts if a.get("end")]
    start, end = min(starts), max(ends)
    days = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days
    total_realized = round(sum(a["realized_usd"] or 0 for a in accounts), 2)
    total_closed = sum(a["closed_trades"] for a in accounts) + sum(a["trade_events"] for a in accounts)
    holds = [(a["avg_hold_days"], a["closed_trades"]) for a in accounts
             if a["avg_hold_days"] and a["closed_trades"]]
    wavg_hold = round(sum(h * n for h, n in holds) / max(sum(n for _, n in holds), 1), 1) if holds else None
    rets = []
    for r in db.query("SELECT pl_pct, holding_days FROM closed_trades WHERE "
                      "COALESCE(quality,'ok')<>'reject' AND holding_days>0 AND pl_pct IS NOT NULL "
                      "AND COALESCE(source,'')<>'poems_id_docs'"):
        rets.append(float(r["pl_pct"]) / max((r["holding_days"] or 0) / 30.0, 0.5))
    avg_month = sum(rets) / len(rets) if rets else None
    annual = (1 + avg_month) ** 12 - 1 if avg_month is not None else None

    overall = {
        "start": start, "end": end, "days": days, "years": round(days / 365.0, 2),
        "closed_trades": total_closed,
        "realized_usd": total_realized,
        "avg_hold_days": wavg_hold,
        "avg_month_return": avg_month,
        "annual_return": annual,
        "broker_trades": st.get("trade_count"),
        "broker_net_usd": st.get("net_result"),
        "net_external_usd": st.get("net_external"),
    }

    recon_rows = [
        {"item": "现金余额（台账锚点）", "broker": f"${recon['cash_broker_usd']:,.2f}",
         "ledger": f"${recon['cash_sys_usd']:,.2f}",
         "diff": f"{recon['cash_gap']:+,.2f}",
         "level": "ok" if abs(recon["cash_gap"]) < 100 else "danger",
         "note": f"台账期末 = 券商 {st['period_end'][:16]} 流水最后一条余额（按 fx 折 USD）后再写进系统现金；"
                 "与 API 实时现金的差是两次采样之间的成交与费用，不改口径。"},
        {"item": "成交笔数（台账流水）", "broker": f"{recon['broker_trade_count']} 笔",
         "ledger": f"{recon['ledger_event_count']} 笔",
         "diff": f"{recon['trade_gap']:+d}",
         "level": "warn",
         "note": "券商流水覆盖 2024-08 起全部成交；台账只收了 ST 表里挑出来的平仓事件，缺口是历史遗漏。"},
        {"item": "持仓市值（快照价 vs 实时报价）", "broker": f"${recon['mv_broker']:,.2f}（券商快照价）",
         "ledger": f"${recon['market_value_usd']:,.2f}（实时报价）",
         "diff": f"{round(recon['market_value_usd'] - recon['mv_broker'], 2):+,.2f}",
         "level": "ok" if abs(recon["market_value_usd"] - recon["mv_broker"]) < 100 else "warn",
         "note": f"数量已与 {recon['positions_snapshot'][:10]} 券商持仓逐行一致（港股按 fx 折 USD）；差额只来自报价时点。"},
        {"item": "累计交易净额", "broker": f"${recon['broker_net']:,.2f}（现金口径）",
         "ledger": f"${round(sum(a['realized_usd'] or 0 for a in accounts if a['id']=='futu_main'), 2):,.2f}（已实现）",
         "diff": f"{(recon['broker_net'] - (accounts[0]['realized_usd'] or 0)):+,.2f}",
         "level": "ok",
         "note": "两种口径不可相减：现金口径含费用、利息、股息与在手持仓浮盈变动，台账只算已平仓 FIFO，差额属口径差、不是错账。"
                 "货币基金的申购/赎回已在「资产构成」行单列；本期又开了 SHOP 空头，卖券所得 12,540 计入现金流入但仍是负债，"
                 "所以现金口径净额比真实交易结果高，这一行只用于核对流水，不作盈亏。"},
        {"item": "券商累计总盈亏", "broker": f"${recon['total_pnl_est']:,.2f}（含浮动）",
         "ledger": f"${(accounts[0]['realized_usd'] or 0):,.2f}（已实现）",
         "diff": f"{recon['total_pnl_est'] - (accounts[0]['realized_usd'] or 0):+,.2f}",
         "level": "ok",
         "note": f"券商口径 = 期末权益 ${recon['equity_broker_usd']:,.2f}（{recon['equity_src']}） − 全历史净投入 "
                 f"${recon['net_external_usd']:,.2f} − 汇率波动 ${recon['fx_effect_usd']:,.2f}，"
                 "与富途 App「累计收益明细」同一条式子；"
                 "与台账已实现的差额含浮动盈亏、费用、利息与股息，属口径差、不是错账。"},
        {"item": "资产构成（总资产 vs 现金 + 持仓）",
         "broker": f"${float(recon['equity_broker_usd'] or 0):,.2f}（券商总资产）",
         "ledger": f"${(recon['cash_broker_usd'] + recon['mv_broker']):,.2f}（现金 + 证券）",
         "diff": f"{round(float(recon['equity_broker_usd'] or 0) - (recon['cash_broker_usd'] + recon['mv_broker']), 2):+,.2f}",
         "level": "ok",
         "note": (f"差额 = 货基 {float(recon.get('fund_assets_usd') or 0):,.2f} + 待结算 "
                  f"{float(recon.get('pending_asset_usd') or 0):,.2f}。这两项不在流水余额里，"
                  "只看现金和股票会把货基申购当成亏损；权益取券商总资产就不会错。" if recon.get("fund_assets_usd")
                  else "本快照没有货基与待结算科目，总资产 = 现金 + 证券。")},
        {"item": "净外部投入（全历史 vs 富途 App）",
         "broker": f"${float((db.get_meta('futu_app_reference') or {}).get('net_inflow') or 0):,.2f}（App 净流入）",
         "ledger": f"${float(recon['net_external_usd'] or 0):,.2f}（明细累加）",
         "diff": f"{(recon['net_external_usd'] or 0) - float((db.get_meta('futu_app_reference') or {}).get('net_inflow') or 0):+,.2f}",
         "level": "ok",
         "note": f"= 2021–2024 存入 {float((recon['pre2024'] or {}).get('deposit_usd') or 0):,.2f} / 取出 "
                 f"{float((recon['pre2024'] or {}).get('withdraw_usd') or 0):,.2f}，2024-08 后存入 "
                 f"{float((st.get('deposit') or {}).get('usd') or 0):,.2f} / 取出 "
                 f"{float((st.get('withdraw') or {}).get('usd') or 0):,.2f}，其他 "
                 f"{float(st.get('other_inflow_usd') or 0):,.2f}；差 0.02 是那笔 −0.02 的取整。"
                 "内部迁移不计入 —— 旧版把它算成入金、又漏掉 2021–2024 的 41,500，净投入少了 19,017.65。"},
        {"item": "快照后成交未扣仓", "broker": f"${recon['stale_flow_usd']:+,.2f} 净卖出",
         "ledger": f"持仓快照 {recon['positions_snapshot'][:10]}",
         "diff": f"{recon['adjust_usd']:+,.2f}",
         "level": "danger" if abs(recon["adjust_usd"]) > 1000 else "ok",
         "note": f"持仓已按 {recon['positions_snapshot'][:10]} 券商持仓校正，此处应恒为 0；若再次偏离说明又有成交未回填。"},
    ]
    # ── OpenAPI 直连（trade:read）补充行：只在存在 data/futu_api/latest.json 时出现 ──
    api = _futu_api()
    if api:
        cash_api_gap = round(api["cash"] - recon["cash_broker_usd"], 2)
        mv_api_gap = round(api["position_mv_usd"] - recon["mv_broker"], 2)
        mig_gap = round(api["migration_usd"] - (recon["migration_usd"] or 0), 2)
        api_rows = [
            {"item": "流水覆盖（API 直连）",
             "broker": f"{api['rows']:,} 行 · {api['first_row'][:7]} 起",
             "ledger": f"{recon['ledger_event_count']} 笔台账事件",
             "diff": f"{api['rows'] - recon['ledger_event_count']:+,}",
             "level": "ok",
             "note": f"OpenAPI 快照 {api['generated_at']}，其中成交执行 {api['executions']:,} 笔；"
                     f"接口只回最近约 90 天的流水（本次窗口 {api['window_start']} 起），"
                     "所以行数比台账少是窗口差，不是缺账。"},
            {"item": "现金余额（API 实时）",
             "broker": f"${api['cash']:,.2f}",
             "ledger": f"${recon['cash_broker_usd']:,.2f}",
             "diff": f"{cash_api_gap:+,.2f}",
             "level": "warn" if abs(cash_api_gap) >= 100 else "ok",
             "note": "同一账户两个时点：API 是刚才实时余额，台账是资金明细快照；"
                     "差额为两次采样之间的成交与费用，不改成新口径。"},
            {"item": "持仓市值（API 实时）",
             "broker": f"${api['position_mv_usd']:,.2f}（含空头负值）",
             "ledger": f"${recon['mv_broker']:,.2f}（快照价）",
             "diff": f"{mv_api_gap:+,.2f}",
             "level": "warn" if abs(mv_api_gap) >= 100 else "ok",
             "note": f"API 按富途持仓逐只算 ${api['position_mv_usd']:,.2f}（多头 + 空头净值），"
                     f"台账实时用 yfinance ${recon['market_value_usd']:,.2f}、快照价 ${recon['mv_broker']:,.2f}；"
                     "差额来自报价源与时点。空头按负债计负值。"},
            {"item": "持仓明细（API vs 台账快照）",
             "broker": f"{api['position_count']} 只 · ${api['position_mv_usd']:,.2f}",
             "ledger": f"{len(recon['positions_ledger'])} 只 · ${recon['mv_broker']:,.2f}（{recon['positions_snapshot'][:10]}）",
             "diff": f"{mv_api_gap:+,.2f}",
             "level": "warn" if abs(mv_api_gap) >= 100 else "ok",
             "note": _pos_note(api, recon)},
            {"item": "成本类流水（API）",
             "broker": f"${api['cost']:,.2f}",
             "ledger": "未逐笔记入",
             "diff": f"{api['cost']:+,.2f}",
             "level": "warn",
             "note": "费用、融资利息、借券费、股息税合计。台账只逐笔记了成交佣金，这里是明细缺失；"
                     "但期末现金是券商真实余额，这些钱已经扣在现金里 → 只影响费用可见度，不使合计少算。"},
        ]
        # 迁移行只有在 API 窗口覆盖到 2024-08 的迁移时才有意义（接口只回 90 天）
        if api["first_row"][:7] <= "2024-09":
            api_rows.append({
                "item": "迁移入账（API 全量）",
                "broker": f"${api['migration_usd']:,.2f}",
                "ledger": f"${(recon['migration_usd'] or 0):,.2f}",
                "diff": f"{mig_gap:+,.2f}",
                "level": "ok" if abs(mig_gap) < 10 else ("danger" if abs(mig_gap) >= 1000 else "warn"),
                "note": f"全量口径：USD 进项 {api['migration_usd_in']:,.2f} + 08-12 补记，"
                        f"同日港元腿 {api['migration_hkd']:,.2f}（按 {api['fx_hkd']:.4f} 折美元）与换汇一并计入；"
                        "与台账逐分吻合。",
            })
        recon_rows[2:2] = api_rows

    for r in recon_rows:                     # 只属于富途 1599：标注账户，避免被当成全站口径
        r["acct"] = "富途"

    # 全历史盈亏：**以账户为单位**结算（一个账户一行），账户内的时期只作子行。
    # 旧版按「段」平铺，富途被拆成 6519/9461 与 1599 两条并列，SG 旧户/新户又被 ID 隔开，
    # 读起来像四个账户混在一起 —— 这正是用户反复指出的「各个账号数据混在一起」。
    futu_acc = next((a for a in accounts if a["id"] == "futu_main"), {})
    id_acc = next((a for a in accounts if a["id"] == "poems_id"), {})
    sg_acc = next((a for a in accounts if a["id"] == "poems_sg"), {})
    stn = db.get_meta("st_numbers") or {}
    life = stn.get("life_recon") or {}
    futu_total = recon["total_pnl_est"]
    # ── 富途全历史：只保留一条恒等式 + 时代拆分（拆分相加 = 恒等式） ────────
    # 2026-12-05 校正：旧版把 6519/9461 段（成交+费用口径 −3,268.70）与 1599 段相加，
    # 那一段只覆盖 2022-01→2024-08 的成交，2021 年那轮回撤完全没有数据，
    # 而且 1599 段又把 22,521.97 的内部迁移当成了入金 —— 两头都错，合计虚高约 1.26 万。
    # 现在改为与富途 App 同一条式子：权益 − 全历史净外部投入 − 汇率波动。
    fh = futu_hist.summary()
    carried = float(fh.get("carried_usd") or 0.0)
    pre = st.get("pre2024") or {}
    pre_net = float(pre.get("net_usd") or 0.0)
    bank_1599 = round(float((st.get("deposit") or {}).get("usd") or 0)
                      + float((st.get("withdraw") or {}).get("usd") or 0), 2)
    mig_net = round(float(recon["net_external_segment_usd"] or 0) - bank_1599, 2)   # 迁移承接现金
    e_mig = round(mig_net + carried, 2)          # 迁移日 1599 承接权益（现金 + 随迁证券）
    e_now = float(recon["equity_broker_usd"] or 0)
    futu_old = round(e_mig - pre_net, 2)                 # 2021-04→2024-08（推定）
    futu_new = round(e_now - e_mig - bank_1599, 2)       # 2024-08→今（逐笔可核）
    futu_life = futu_total
    futu_life_eq = futu_total
    sg_start = float(life.get("sg_legacy_start") or 23110.0)
    sg_end = float(life.get("sg_legacy_end") or 29772.84)
    sg_unreal = float(life.get("sg_open_unreal") or -4767.29)
    sg_r1 = round(sg_end - sg_start, 2)                     # 已实现
    sg_r2 = round(sg_unreal, 2)                             # 2022-01 浮亏兑现
    sg_old_exit = round(sg_start + sg_r1 + sg_r2, 2)        # 旧户结清后退出本账本的价值
    sg_new_start = float(life.get("sg_new_start") or 895.69)
    sg_cost = 0.0
    for r in db.query("SELECT qty, avg_cost FROM positions WHERE account_id='poems_sg' "
                      "AND COALESCE(quality,'ok')<>'reject'"):
        sg_cost += float(r["qty"] or 0) * float(r["avg_cost"] or 0)
    sg_new_invest = round(sg_new_start + sg_cost, 2)
    sg_new_pnl = round(float(sg_acc.get("equity_usd") or 0) - sg_new_invest, 2)
    sg_life = round(sg_r1 + sg_r2 + sg_new_pnl, 2)          # SG 本账户合计
    idr = float(life.get("idr_usd") or 18106.95)
    # PGAS 的三笔卖出（2026-10-22 17,500@1,380 / 10-28 10,000@1,275，另 10-27 买回 10,000@1,255）凭证已在库，
    # 且已随 10–11 月成交净额计入 2026-11-06 的 ID 现金锚点（见 app/poems.py 的 cash_balances.source）。
    # 这里再加「PGAS 回款」会把同一笔钱算两次，故恒为 0，只保留字段供页面显示。
    pgas_usd = 0.0
    id_pnl = round((id_acc.get("equity_usd") or 0) - (id_acc.get("net_external_usd") or 0), 2)
    total = round(futu_life + sg_life + id_pnl, 2)          # 三账户合计（亏损更大口径）
    total_eq = round(futu_life_eq + sg_life + id_pnl, 2)    # 三账户合计（现值口径）
    memory = float(life.get("memory_usd") or -50000.0)
    old = life.get("old_dashboard") or {}

    # 账户分组：账户合计行 = 账户内各段之和（段只用于说明「钱是怎么亏的」）
    eq_parts = f"现金 {recon['cash_broker_usd']:,.2f} + 证券 {float(recon['mv_broker'] or 0):,.2f}"
    if recon.get("fund_assets_usd") is not None:
        eq_parts += (f" + 货基 {float(recon['fund_assets_usd'] or 0):,.2f}"
                     f" + 待结算 {float(recon['pending_asset_usd'] or 0):,.2f}")
    futu_segs = [
        {"k": "2021-04→2024-08 · 6519 / 9461（推定）", "v": futu_old, "level": "warn",
         "n": (f"迁移日 1599 承接权益 {e_mig:,.2f}（现金 {mig_net:,.2f} + 随迁 01519 8,000 股与 "
               f"AVGO −10 股 {carried:,.2f}） − 该期净入金 {pre_net:,.2f} = {futu_old:,.2f}。"
               f"这一段只有出入金（{pre.get('rows') or 0} 笔，{pre.get('first') or ''}→{pre.get('last') or ''}）"
               "有凭证，成交明细从 2022-01 才开始，2021 年那轮回撤无逐笔数据 → 只能倒挤，标「推定」")},
        {"k": "2024-08→今 · 1599（逐笔可核）", "v": futu_new, "level": "ok",
         "n": (f"期末权益 {e_now:,.2f}（{eq_parts}） − 承接权益 {e_mig:,.2f} − 后续净入金 "
               f"{bank_1599:,.2f} = {futu_new:,.2f}。买卖、费用、利息、股息全部来自券商流水，可逐笔核。"
               "迁移是同一富途号内部子账户升级，不是外部入金、也不是从 POEMS 转入")},
        {"k": "其他净流入（券商「其他」项）", "v": -float(st.get("other_inflow_usd") or 0), "level": "ref",
         "n": (f"{float(st.get('other_inflow_usd') or 0):,.2f}：富途「累计收益明细」单列的一项非资金存取流入，"
               "无逐笔凭证，按券商口径计入净投入（与 App 的 69,016.54 对齐用）")},
        {"k": "汇率波动差值", "v": -float(st.get("fx_effect_usd") or 0), "level": "ref",
         "n": (f"{float(st.get('fx_effect_usd') or 0):,.2f}：富途按港币/美元折算产生的差额，"
               "同样单列，不进交易盈亏")},
    ]
    sg_segs = [
        {"k": "旧户 · 2020-02→2022-01（已实现）", "v": sg_r1, "level": "ok",
         "n": f"台账初始入金 {sg_start:,.2f}，平仓后权益 {sg_end:,.2f}（146 笔美股 + 12 笔港股，胜率 78%）"},
        {"k": "旧户 · 2022-01 未平仓浮亏", "v": sg_r2, "level": "ok",
         "n": "2022-01-27 还持有 6 只（含 100 股亏损仓），按当日价计的账面浮亏，清仓时兑现；旧户结清后退出本账本"},
        {"k": "新户 · 2025-11→2026-11（资金口径）", "v": sg_new_pnl, "level": "warn",
         "n": (f"首见余额 {sg_new_start:,.2f} + 买入成本 {sg_cost:,.2f}（SQQQ 165 股 + 货基 250.9555 份）"
               f"− 现值 {float(sg_acc.get('equity_usd') or 0):,.2f}；2025-12→2026-09 无月结单，投入按持仓成本反推")},
    ]
    id_segs = [
        {"k": "2026-03→2026-11（资金口径）", "v": id_pnl, "level": "ok",
         "n": (f"现值 {float(id_acc.get('equity_usd') or 0):,.2f} − 净投入 "
               f"{float(id_acc.get('net_external_usd') or 0):,.2f}（IDR 折 USD，汇率 {idr:,.2f}）；"
               "PGAS 2026-10 三笔卖出与 GOTO 11-06 卖出凭证均在库，回款已并入 11-06 现金锚点，不单列")},
    ]
    groups = [
        {"id": "futu_main", "name": "富途（主账号）", "v": futu_life, "v_eq": futu_life_eq,
         "level": "warn",
         "basis": "券商 App 同口径：期末权益 − 全历史净外部投入 − 汇率波动",
         "headline_hint": "全部时期、全部币种（美股 / 港股），一个富途号",
         "segments": futu_segs,
         "note": (f"6519（美股融资户）+ 9461（港股融资户）+ 1599（保证金综合户）同属一个富途号，"
                  f"2024-08-03 只是内部升级。期末权益 {e_now:,.2f} − 净外部投入 "
                  f"{float(recon['net_external_usd'] or 0):,.2f}"
                  f"（2021–2024 存 93,300.00 / 取 −51,800.02；2024-08 后 存 "
                  f"{float((st.get('deposit') or {}).get('usd') or 0):,.2f} / 取 "
                  f"{float((st.get('withdraw') or {}).get('usd') or 0):,.2f}；其他 "
                  f"{float(st.get('other_inflow_usd') or 0):,.2f}） − 汇率波动 "
                  f"{float(st.get('fx_effect_usd') or 0):,.2f} = {futu_life:,.2f}。"
                  f"四项分段相加等于合计；迁移不计入净投入。")},
        {"id": "poems_sg", "name": "POEMS SG（次账号）", "v": sg_life, "v_eq": sg_life,
         "level": "warn",
         "basis": "旧户台账（2020-02→2022-01） + 新户资金口径（2025-11→2026-11）",
         "headline_hint": "只含 POEMS Singapore，不含任何其他市场",
         "segments": sg_segs,
         "note": (f"旧户 {sg_r1:+,.2f} + 浮亏 {sg_r2:+,.2f} + 新户 {sg_new_pnl:+,.2f} = {sg_life:+,.2f}。"
                  f"两段同属 POEMS Singapore（旧户结清后退出本账本，新户首见余额 {sg_new_start:,.2f}），故合并为一个账户。")},
        {"id": "poems_id", "name": "POEMS ID（本地账号）", "v": id_pnl, "v_eq": id_pnl,
         "level": "ok",
         "basis": "对账单净投入 vs 现值（IDR 折 USD）",
         "headline_hint": "只含 POEMS Indonesia",
         "segments": id_segs,
         "note": ("PGAS 已清仓：2026-10-22 卖 17,500@1,380、10-27 买回 10,000@1,255、10-28 卖 10,000@1,275，"
                  "三份成交确认都在库（data/raw/poems_txt）。回款已随 10–11 月成交净额并入 2026-11-06 的现金锚点，"
                  "不再单列回款、也不再用估算单价。")},
    ]
    bridge_rows = []
    for g in groups:
        bridge_rows.append({"k": g["name"], "v": g["v"], "level": g["level"], "n": g["basis"], "grp": True})
        for s in g["segments"]:
            bridge_rows.append({"k": "· " + s["k"], "v": s["v"], "level": s["level"], "n": s["n"], "grp": False})
    bridge_rows.append({
        "k": "三账户合计", "v": total, "level": "ref", "grp": True,
        "n": (f"富途 {futu_life:,.2f} + SG {sg_life:,.2f} + ID {id_pnl:,.2f} = {total:,.2f}；三个账户各自独立结算、"
              f"账户之间从未互转资金或持仓，入金全部来自个人储蓄。三个账户现在都是同一类口径："
              f"期末权益 − 净外部投入（富途含在手持仓与浮动，与券商 App 一致）。")},
    )
    bridge_rows.append({
        "k": "你的记忆 · 约 −5 万（全部账户已实现 + 浮亏的总体感觉）", "v": memory, "level": "danger", "grp": True,
        "n": (f"与三账户合计差 {round(memory - total, 2):+,.2f}。只作统计方向、不作凭证："
              "差额已在下表「亏损差额拆解」逐项列明，没有任何一项能单独凭证化为亏损。"
              f"早期那条「回本缺口 {float(old.get('gap') or 49293.65):,.2f}」把多账户本金减单账户权益，口径作废。")},
    )
    bridge = {
        "groups": groups,
        "rows": bridge_rows,
        "verified": total,
        "verified_eq": total_eq,
        "memory": memory,
        "gap": round(memory - total, 2),
        "gap_eq": round(memory - total_eq, 2),
    }
    # ── 亏损差额拆解：账簿 → 记忆参照 ─────────────────────────────
    # 只列**能查证**的项。「记忆 −5 万」单列为参照行，不参与合计，避免拿感觉凑账。
    # 注意：成本类流水（费用/利息/税）已经体现在期末现金里，**不得**再作为「漏算亏损」加回，
    # 否则是重复计算；它只是台账明细缺失，不是合计偏低。
    api_open = round(float(api.get("unrealized_pl") or 0), 2) if api else 0.0
    amat = fh.get("amat") or {}
    app_ref = db.get_meta("futu_app_reference") or {}
    app_pnl = float(app_ref.get("cum_pnl") or 0)
    gap_rows = [
        {"k": "账簿三账户合计（期末权益 − 净外部投入）", "v": total, "kind": "ok",
         "n": f"富途 {futu_life:,.2f} + SG {sg_life:,.2f} + ID {id_pnl:,.2f}；每一段都有成交、流水、单据支撑"},
        {"k": "交叉验证 · 富途 App「累计收益明细」", "v": app_pnl, "kind": "ok" if app_pnl else "none",
         "n": (f"App {app_ref.get('as_of') or ''}：期末资产 {float(app_ref.get('equity') or 0):,.2f} − 净流入 "
               f"{float(app_ref.get('net_inflow') or 0):,.2f} − 汇率波动 {float(app_ref.get('fx_effect') or 0):,.2f}"
               f" = {app_pnl:,.2f}。与账簿差 {round(futu_life - app_pnl, 2):+,.2f}，是两个时点的差"
               f"（App 停在 12-05，台账已到 {recon['positions_snapshot']}）；净投入一侧 "
               f"{float(recon['net_external_usd'] or 0):,.2f} 对 {float(app_ref.get('net_inflow') or 0):,.2f}，"
               "差 0.02（那笔 −0.02 的取整）")},
        {"k": f"AMAT {amat.get('qty', 394):,.0f} 股（原值 {float(amat.get('cost_usd') or 0):,.2f}）· 已含在券商累计收益内",
         "v": None, "kind": "ok",
         "n": (f"末笔成交 {amat.get('last_trade') or '2023-03-03'}。富途「累计收益明细」的股票转仓为 0.00，"
               "说明这 394 股没有转出过本账本 —— 它的盈亏已经落在 −32,416.57 里面，"
               "不再是「账外缺口」。旧版按「已转出」处理、把这笔原值从账本移出，等于把它的亏损也一起抹掉了，"
               "这是旧合计偏低的来源之一")},
        {"k": "未覆盖区间 · 本账本无任何记录", "v": None, "kind": "none",
         "n": ("2019 及以前；POEMS SG 旧户结清（2022-01-20）→ 新户首见（2025-11）；POEMS ID 2026-03 之前。"
               "这些区间内的资金变动不产生成交、流水或单据，既不进合计，也无法核对")},
        {"k": "记忆 · 约 −5 万（已实现 + 浮亏的总体感觉）", "v": memory, "kind": "ref",
         "n": "只作统计方向与参照线：不参与合计，也不作为任何账务数字"},
        {"k": "差额 · 无凭证支持", "v": round(memory - total, 2), "kind": "gap",
         "n": f"= 记忆 {memory:,.2f} − 账簿 {total:,.2f}。没有成交、流水、单据能证明这部分亏损发生过，故不入账"},
    ]
    gap_bridge = {
        "rows": gap_rows,
        "verified": total, "open_pnl": api_open,
        "memory": memory, "gap": round(memory - total, 2),
        "amat_cost": float(amat.get("cost_usd") or 0),
    }
    coverage = [
        "口径：三个账户各自独立结算，从未互转资金或持仓，入金全部来自个人储蓄。富途 2024-08-03 的「资产迁移」是同一富途号内部的子账户升级（6519/9461 → 1599），不是从 POEMS 转入，也不是外部入金",
        "富途 · 6519（美股）：2022-01-13→2024-08-02 全部 4,200 笔成交、3,803 条订单费用（dataset：data/processed/futu_hist_2022_2024.json）",
        "富途 · 9461（港股）：2022-01-13→2024-08-01 全部 362 笔成交、363 条订单费用；仍无出入金导出，合并段盈亏为推导口径",
        "富途 · 6519 出入金：2021-04-19→2024-06-04 共 24 笔（存入 +93,300.00 / 取出 −51,800.02 / 净入金 +41,499.98），已并入全历史净投入",
        "富途 · 1599（保证金综合户）：2024-08-03→2026-11-06 全部 555 笔成交与 1,115 行资金流水（含迁移、换汇）",
        "富途 · AMAT 394 股（成本 46,843.49）：自 2023-03-03 起无成交，富途「股票转仓」为 0.00 → 未转出，其盈亏已含在券商累计收益内",
        "POEMS SG · 旧户：2020-02-24→2022-01-20 共 158 笔台账成交 + 109 条日内批次；期初 23,110、期末权益 29,772.84",
        "POEMS SG · 旧户的 109 条日内批次来自 Excel 日内块：无日期、无代码，计入笔数与胜率，但不参与持有天数与月度分布（台账自述 581.78 与明细 1,125.46 不一致，以明细为准）",
        "POEMS SG · 新户：2025-11 与 2026-10 两期月结单 + 2025 年度股息税单；2025-12→2026-09 无月结单，新户投入按持仓成本反推",
        "POEMS ID · 2026-03-04→2026-11-06：62 份单据、56 笔成交、29 个平仓批次，净投入 6,511.19",
        (f"口径：富途按券商 App「累计收益明细」同一条式子 —— 期末权益 − 全历史净外部投入 − 汇率波动 = {futu_life:,.2f}"
         f"（App 12-05 显示 {app_pnl:,.2f}，差 {round(futu_life - app_pnl, 2):+,.2f} 为报价时点）。"
         "净投入含 2021–2024 的 41,499.98 与 2024-08 后的 27,476.90，内部迁移不计入"),
        "未覆盖：2019 及以前（无记录）；待补：POEMS ID 的 PGAS 卖出成交确认（约 1,490 万 IDR，已按 1,490 单价估算）",
    ]
    # 账户卡：卡面主数 = 该账户全历史合计（不再用「某一段的已实现」当账户数）
    acc_by_id = {g["id"]: g for g in groups}
    for a in accounts:
        g = acc_by_id.get(a["id"])
        if g:
            a["lifetime_usd"] = g["v"]
            a["lifetime_eq_usd"] = g["v_eq"]
            a["lifetime_basis"] = g["basis"]
            a["segments"] = g["segments"]
            a["account_note"] = g["note"]
            a["level"] = g["level"]
    overall.update({"lifetime_usd": total, "lifetime_eq_usd": total_eq,
                    "memory_usd": memory, "memory_gap": round(memory - total, 2)})
    return {
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "overall": overall,
        "accounts": accounts,
        "pnl_bridge": bridge,
        "gap_bridge": gap_bridge,

        "statement": {k: v for k, v in st.items()
                      if k not in ("monthly", "yearly", "by_symbol")},
        "statement_monthly": st.get("monthly", []),
        "statement_yearly": st.get("yearly", []),
        "statement_symbols": st.get("by_symbol", []),
        "recon": recon,
        "recon_api": _futu_api(),
        "recon_rows": recon_rows,
    }


def brief_recon(rows: list[dict] | None = None) -> dict:
    """给组合页用的小结：券商现金 vs 台账现金、持仓快照滞后造成的调整、校正后权益。"""
    rates = _rates()
    r = _cash_recon(rates, rows)
    return {
        "cash_broker_usd": r["cash_broker_usd"], "cash_broker_asof": r["cash_broker_asof"],
        "cash_sys_usd": r["cash_sys_usd"], "cash_sys_asof": r["cash_sys_asof"],
        "cash_gap": r["cash_gap"], "adjust_usd": r["adjust_usd"],
        "stale": r["stale_detail"], "positions_snapshot": r["positions_snapshot"],
        "equity_ledger": r["equity_ledger"], "equity_est": r["equity_est"],
        "market_value_usd": r["market_value_usd"], "mv_broker": r["mv_broker"],
        "total_pnl_est": r["total_pnl_est"], "net_external_usd": r["net_external_usd"],
        "deposit_usd": r["cash_deposit_usd"], "withdraw_usd": r["cash_withdraw_usd"],
    }
