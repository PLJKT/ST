# -*- coding: utf-8 -*-
"""从刚导出的静态快照（docs/data）生成 NUMBERS.md —— 文档里「当前数字」的唯一出处。

README / DEVELOPMENT 不再手写当前累计盈亏、权益这类会变的数，只引用 NUMBERS.md；
每日同步在 export_static 之后自动跑本脚本，所以它和线上站点永远是同一份数据。

用法：python -X utf8 tools/gen_numbers.py   （需要先有 docs/data/index.json）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def load(key: str):
    idx = json.loads((DOCS / "data" / "index.json").read_text(encoding="utf-8"))
    f = idx.get(key)
    return json.loads((DOCS / f).read_text(encoding="utf-8")) if f else None


def m(v) -> str:
    return "—" if v is None else f"{v:,.2f}"


def main() -> int:
    if not (DOCS / "data" / "index.json").exists():
        print("缺少 docs/data/index.json，先跑 tools/export_static.py")
        return 1
    mx = load("metrics") or {}
    meta = json.loads((DOCS / "snapshot-meta.json").read_text(encoding="utf-8"))
    groups = (mx.get("pnl_bridge") or {}).get("groups") or []
    r = mx.get("recon") or {}
    disc = load("discipline") or {}
    lines = [
        "# NUMBERS — 当前数字（自动生成，勿手改）",
        "",
        f"> 生成于 {meta.get('generated_at')}，来源：静态快照 `docs/data`（与线上站点同一份数据）。",
        "> README / DEVELOPMENT 里带日期的数字是当时的推导记录；**当前值以本文件为准**。",
        "",
        "## 各账户全历史累计盈亏（USD）",
        "",
        "| 账户 | 累计盈亏 | 口径 |",
        "|---|---:|---|",
    ]
    total = 0.0
    for g in groups:
        total += float(g.get("v") or 0)
        lines.append(f"| {g.get('name')} | **{m(g.get('v'))}** | {g.get('basis') or ''} |")
    lines += [f"| 合计（三账户相加） | **{m(round(total, 2))}** | 各账户口径不同，合计只作总览 |", ""]
    for g in groups:
        if g.get("note"):
            lines.append(f"- **{g.get('name')}**：{g['note']}")
    lines += [
        "",
        "## 富途（主账号）核对锚点",
        "",
        "| 项目 | 数值 |",
        "|---|---:|",
        f"| 期末权益（{r.get('equity_src') or '券商总资产'}） | {m(r.get('equity_broker_usd'))} |",
        f"| 现金（{(r.get('cash_broker_asof') or '')[:16]}） | {m(r.get('cash_broker_usd'))} |",
        f"| 持仓市值（券商快照） | {m(r.get('mv_broker'))} |",
        f"| 全历史净外部投入 | {m(r.get('net_external_usd'))} |",
        f"| 系统现金 − 券商现金 | {m(r.get('cash_gap'))} |",
        f"| 持仓快照时间 | {r.get('positions_snapshot') or '—'} |",
        "",
    ]
    if disc.get("summary"):
        s = disc["summary"]
        lines += ["## 纪律体检", "",
                  f"通过 {s.get('pass', 0)} · 超限 {s.get('warn', 0)} · 失效 {s.get('danger', 0)}", ""]
        for rule in disc.get("rules") or []:
            if rule.get("status") in ("warn", "danger"):
                lines.append(f"- {'⛔' if rule['status'] == 'danger' else '⚠️'} {rule['label']}：{rule['actual']}（上限 {rule['limit']}）")
        lines.append("")
    (ROOT / "NUMBERS.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"已写入 NUMBERS.md：{len(groups)} 个账户，合计 {total:,.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
