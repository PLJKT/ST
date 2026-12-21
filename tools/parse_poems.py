# -*- coding: utf-8 -*-
r"""POEMS 单据 PDF 解析入口：解析原始单据 → 生成 processed JSON → 复用现有 import_all 入库。

用法（在 ST 目录下，用项目 venv）：
    # 干跑：只解析、和现有台账对比，不改文件不写库
    .\.venv\Scripts\python.exe -X utf8 tools\parse_poems.py

    # 写出 processed JSON（不写库）
    .\.venv\Scripts\python.exe -X utf8 tools\parse_poems.py --write

    # 写出并入库（调 app.poems.import_all / app.poems_sg.import_all）
    .\.venv\Scripts\python.exe -X utf8 tools\parse_poems.py --write --import

    # 只跑其中一个账户
    .\.venv\Scripts\python.exe -X utf8 tools\parse_poems.py --id
    .\.venv\Scripts\python.exe -X utf8 tools\parse_poems.py --sg
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import poems_parser as P  # noqa: E402


def _load_existing(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _report_id(new: dict, old: dict) -> list[str]:
    lines: list[str] = []
    ot = {(t["date"], t["ref"], t["side"]): t for t in old.get("trades", [])}
    nt = {(t["date"], t["ref"], t["side"]): t for t in new.get("trades", [])}
    lines.append(f"成交：现有 {len(ot)} 笔 / 解析 {len(nt)} 笔")
    missing = sorted(set(ot) - set(nt))
    extra = sorted(set(nt) - set(ot))
    if missing:
        lines.append(f"  现有有、解析缺：{missing}")
    if extra:
        lines.append(f"  解析多出：{extra}")
    net_diffs = []
    for k in sorted(set(ot) & set(nt)):
        d = abs(float(ot[k].get("net") or 0) - float(nt[k].get("net") or 0))
        if d > 1.0:
            net_diffs.append(f"{k} 净额差 {d:.2f}")
    if net_diffs:
        lines.append("  净额差异（>1 IDR）：" + "; ".join(net_diffs[:10]))

    op = {(p["symbol"]): p for p in old.get("positions", [])}
    np_ = {(p["symbol"]): p for p in new.get("positions", [])}
    lines.append(f"残持仓：现有 {len(op)} 只 / 解析 {len(np_)} 只")
    for sym in sorted(set(op) | set(np_)):
        o, n = op.get(sym), np_.get(sym)
        oq = o.get("qty") if o else None
        nq = n.get("qty") if n else None
        lines.append(f"  {sym}: 现有 {oq} / 解析 {nq}"
                     + (f" 均价 {o.get('avg_cost')} / {n.get('avg_cost')}" if o and n else ""))

    om, nm = old.get("mf", {}), new.get("mf", {})
    lines.append(f"货基：现有 {om.get('units')} 份 净值 {om.get('nav')} 市值 {om.get('value')}"
                 f" / 解析 {nm.get('units')} 份 净值 {nm.get('nav')} 市值 {nm.get('value')}")
    oc, nc = old.get("cash", {}), new.get("cash", {})
    lines.append(f"现金锚点：现有 {oc.get('amount')}（{oc.get('base_asof')}）"
                 f" / 解析 {nc.get('amount')}（{nc.get('base_asof')}）")
    od = old.get("flows", {}).get("dividend")
    lines.append(f"分红合计：现有 {od} / 解析 {new.get('flows', {}).get('dividend')}")
    return lines


def _report_sg(new: dict, old: dict) -> list[str]:
    lines: list[str] = []
    os_, ns = old.get("snapshots", []), new.get("snapshots", [])
    lines.append(f"月结单：现有 {len(os_)} 期 / 解析 {len(ns)} 期")
    for s in ns:
        eq = s["equities"][0] if s["equities"] else None
        lines.append(f"  {s['as_of']}: 现金 {s['cash'].get('amount')} USD "
                     f"货基 {s['mmf'].get('units')} 股 {eq['qty'] if eq else '-'}")
    od = old.get("dividends", {}).get("rows", [])
    nd = new.get("dividends", {}).get("rows", [])
    lines.append(f"股息记录：现有 {len(od)} 笔 / 解析 {len(nd)} 笔")
    for r in nd:
        lines.append(f"  {r['ex_date']} 股数 {r['shares']} 毛 {r['gross']} 税 {r['tax']} "
                     f"净 {r['net_after_tax']} 入账 {r['credited_usd']} 汇率 {r['fx']}")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description="POEMS 单据 PDF 解析与入库")
    ap.add_argument("--write", action="store_true", help="写出 processed JSON")
    ap.add_argument("--import", dest="do_import", action="store_true", help="写出后调 import_all 入库")
    ap.add_argument("--id", action="store_true", help="只跑 POEMS ID")
    ap.add_argument("--sg", action="store_true", help="只跑 POEMS SG")
    args = ap.parse_args()
    scope_id = not args.sg
    scope_sg = not args.id

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    exit_code = 0

    if scope_id:
        res = P.scan_dir(P.SOURCE_ID)
        ledger = P.build_id_ledger(res)
        ledger["meta"]["generated"] = stamp
        old = _load_existing(P.config.PROCESSED_DIR / "poems.json")
        print("== POEMS ID ==")
        for line in _report_id(ledger, old):
            print(line)
        if res.skipped:
            print("  跳过单据：")
            for s in res.skipped:
                print(f"    - {s}")
        if args.write:
            (P.config.PROCESSED_DIR / "poems.json").write_text(
                json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
            print("  已写出 poems.json")
        if args.do_import:
            from app import poems
            n = poems.import_all()
            print(f"  入库完成：成交 {n.get('trades')} / 平仓 {n.get('closed')} / 持仓 {n.get('positions')}")

    if scope_sg:
        res = P.scan_dir(P.SOURCE_SG)
        ledger = P.build_sg_ledger(res)
        ledger["meta"]["generated"] = stamp
        old = _load_existing(P.config.PROCESSED_DIR / "poems_sg.json")
        print("\n== POEMS SG ==")
        for line in _report_sg(ledger, old):
            print(line)
        if res.skipped:
            print("  跳过单据：")
            for s in res.skipped:
                print(f"    - {s}")
        if args.write:
            (P.config.PROCESSED_DIR / "poems_sg.json").write_text(
                json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
            print("  已写出 poems_sg.json")
        if args.do_import:
            from app import poems_sg
            n = poems_sg.import_all()
            print(f"  入库完成：持仓 {n.get('positions')} / 现金 {n.get('cash')}")

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
