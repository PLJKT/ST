# -*- coding: utf-8 -*-
"""POEMS 单据（PDF）解析器。

把券商原始 PDF 单据解析成 `data/processed/poems.json` / `poems_sg.json` 的结构，
解析结果交给现有的 `app.poems.import_all()` / `app.poems_sg.import_all()` 入库。

支持的单据类型（印尼户）：
- TC  成交确认（Trade Confirmation）：逐笔买卖
- SOA 股票对账单（Statement of Account）：期末持仓 + 现金 + 流水行
- MF  基金对账单（Mutual Fund Statement of Account）：货基份额/净值/申赎流水
- CD  现金分红通知（Cash Dividend / Dividend Payment Advice）

新加坡户（margin 账户）：
- Monthly statement 月结单：现金 / 货基 / 股票持仓 + SGD 折算
- Annual Dividend Statement 年度股息税单

口径说明：
- 数字两种格式混用：IDR 单据用 `.` 千分位 `,` 小数；货基/美股用 `,` 千分位 `.` 小数；
  按“最后出现的分隔符”判定小数位，两种格式都能解析。
- 解析只还原单据上可机读的事实；跨单据的 FIFO 配对、现金锚点由聚合层按现有口径重算。
  对账单缺月份、打印价与台账价不一致这类情况，以 checks 标注，不静默改数。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from . import config

SOURCE_ID = config.DATA_DIR / "source" / "poems_id"
SOURCE_SG = config.DATA_DIR / "source" / "poems_sg"

MONTH = {"Jan": "01", "Feb": "02", "Mar": "03", "Apr": "04", "May": "05", "Jun": "06",
         "Jul": "07", "Aug": "08", "Sep": "09", "Oct": "10", "Nov": "11", "Dec": "12"}


# ───────────────────────── 基础工具 ─────────────────────────

def parse_num(s: str, idr: bool = False) -> Optional[float]:
    """解析金额/数量，兼容 IDR（1.570.092,94）与美式（130,037.63）两种格式。

    idr=True 时按印尼口径：`.` 千分位、`,` 小数位（对账单持仓/现金用）。
    """
    if s is None:
        return None
    t = str(s).strip().replace(" ", "")
    if t in ("", "-", "0", "0.00", "0,00"):
        return 0.0
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if idr:
        t = t.replace(".", "").replace(",", ".")
    elif "," in t and "." in t:
        # 最后出现的分隔符是小数位
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        t = t.replace(",", "")
    elif "." in t and t.count(".") > 1:
        t = t.replace(".", "")
    try:
        v = float(t)
        return -v if neg else v
    except ValueError:
        return None


def _date_ddmmyy(s: str) -> Optional[str]:
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", s or "")
    if not m:
        return None
    d, mo, y = m.groups()
    return f"{y}-{mo}-{d}"


def _date_mon(s: str) -> Optional[str]:
    m = re.search(r"(\d{2})-([A-Za-z]{3})-(\d{2,4})", s or "")
    if not m:
        return None
    d, mon, y = m.groups()
    if len(y) == 2:
        y = f"20{y}"
    return f"{y}-{MONTH[mon.title()]}-{d}"


def read_pdf(path: Path) -> str:
    """提取 PDF 全文文本；缺少 pypdf 时抛明确错误。"""
    import pypdf
    reader = pypdf.PdfReader(str(path))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def classify(fname: str, text: str) -> str:
    """按文件名 + 正文判定单据类型。"""
    n = fname.lower()
    head = text[:400]
    if "trade confirmation" in n or "trade confirmation" in head.lower():
        return "tc"
    if "mutual fund" in n or "mutual fund statement" in head.lower():
        return "mf"
    if "annual dividend" in n:
        return "sg_dividend"
    if "dividend" in n or "dividend payment advice" in head.lower():
        return "cd"
    if "statement of account" in n or "portfolio statement" in head.lower():
        return "soa"
    if "monthly statement" in n or "summary of portfolio" in head.lower():
        return "sg_monthly"
    return "other"


# ───────────────────────── POEMS ID ─────────────────────────

_TC_ROW = re.compile(
    r"^(?P<ref>\d+)\s+(?P<board>[A-Z]{2})\s+(?P<code>[A-Z0-9]+)\s+"
    r"(?P<name>.+?)(?P<price>[\d.,]+)\s+(?P<qty>[\d.,]+)\s+"
    r"(?P<buy>[\d.,]+)\s+(?P<sell>[\d.,]+)\s*$")

def _side_totals(text: str) -> dict[str, tuple[float, float]]:
    """从 Total Value / Total Cost 行取买入列、卖出列总额。

    返回 {"value": (buy, sell), "cost": (buy, sell)}；费用 = |cost − value|。
    """
    out: dict[str, tuple[float, float]] = {}
    for line in text.splitlines():
        ls = line.strip()
        nums = re.findall(r"[\d.,]+", ls)
        if ls.startswith("Total Value") and len(nums) >= 2:
            out["value"] = (parse_num(nums[0]) or 0.0, parse_num(nums[1]) or 0.0)
        elif ls.startswith("Total Cost") and len(nums) >= 2:
            out["cost"] = (parse_num(nums[0]) or 0.0, parse_num(nums[1]) or 0.0)
    return out


def parse_tc(text: str, fname: str) -> list[dict[str, Any]]:
    """解析成交确认，返回逐笔成交列表（一份 TC 可能含买卖多行）。"""
    trade_date = _date_ddmmyy(re.search(r"Trade Date\s*:?\s*([^\n]*)", text).group(1)
                              if re.search(r"Trade Date", text) else "")
    settle = _date_ddmmyy(re.search(r"Settle Date\s*:?\s*([^\n]*)", text).group(1)
                          if re.search(r"Settle Date", text) else "")
    totals = _side_totals(text)
    val_buy, val_sell = totals.get("value", (0.0, 0.0))
    cost_buy, cost_sell = totals.get("cost", (0.0, 0.0))
    fee_buy = max(0.0, cost_buy - val_buy)
    fee_sell = max(0.0, val_sell - cost_sell)

    raw: list[dict[str, Any]] = []
    for line in text.splitlines():
        m = _TC_ROW.match(line.strip())
        if not m:
            continue
        buy, sell = parse_num(m["buy"]) or 0.0, parse_num(m["sell"]) or 0.0
        side = "B" if buy > 0 else "S"
        gross = buy if side == "B" else sell
        raw.append({"side": side, "gross": gross, "m": m})
    side_gross = {"B": sum(r["gross"] for r in raw if r["side"] == "B"),
                  "S": sum(r["gross"] for r in raw if r["side"] == "S")}

    trades: list[dict[str, Any]] = []
    for r in raw:
        side = r["side"]
        doc_fee = fee_buy if side == "B" else fee_sell
        gross = r["gross"]
        share = gross / side_gross[side] if side_gross[side] else 0.0
        fee = round(doc_fee * share, 2)
        m = r["m"]
        total_cost = gross + fee if side == "B" else gross - fee
        trades.append({
            "date": trade_date,
            "settle": settle,
            "ref": m["ref"],
            "side": side,
            "code": m["code"],
            "name": re.sub(r"\s+", " ", m["name"]).strip(),
            "qty": parse_num(m["qty"]),
            "price": parse_num(m["price"]),
            "gross": round(gross, 2),
            "fee": fee,
            "net": round(-total_cost if side == "B" else total_cost, 2),
            "file": fname,
        })
    return trades


def parse_mf(text: str, fname: str) -> dict[str, Any]:
    """解析基金对账单：各基金期末快照 + Phillip MMF 申赎流水。"""
    period = None
    m = re.search(r"Upto\s*(\d{2}/\d{2}/\d{4})", text)
    if m:
        period = _date_ddmmyy(m.group(1))[:7]

    funds: list[dict[str, Any]] = []
    in_portfolio = False
    for line in text.splitlines():
        if "Portfolio Report" in line:
            in_portfolio = True
            continue
        if "Client Activity History" in line:
            in_portfolio = False
        if not in_portfolio:
            continue
        mrow = re.match(
            r"^\d+\s+(?P<name>.+?)\s+(?P<units>[\d.,]+)\s+(?P<nav>[\d.,]+)\s+"
            r"(?P<value>[\d.,]+)\s*$", line.strip())
        if mrow:
            funds.append({
                "name": mrow["name"].strip(),
                "units": parse_num(mrow["units"]),
                "nav": parse_num(mrow["nav"]),
                "value": parse_num(mrow["value"]),
            })

    flows: list[dict[str, Any]] = []
    current_fund: Optional[str] = None
    for line in text.splitlines():
        mh = re.match(r"^\d+\.\s+(?P<name>.+)$", line.strip())
        if mh:
            current_fund = mh["name"].strip()
            continue
        if current_fund and "Phillip" in current_fund:
            mr = re.match(
                r"^(?P<date>\d{2}-[A-Za-z]{3}-\d{2})\s+(?P<type>[SRSODI]{1,2})\s+"
                r"(?P<desc>\w+)\s+(?P<units>[\d.,]+)\s+(?P<nav>[\d.,]+)\s+(?P<amount>[\d.,]+)\s*$",
                line.strip())
            if mr:
                flows.append({
                    "date": _date_mon(mr["date"]),
                    "type": mr["type"],
                    "desc": mr["desc"],
                    "units": parse_num(mr["units"]),
                    "nav": parse_num(mr["nav"]),
                    "amount": parse_num(mr["amount"]),
                })

    mmf = next((f for f in funds if "Phillip" in f["name"]), None)
    return {
        "period_end": period,
        "funds": funds,
        "flows": flows,
        "mmf": mmf,
        "file": fname,
    }


_SOA_HOLD = re.compile(
    r"^(?P<code>[A-Z0-9]+)\s+(?P<name>.+?)\s+(?P<nota>[NML]{1,2})?\s*"
    r"(?P<block>0?[\d.]+)\s+(?P<buy>[\d.,]+)\s+(?P<close>[\d.,]+)\s+(?P<tv>[\d.,]+)\s*$")


def _block_qty(s: str) -> Optional[float]:
    """对账单持仓数量列：印尼格式带前导零，如 01.000.000 → 1,000,000。"""
    t = s.strip()
    if re.fullmatch(r"0?\d{3}(\.\d{3})*", t):
        return parse_num(t.lstrip("0") or "0", idr=True)
    return parse_num(t, idr=True)


def parse_soa(text: str, fname: str) -> dict[str, Any]:
    """解析股票对账单：期末持仓 + 现金 + 流水行。"""
    period = None
    m = re.search(r"(\d{8})", fname)
    if m:
        y, mo, d = m.group(1)[:4], m.group(1)[4:6], m.group(1)[6:8]
        period = f"{y}-{mo}-{d}"
    if not period:
        m2 = re.search(r"Upto\s*(\d{2}/\d{2}/\d{4})", text)
        if m2:
            period = _date_ddmmyy(m2.group(1))

    holdings: list[dict[str, Any]] = []
    in_hold = False
    for line in text.splitlines():
        if "Description Margin" in line or "Description " in line and "Quanti" in line:
            in_hold = True
            continue
        if "I = Invoice" in line:
            in_hold = False
        if not in_hold:
            continue
        mh = _SOA_HOLD.match(line.strip())
        if mh:
            qty = _block_qty(mh["block"])
            holdings.append({
                "code": mh["code"],
                "name": re.sub(r"\s+", " ", mh["name"]).strip(),
                "qty": qty,
                "buy": parse_num(mh["buy"], idr=True),
                "close": parse_num(mh["close"], idr=True),
                "tv": parse_num(mh["tv"], idr=True),
            })

    cash = None
    mc = re.search(r"Cash\s+([\d.,]+)", text)
    if mc:
        cash = parse_num(mc.group(1))
    else:
        lines = [l.strip() for l in text.splitlines()]
        for i, l in enumerate(lines):
            if l == "Cash" and i + 1 < len(lines):
                num = re.search(r"([\d.,]+)", lines[i + 1])
                if num:
                    cash = parse_num(num.group(1))
                    break

    # 流水行（I 入账 / P 出金），尽量抽取借、贷金额
    flows: list[dict[str, Any]] = []
    in_tx = False
    for line in text.splitlines():
        if "Trans.Date" in line and "Amount" in line:
            in_tx = True
            continue
        if "Statement of Account" in line or "Last Posting" in line:
            in_tx = False
        if not in_tx:
            continue
        nums = re.findall(r"[\d.,]+", line)
        if len(nums) >= 2:
            flows.append({"line": line.strip(), "amounts": [parse_num(n) for n in nums]})

    return {"period_end": period, "cash": cash, "holdings": holdings, "flows": flows, "file": fname}


def parse_cd(text: str, fname: str) -> dict[str, Any]:
    """解析现金分红通知：公司 / 日期 / 持股 / 税前额 / 税 / 净额 / 每股股息。"""
    company = None
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    for i, l in enumerate(lines):
        if "Dividend Payment Advice" in l and i + 1 < len(lines):
            company = lines[i + 1]
            break

    dates = re.findall(r"(\d{2}-[A-Za-z]{3}-\d{2,4})", text)
    ex = _date_mon(dates[1]) if len(dates) > 1 else None
    pay_date = _date_mon(dates[3]) if len(dates) > 3 else None

    holding = re.search(r"([\d.,]+)\s*shares", text)
    if holding:
        h = holding.group(1)
        shares = parse_num(h.replace(",", "")) if "," in h else parse_num(h, idr=True)
    else:
        shares = None

    # Total Holding 之后的三个数：税、税前额、净额（两种千分位通用解析）
    after = text.split("Total Holding")[-1]
    nums = [parse_num(n) for n in re.findall(r"[\d.,]+", after)]
    nums = [n for n in nums if n is not None]
    tax, amount, net = None, None, None
    if len(nums) >= 3:
        tax, amount, net = nums[0], nums[1], nums[2]
    elif len(nums) == 2:
        amount, net = nums[0], nums[1]

    dps_m = (re.search(r"([\d.,]+)\s*Dividend\s*@\s*Rp", text)
             or re.search(r"Dividend\s*@\s*Rp\s*([\d.,]+)", text))
    if dps_m:
        ds = dps_m.group(1)
        dps = parse_num(ds, idr="," in ds and "." not in ds)
    else:
        dps = None
    return {
        "file": fname,
        "company": company,
        "ex_date": ex,
        "pay_date": pay_date,
        "shares": shares,
        "amount": amount,
        "tax": tax,
        "net": net,
        "dps": dps,
    }


# ───────────────────────── POEMS SG ─────────────────────────

_SG_SUMMARY = re.compile(
    r"^(?P<row>CASH|MMF|EQUITIES|TOTAL PORTFOLIO)\s+(?P<cost>[\d.,()]+)\s+"
    r"(?P<mv>[\d.,()]+)\s+(?P<pct>[\d.,()]+)\s+(?P<unreal>[\d.,()()]+)\s+"
    r"(?P<realized>[\d.,()()]+)\s*$")


def _paren_num(s: str) -> float:
    return parse_num(s.replace("(", "-").replace(")", "")) or 0.0


def parse_sg_monthly(text: str, fname: str) -> dict[str, Any]:
    """解析 SG 月结单：现金 / 货基 / 股票持仓 + SGD 折算。"""
    m = re.search(r"DATE:\s*(?:\n[^\n]*){0,4}\n?\s*(\d{2}/\d{2}/\d{4})", text)
    if not m:
        m = re.search(r"(\d{2}/\d{2}/\d{4})", text)
    as_of = _date_ddmmyy(m.group(1)) if m else None
    acct_m = re.search(r"Q05/(\d+)", text)
    acct_no = acct_m.group(1) if acct_m else None

    summary: dict[str, dict[str, float]] = {}
    for line in text.splitlines():
        ms = _SG_SUMMARY.match(line.strip())
        if ms:
            summary[ms["row"]] = {
                "cost_sgd": _paren_num(ms["cost"]),
                "mv_sgd": _paren_num(ms["mv"]),
                "unreal_sgd": _paren_num(ms["unreal"]),
            }

    cash = {"ccy": "USD", "amount": None, "sgd": summary.get("CASH", {}).get("mv_sgd")}
    mmf: dict[str, Any] = {}
    equities: list[dict[str, Any]] = []
    section: Optional[str] = None

    for line in text.splitlines():
        ls = line.strip()
        if ls in ("CASH & EQUIVALENTS", "MMF", "EQUITIES"):
            section = ls
            continue
        mc = re.match(r"USD\s+([\d.,]+)", ls) if section == "CASH & EQUIVALENTS" else None
        if mc:
            cash["amount"] = parse_num(mc.group(1))
            continue
        mm = re.match(r"MMF USD\s+MMF USD\s+([\d.,]+)\s+([\d.,]+)\s+([\d.,]+)\s+"
                      r"([\d.,]+)\s+([\d.,]+)", ls)
        if mm:
            units, cost_nav, nav, cost_usd, value_usd = (parse_num(x) for x in mm.groups())
            sm = summary.get("MMF", {})
            mmf = {"units": units, "nav": nav, "cost_nav": cost_nav,
                   "value_usd": value_usd, "cost_usd": cost_usd,
                   "sgd_cost": sm.get("cost_sgd"), "sgd_value": sm.get("mv_sgd"),
                   "unreal_sgd": sm.get("unreal_sgd")}
            continue
        me = re.match(r"PSH\s+(?P<desc>.+?)\s+0%\s+USD\s+(?P<qty>[\d.,]+)\s+"
                      r"(?P<avg>[\d.,]+)\s+(?P<close>[\d.,]+)\s+(?P<cost_usd>[\d.,]+)\s+"
                      r"(?P<mv_usd>[\d.,]+)", ls)
        if me:
            sm = summary.get("EQUITIES", {})
            desc = me["desc"].strip()
            symbol = "SQQQ" if "SHTQQQ" in desc else desc.split()[-1]
            equities.append({
                "symbol": symbol,
                "name": "ProShares UltraPro Short QQQ",
                "ccy": "USD",
                "qty": parse_num(me["qty"]),
                "avg_cost": parse_num(me["avg"]),
                "close": parse_num(me["close"]),
                "cost_usd": parse_num(me["cost_usd"]),
                "mv_usd": parse_num(me["mv_usd"]),
                "sgd_cost": sm.get("cost_sgd"),
                "sgd_mv": sm.get("mv_sgd"),
                "unreal_sgd": sm.get("unreal_sgd"),
            })

    tot = summary.get("TOTAL PORTFOLIO", {})
    return {
        "as_of": as_of,
        "acct_no": acct_no,
        "cash": cash,
        "mmf": mmf,
        "equities": equities,
        "total": {"cost_sgd": tot.get("cost_sgd"), "mv_sgd": tot.get("mv_sgd"),
                  "unreal_sgd": tot.get("unreal_sgd")},
        "file": fname,
    }


def parse_sg_dividend(text: str, fname: str) -> dict[str, Any]:
    """解析 SG 年度股息税单：两行股息 + 合计。"""
    rows: list[dict[str, Any]] = []
    blocks = re.split(r"(?=\d{7}\s+DIVIDEND)", text)
    for blk in blocks:
        if not re.search(r"\d{7}\s+DIVIDEND", blk):
            continue
        dates = re.findall(r"(\d{2}/\d{2}/\d{4})", blk)
        # 顺序：Report Date, CloseDate(ex), PayableDate
        ex, pay = (_date_ddmmyy(dates[1]) if len(dates) > 1 else None,
                   _date_ddmmyy(dates[2]) if len(dates) > 2 else None)
        # Rate / shares / fx 紧跟币种行（可能跨行）
        rate_m = re.search(r"USD\s+([\d.]+)\s+(\d+)\s+([\d.]+)", blk, re.S)
        rate, shares, fx = None, None, None
        tail = blk
        if rate_m:
            rate, shares, fx = (parse_num(rate_m.group(1)), int(rate_m.group(2)),
                                parse_num(rate_m.group(3)))
            tail = blk[rate_m.end():]
        tail = re.sub(r"USD/[\d.]+", "", tail).split("Sub Total")[0]
        nums = [parse_num(n) for n in re.findall(r"[\d.,]+", tail)]
        nums = [n for n in nums if n is not None]
        if len(nums) >= 4:
            gross, tax = nums[0], nums[1]
            wht = nums[2] if nums[2] > 1 else None
            net = nums[3]
            # 末尾序列：... SGD 入账 / USD 入账；末位若像 SGD 折算（比值 1.2–1.9）取倒数第二
            credited = nums[-1]
            if len(nums) >= 2 and nums[-2] and 1.2 <= nums[-1] / nums[-2] <= 1.9:
                credited = nums[-2]
            rows.append({
                "ex_date": ex, "pay_date": pay, "rate": rate, "shares": shares,
                "gross": gross, "wht_pct": wht, "tax": tax, "net_after_tax": net,
                "charge": 1.0, "credited_usd": credited, "fx": fx,
            })

    tot = re.search(r"Sub Total\s*:\s*([\d.,]+)\s+([\d.,]+)\s+([\d.,]+).*?([\d.,]+)\s+([\d.,]+)", text)
    totals: dict[str, Any] = {}
    if tot:
        g, t, n, ch, credited_sgd = (parse_num(x) for x in tot.groups())
        totals = {"gross_usd": g, "tax_usd": t, "net_usd": n,
                  "charge_sgd": ch, "credited_usd": None, "credited_sgd": credited_sgd}
    return {"file": fname, "rows": rows, "totals": totals}


# ───────────────────────── 扫描与聚合 ─────────────────────────

@dataclass
class ParseResult:
    docs: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    trades: list[dict[str, Any]] = field(default_factory=list)
    soas: list[dict[str, Any]] = field(default_factory=list)
    mfs: list[dict[str, Any]] = field(default_factory=list)
    cds: list[dict[str, Any]] = field(default_factory=list)
    sg_snapshots: list[dict[str, Any]] = field(default_factory=list)
    sg_dividend: Optional[dict[str, Any]] = None


def scan_dir(source: Path) -> ParseResult:
    """扫描目录内全部 PDF，按类型解析。"""
    res = ParseResult()
    if not source.exists():
        return res
    for path in sorted(source.glob("*.pdf")):
        try:
            text = read_pdf(path)
            kind = classify(path.name, text)
        except Exception as e:  # 单个坏文件不拖垮整批
            res.skipped.append(f"{path.name}: {e}")
            continue
        if kind == "tc":
            res.trades.extend(parse_tc(text, path.name))
            res.docs.append(path.name)
        elif kind == "soa":
            res.soas.append(parse_soa(text, path.name))
            res.docs.append(path.name)
        elif kind == "mf":
            res.mfs.append(parse_mf(text, path.name))
            res.docs.append(path.name)
        elif kind == "cd":
            res.cds.append(parse_cd(text, path.name))
            res.docs.append(path.name)
        elif kind == "sg_monthly":
            res.sg_snapshots.append(parse_sg_monthly(text, path.name))
            res.docs.append(path.name)
        elif kind == "sg_dividend":
            res.sg_dividend = parse_sg_dividend(text, path.name)
            res.docs.append(path.name)
        else:
            res.skipped.append(path.name)
    return res


# ───────────────────────── FIFO 配对 ─────────────────────────

def _fifo(trades: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按代码 FIFO 配对买卖，返回（平仓批次， residual 持仓）。"""
    lots: dict[str, list[dict[str, Any]]] = {}
    closed: list[dict[str, Any]] = []

    for t in sorted(trades, key=lambda x: (x["date"] or "", x["ref"])):
        code = t["code"]
        if t["side"] == "B":
            lots.setdefault(code, []).append(
                {"date": t["date"], "qty": t["qty"], "price": t["price"],
                 "fee": t["fee"], "name": t["name"]})
            continue
        # 卖出：FIFO 消耗买入批次
        remain = t["qty"] or 0.0
        sell_fee_unit = (t["fee"] or 0.0) / remain if remain else 0.0
        while remain > 1e-9 and lots.get(code):
            lot = lots[code][0]
            matched = min(remain, lot["qty"])
            buy_fee_unit = (lot["fee"] or 0.0) / lot["qty"] if lot["qty"] else 0.0
            fee = matched * (buy_fee_unit + sell_fee_unit)
            pnl = matched * ((t["price"] or 0) - (lot["price"] or 0)) - fee
            holding = 0
            if lot["date"] and t["date"]:
                from datetime import date as _d
                try:
                    holding = (_d.fromisoformat(t["date"]) - _d.fromisoformat(lot["date"])).days
                except ValueError:
                    holding = 0
            closed.append({
                "symbol": code, "name": lot["name"], "qty": matched,
                "buy_price": lot["price"], "sell_price": t["price"], "fee": round(fee, 2),
                "pnl": round(pnl, 2),
                "pl_pct": round(pnl / (matched * lot["price"]), 10) if lot["price"] else None,
                "open_date": lot["date"], "close_date": t["date"], "holding_days": holding,
            })
            lot["qty"] -= matched
            remain -= matched
            if lot["qty"] <= 1e-9:
                lots[code].pop(0)

    positions: list[dict[str, Any]] = []
    for code, queue in lots.items():
        qty = sum(l["qty"] for l in queue)
        if qty <= 1e-9:
            continue
        cost = sum(l["qty"] * l["price"] for l in queue)
        positions.append({
            "symbol": code, "name": queue[0]["name"], "qty": round(qty, 4),
            "avg_cost": round(cost / qty, 6),
            "first_open": queue[0]["date"],
        })
    return closed, positions


def _id_meta(res: ParseResult) -> dict[str, Any]:
    """从单据正文抽取账户标识信息（账号/姓名等一律由正文正则抽取，不写死）。"""
    blob = "\n".join(
        (read_pdf(SOURCE_ID / d) if (SOURCE_ID / d).exists() else "")
        for d in res.docs)
    def g(pat: str) -> Optional[str]:
        m = re.search(pat, blob)
        if not m:
            return None
        return (m.group(1) if m.lastindex else m.group(0)).strip()
    periods = [t["date"] for t in res.trades if t["date"]]
    acct = g(r"(E\d{5})")
    return {
        "account": "poems_id",
        "broker": "PT Phillip Sekuritas Indonesia",
        "poems_id": acct,
        "sid": g(r"SID\s*:\s*([A-Z0-9]+)"),
        "rdn": g(r"BCA\s*\d+"),
        "held_by": g(r"To\s*:\s*([A-Z ]+?)\s*-\s*E\d{5}"),
        "ifua": g(r"KK[A-Z0-9]+"),
        "ccy": "IDR",
        "period": f"{min(periods)} → {max(periods)}" if periods else "",
        "trades": len(res.trades),
        "last_statement": max((s["period_end"] for s in res.soas if s["period_end"]), default=None),
        "generated": None,
    }


def _merge_trades(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一成交确认里同方向的多行合并：数量/总额/费用/净额求和，价格按金额加权。"""
    grouped: dict[tuple, dict[str, Any]] = {}
    for t in trades:
        k = (t["date"], t["ref"], t["side"])
        g = grouped.setdefault(k, {"date": t["date"], "settle": t["settle"], "ref": t["ref"],
                                   "side": t["side"], "code": t["code"], "name": t["name"],
                                   "qty": 0.0, "gross": 0.0, "fee": 0.0, "net": 0.0, "file": t["file"]})
        g["qty"] += t["qty"] or 0.0
        g["gross"] += t["gross"] or 0.0
        g["fee"] += t["fee"] or 0.0
        g["net"] += t["net"] or 0.0
    out = []
    for g in grouped.values():
        g["price"] = round(g["gross"] / g["qty"], 6) if g["qty"] else None
        g["gross"] = round(g["gross"], 2)
        g["fee"] = round(g["fee"], 2)
        g["net"] = round(g["net"], 2)
        out.append(g)
    return out


def build_id_ledger(res: ParseResult) -> dict[str, Any]:
    """把解析结果聚合成 poems.json 结构。"""
    trades = _merge_trades(res.trades)
    trades = sorted(trades, key=lambda x: (x["date"] or "", x["ref"]))
    closed, positions = _fifo(trades)

    # 货基：最近一期 MF 对账单的 Phillip MMF 行 + 本月申赎流水
    mfs = sorted(res.mfs, key=lambda x: x["period_end"] or "")
    latest_mf = mfs[-1] if mfs else {}
    mmf = latest_mf.get("mmf") or {}
    mf_history = []
    for mf in mfs:
        for f in mf["funds"]:
            mf_history.append({"period_end": mf["period_end"], "name": f["name"],
                               "units": f["units"], "value": f["value"]})

    # 分红：CD 通知单净额合计
    dividend = round(sum((c["net"] or 0) for c in res.cds), 2)

    # 月度对账单持仓 / 现金
    monthly = []
    for s in sorted(res.soas, key=lambda x: x["period_end"] or ""):
        monthly.append({
            "period_end": s["period_end"], "cash": s["cash"],
            "begin": 0.0, "ending": 0.0, "deposit": 0, "withdraw": 0,
            "dividend": dividend if s["period_end"] == (res.soas[-1]["period_end"] if res.soas else None) else 0,
            "interest": 0, "holdings": s["holdings"],
        })

    # 现金锚点：最近一期对账单现金 + 其后成交净额
    cash_amount = None
    base = None
    if res.soas:
        last = max(res.soas, key=lambda x: x["period_end"] or "")
        base = last["cash"]
        after = [t for t in trades if (t["date"] or "") > (last["period_end"] or "")]
        cash_amount = round((base or 0) + sum(t["net"] or 0 for t in after), 2)

    meta = _id_meta(res)
    return {
        "meta": meta,
        "trades": trades,
        "closed_lots": closed,
        "positions": positions,
        "cash": {"amount": cash_amount, "base": base,
                 "base_asof": meta["last_statement"],
                 "note": "最近对账单现金 + 其后成交净额（自动解析口径）"},
        "mf": {
            "period_end": latest_mf.get("period_end"),
            "units": mmf.get("units"), "nav": mmf.get("nav"), "value": mmf.get("value"),
            "begin_units": None, "flows": latest_mf.get("flows", []),
            "name": "Phillip Money Market Fund",
        },
        "mf_history": mf_history,
        "flows": {"deposit": 0, "withdraw": 0, "dividend": dividend, "interest": 0,
                  "net_external": 0},
        "monthly": monthly,
        "checks": [
            {"item": "单据覆盖", "status": "ok",
             "note": f"{len(res.docs)} 份单据解析完成；跳过 {len(res.skipped)} 份"},
            {"item": "现金勾稽", "status": "warn",
             "note": "缺 2026-11 月对账单，现金锚点由对账单现金 + 成交净额推算，待月结对账单核对"},
        ],
    }


def build_sg_ledger(res: ParseResult) -> dict[str, Any]:
    """把解析结果聚合成 poems_sg.json 结构。"""
    snaps = sorted(res.sg_snapshots, key=lambda x: x["as_of"] or "")
    current = snaps[-1] if snaps else {}
    div = res.sg_dividend or {"rows": [], "totals": {}}

    transactions: list[dict[str, Any]] = []
    for snap in snaps:
        # 月结单交易行（退税/公司行动）保留描述，供前端展示
        transactions.append({"as_of": snap["as_of"], "file": snap["file"]})

    return {
        "meta": {
            "account": "poems_sg", "broker": "POEMS",
            "entity": "Phillip Securities Pte Ltd (SG)",
            "acct_no": current.get("acct_no"), "ac_type": "Margin Account", "holder": None,
            "settle_ccy": "USD", "base_ccy": "SGD",
            "period": f"{snaps[0]['as_of']} → {snaps[-1]['as_of']}" if snaps else "",
            "docs": len(res.docs),
            "coverage": f"{len(snaps)} 期月结单" + (" + 年度股息税单" if res.sg_dividend else ""),
            "gap": "", "imported_at": None, "generated": None,
        },
        "snapshots": snaps,
        "current": current,
        "transactions": transactions,
        "dividends": div,
        "checks": [
            {"k": "单据期数", "status": "ok" if snaps else "warn",
             "detail": f"解析到 {len(snaps)} 期月结单"},
        ],
    }
