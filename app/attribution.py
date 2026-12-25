# -*- coding: utf-8 -*-
"""交易归因：钱到底亏在哪一类交易上、成本吃掉多少、和「什么都不做买指数」比怎样、印尼仓位的风险结构。

四块，彼此独立（一块取数失败不影响其他块）：
  by_type    按方向 / 品种 / 持有期 / 市场 / 账户 拆胜率、赔率、期望值、合计盈亏
  costs      逐年成本：交易费用、融资利息、融券费、卖空股息、税；与同年可归因盈亏对照
  benchmark  富途号的每一笔外部存取，假设同日改买 SPY / QQQ，到今天值多少
  indonesia  POEMS ID 持仓权重、IDR 汇率敞口、与 IHSG 的相关性 / beta / 年化波动

口径提醒：by_type 只覆盖能逐笔归因的平仓（POEMS SG 旧户、富途 1599 平仓事件、POEMS ID 平仓批次）；
2022-01→2024-08 富途 6519/9461 段只有整段净额，没有逐笔盈亏，不在 by_type 里。
"""
from __future__ import annotations

import csv
import glob
import math
import os
from collections import defaultdict
from datetime import date, datetime

from . import config, db, discipline, insights, market

ROOT = str(config.ROOT)
SRC_FUTU = os.path.join(ROOT, "data", "source", "futu")

COST_CATS = {
    "交易费用": {"股票买入费用", "股票卖出费用", "ETFs买入费用", "ETFs卖出费用"},
    "融资利息": {"融资/欠款利息"},
    "融券费用": {"融券费用"},
    "卖空股息": {"卖空股息"},
    "税": {"股息税", "非美国居民预扣税"},
}


# ───────────────────────────── 工具
def _stats(items: list[dict]) -> dict:
    pnl = [i["pnl_usd"] for i in items]
    wins = [p for p in pnl if p > 0]
    losses = [p for p in pnl if p < 0]
    n = len(pnl)
    wr = len(wins) / n if n else 0.0
    aw = sum(wins) / len(wins) if wins else 0.0
    al = -sum(losses) / len(losses) if losses else 0.0
    return {"n": n, "pnl_usd": round(sum(pnl), 2), "win_rate": round(wr, 4),
            "avg_win": round(aw, 2), "avg_loss": round(al, 2),
            "payoff": round(aw / al, 3) if al else None,
            "expectancy": round(wr * aw - (1 - wr) * al, 2) if n else None}


def _group(items, keyfn, order=None) -> list[dict]:
    g = defaultdict(list)
    for i in items:
        g[keyfn(i)].append(i)
    rows = [{"key": k, **_stats(v)} for k, v in g.items()]
    if order:
        rows.sort(key=lambda r: order.index(r["key"]) if r["key"] in order else 99)
    else:
        rows.sort(key=lambda r: r["pnl_usd"])
    return rows


def _num(s) -> float:
    try:
        return float(str(s or "0").replace(",", "").replace("+", "").strip() or 0)
    except ValueError:
        return 0.0


def _iso(s: str) -> str:
    s = (s or "").strip().replace("/", "-")
    return s[:19]


# ───────────────────────────── 1. 按交易类型
HOLD_ORDER = ["≤1 天", "2–7 天", "8–30 天", ">30 天", "未知"]


def _hold_bucket(h) -> str:
    if h is None:
        return "未知"
    h = float(h)
    return "≤1 天" if h <= 1 else "2–7 天" if h <= 7 else "8–30 天" if h <= 30 else ">30 天"


def _etf_symbols() -> set:
    rows = db.query("SELECT DISTINCT symbol FROM cash_flows WHERE trade_type LIKE 'ETFs%'")
    return {insights._symbol_key(r["symbol"]) for r in rows if r["symbol"]} | set(discipline.LEVERED)


def by_type() -> dict:
    items = insights._dated_items()
    etfs = _etf_symbols()
    acct = {"futu_main": "富途", "poems_sg": "POEMS SG", "poems_id": "POEMS ID"}

    def direction(i):
        return "空头" if i.get("side") == "BUY" or i.get("event_type") == "close_short" else "多头"

    def kind(i):
        s = i["symbol"]
        if s in discipline.LEVERED:
            return "杠杆/反向 ETF"
        if s in etfs:
            return "普通 ETF"
        return "正股" if s else "无代码（旧台账）"

    out = {
        "direction": _group(items, direction, ["多头", "空头"]),
        "instrument": _group(items, kind, ["正股", "普通 ETF", "杠杆/反向 ETF", "无代码（旧台账）"]),
        "holding": _group(items, lambda i: _hold_bucket(i.get("hold")), HOLD_ORDER),
        "market": _group(items, lambda i: {"US": "美股", "HK": "港股", "ID": "印尼股"}.get(i["market"], i["market"])),
        "account": _group(items, lambda i: acct.get(i["account"], i["account"])),
        "total": _stats(items),
    }
    # 最伤的 & 最赚的标的
    sym = _group([i for i in items if i["symbol"]], lambda i: i["symbol"])
    out["worst_symbols"] = sym[:8]
    out["best_symbols"] = sorted(sym, key=lambda r: -r["pnl_usd"])[:5]
    # 结论：期望值为负且样本 ≥10 的类型，就是「一直在亏钱的交易」
    lines = []
    for dim, label in (("direction", "方向"), ("instrument", "品种"), ("holding", "持有期"), ("market", "市场")):
        for r in out[dim]:
            if r["n"] >= 10 and (r["expectancy"] or 0) < 0:
                lines.append(f"{label}「{r['key']}」{r['n']} 笔，期望值 {r['expectancy']:,.2f} USD/笔，"
                             f"合计 {r['pnl_usd']:,.2f}")
    out["findings"] = lines
    out["coverage"] = ("只含能逐笔归因的平仓：POEMS SG 旧户、富途 1599 平仓事件、POEMS ID 平仓批次；"
                       "富途 6519/9461（2022-01→2024-08）只有整段净额，不在此表。"
                       "2026-09-17 及以前的富途平仓事件（ST 台账导出）没有开仓日，持有期记为「未知」；"
                       "之后由富途逐笔成交 FIFO 重建，带真实持有天数。")
    return out


# ───────────────────────────── 2. 成本侵蚀
def _hist_fees_by_year(rates) -> dict:
    """6519/9461 订单费用 CSV：只算有成交的订单（全部成交 / 部成已撤）。"""
    out = defaultdict(float)
    for path in sorted(glob.glob(os.path.join(SRC_FUTU, "历史订单费用-*.csv"))):
        ccy = "HKD" if "港股" in os.path.basename(path) else "USD"
        with open(path, encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                if (r.get("交易状态") or "") not in ("全部成交", "部成已撤"):
                    continue
                y = _iso(r.get("下单时间"))[:4]
                if y:
                    out[y] += _num(r.get("合计费用")) * rates.get(ccy, 1.0)
    return out


def costs() -> dict:
    rates = insights._fx()
    years = defaultdict(lambda: defaultdict(float))
    for r in db.query("SELECT trade_type, ccy, amount, occurred_at FROM cash_flows WHERE account_id='futu_main'"):
        for cat, types in COST_CATS.items():
            if r["trade_type"] in types:
                years[r["occurred_at"][:4]][cat] += -float(r["amount"] or 0) * rates.get(r["ccy"], 1.0)
    for y, v in _hist_fees_by_year(rates).items():
        years[y]["交易费用"] += v
    # POEMS 平仓批次自带费用
    for r in db.query("SELECT close_date, fee, ccy FROM closed_trades WHERE COALESCE(quality,'ok')<>'reject'"):
        if r["close_date"]:
            years[r["close_date"][:4]]["交易费用"] += float(r["fee"] or 0) * rates.get(r["ccy"], 1.0)
    pnl_y = defaultdict(float)
    for i in insights._dated_items():
        pnl_y[i["date"][:4]] += i["pnl_usd"]
    rows = []
    for y in sorted(set(years) | set(pnl_y)):
        c = {k: round(v, 2) for k, v in years[y].items()}
        total = round(sum(c.values()), 2)
        p = round(pnl_y.get(y, 0.0), 2)
        rows.append({"year": y, "costs": c, "total": total, "pnl_attributable": p,
                     "cost_vs_pnl": round(total / abs(p), 3) if p else None})
    by_cat = defaultdict(float)
    for r in rows:
        for k, v in r["costs"].items():
            by_cat[k] += v
    return {"years": rows, "by_category": {k: round(v, 2) for k, v in by_cat.items()},
            "total": round(sum(by_cat.values()), 2),
            "note": ("交易费用 = 富途 6519/9461 订单费用 CSV（已成交订单）+ 1599 流水费用行 + POEMS 平仓批次费用；"
                     "融资利息/融券费/卖空股息/税只有 1599 段（2024-08 起）有逐笔流水，"
                     "6519/9461 段的利息没有导出，实际成本比这里更高。")}


# ───────────────────────────── 3. 基准对比
def _external_flows() -> list[dict]:
    flows = []
    for path in sorted(glob.glob(os.path.join(SRC_FUTU, "资金明细-美股融资融券账户(6519)-*.csv")))[-1:]:
        with open(path, encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                t = (r.get("交易类型") or "").strip()
                if not ("转存" in t or "转取" in t or "退款" in t):
                    continue
                flows.append({"date": _iso(r.get("创建时间"))[:10], "amount": _num(r.get("金额")),
                              "ccy": (r.get("币种") or "USD").strip() or "USD", "src": "6519"})
    for r in db.query("SELECT occurred_at, amount, ccy FROM cash_flows WHERE account_id='futu_main' "
                      "AND trade_type IN ('银行转存','银行转取')"):
        flows.append({"date": r["occurred_at"][:10], "amount": float(r["amount"]), "ccy": r["ccy"], "src": "1599"})
    return sorted([f for f in flows if f["date"] and f["amount"]], key=lambda f: f["date"])


def _replay(flows, bars) -> dict:
    """每笔存入同日收盘买入、取出同日收盘卖出（允许份额为负 = 取出超过已投入）。"""
    closes = [(b["t"], b["c"]) for b in bars if b.get("c")]
    if not closes:
        return {"error": "no_data"}
    units = 0.0
    used = []
    for f in flows:
        px = next((c for t, c in closes if t >= f["date"]), None)
        if px is None:
            continue
        units += f["usd"] / px
        used.append(f["date"])
    last_t, last_c = closes[-1]
    return {"value_usd": round(units * last_c, 2), "as_of": last_t, "flows_used": len(used)}


def benchmark() -> dict:
    rates = insights._fx()
    flows = _external_flows()
    for f in flows:
        f["usd"] = f["amount"] * rates.get(f["ccy"], 1.0)
    net_in = round(sum(f["usd"] for f in flows), 2)
    bd = db.get_meta("futu_assets_breakdown") or {}
    equity = bd.get("total_assets")
    out = {"flows": len(flows), "first": flows[0]["date"] if flows else None, "net_in_usd": net_in,
           "futu_equity_usd": equity, "futu_equity_as_of": bd.get("as_of"), "benchmarks": []}
    for sym in ("SPY", "QQQ"):
        h = market.history(sym, "US", period="10y", interval="1d")
        r = _replay(flows, h.get("bars") or [])
        if "value_usd" in r:
            r["vs_actual_usd"] = round((equity or 0) - r["value_usd"], 2) if equity is not None else None
            r["pnl_usd"] = round(r["value_usd"] - net_in, 2)
        out["benchmarks"].append({"symbol": sym, **r})
    out["actual_pnl_usd"] = round((equity or 0) - net_in, 2) if equity is not None else None
    out["note"] = ("外部资金 = 6519 美股户银行存取 + 1599 银行存取（同一富途号的全部外部入金/出金）；"
                   "2024-08 子账户迁移是内部转移，不算投入。9461 港股户没有出入金导出、"
                   "券商「其他入金」无日期，二者不在回放里；实际富途权益取 API 最新 total_assets。")
    return out


# ───────────────────────────── 4. 印尼仓位风险
def _returns(bars) -> dict:
    out, prev = {}, None
    for b in bars:
        c = b.get("c")
        if c and prev:
            out[b["t"]] = c / prev - 1
        prev = c or prev
    return out


def _corr(a: dict, b: dict):
    ks = sorted(set(a) & set(b))
    if len(ks) < 30:
        return None
    xa, xb = [a[k] for k in ks], [b[k] for k in ks]
    ma, mb = sum(xa) / len(xa), sum(xb) / len(xb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(xa, xb))
    va = math.sqrt(sum((x - ma) ** 2 for x in xa))
    vb = math.sqrt(sum((y - mb) ** 2 for y in xb))
    return round(cov / (va * vb), 3) if va and vb else None


def indonesia() -> dict:
    rates = insights._fx()
    idr = rates.get("IDR", config.FX_FALLBACK["IDR"])
    pos = db.query("SELECT symbol, qty, avg_cost, st_price FROM positions WHERE account_id='poems_id' "
                   "AND status='open' AND COALESCE(quality,'ok')<>'reject' AND symbol<>''")
    cash = sum(float(r["amount"] or 0) for r in db.query(
        "SELECT amount FROM cash_balances WHERE account_id='poems_id' AND ccy='IDR'"))
    rows, rets = [], {}
    for p in pos:
        sym = p["symbol"]
        is_fund = "MMF" in sym.upper()
        price = None
        if not is_fund:
            try:
                q = market.quote(sym, "ID")
                price = q.get("price")
            except Exception:
                price = None
            h = market.history(sym, "ID", period="1y", interval="1d")
            rets[sym] = _returns(h.get("bars") or [])
        ov = market.override(sym, "ID") if hasattr(market, "override") else None
        price = (ov or {}).get("price") or price or p["st_price"] or p["avg_cost"]
        val = float(p["qty"]) * float(price or 0)
        rows.append({"symbol": sym, "qty": p["qty"], "price_idr": price, "value_idr": round(val, 0),
                     "value_usd": round(val * idr, 2), "kind": "货币基金" if is_fund else "股票"})
    total_idr = sum(r["value_idr"] for r in rows) + cash
    for r in rows:
        r["weight"] = round(r["value_idr"] / total_idr, 4) if total_idr else None
    ihsg = _returns((market.history("^JKSE", None, period="1y", interval="1d") or {}).get("bars") or [])
    stocks = [r for r in rows if r["kind"] == "股票"]
    w_sum = sum(r["value_idr"] for r in stocks)
    port = defaultdict(float)
    for r in stocks:
        for t, v in rets.get(r["symbol"], {}).items():
            port[t] += v * (r["value_idr"] / w_sum if w_sum else 0)
    port = dict(port)
    for r in stocks:
        r["corr_ihsg"] = _corr(rets.get(r["symbol"], {}), ihsg)
    corr = [[_corr(rets.get(a["symbol"], {}), rets.get(b["symbol"], {})) for b in stocks] for a in stocks]

    def _vol(d):
        v = list(d.values())
        if len(v) < 30:
            return None
        m = sum(v) / len(v)
        return round(math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1)) * math.sqrt(244), 4)

    beta = None
    ks = sorted(set(port) & set(ihsg))
    if len(ks) >= 30:
        mi = sum(ihsg[k] for k in ks) / len(ks)
        mp = sum(port[k] for k in ks) / len(ks)
        var = sum((ihsg[k] - mi) ** 2 for k in ks)
        beta = round(sum((port[k] - mp) * (ihsg[k] - mi) for k in ks) / var, 3) if var else None
    total_usd = round(total_idr * idr, 2)
    return {"positions": rows, "cash_idr": round(cash, 0), "total_idr": round(total_idr, 0),
            "total_usd": total_usd, "idr_usd": idr,
            "fx_sensitivity": {"idr_minus_5pct_usd": round(-total_usd * (1 - 1 / 1.05), 2),
                               "idr_minus_10pct_usd": round(-total_usd * (1 - 1 / 1.10), 2)},
            "stocks": [r["symbol"] for r in stocks], "corr_matrix": corr,
            "stock_vol_annual": _vol(port), "ihsg_vol_annual": _vol(ihsg), "beta_ihsg": beta,
            "top_weight": max((r["weight"] or 0 for r in stocks), default=None),
            "note": "100% 以 IDR 计价：IDR 每贬值 5%，折美元权益约减少 fx_sensitivity 所示金额；"
                    "相关性/波动/beta 用近 1 年日收益，货币基金不参与。"}


def _safe(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {str(e)[:200]}"}


def report() -> dict:
    return {"by_type": _safe(by_type), "costs": _safe(costs), "benchmark": _safe(benchmark),
            "indonesia": _safe(indonesia), "as_of": market.now_iso()}
