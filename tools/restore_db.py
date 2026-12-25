# -*- coding: utf-8 -*-
r"""用 data/snapshot/*.csv 重建 data/st.db（st.db 不再进 Git，换机器 / 新 clone 后跑这个）。

    python -X utf8 tools/restore_db.py               # 目标库已存在时拒绝覆盖
    python -X utf8 tools/restore_db.py --force       # 先把旧库改名为 st.db.bak-<时间>，再重建
    python -X utf8 tools/restore_db.py --out X.db    # 重建到别的文件（用于核对）
    python -X utf8 tools/restore_db.py --check       # 重建到临时文件并与现有 st.db 逐表逐行比对

建表用 app/db.py 的 SCHEMA（与线上同一份），列类型由 SQLite 列亲和性还原；
CSV 里的 \N 还原为 NULL，空串仍是空串。缓存表（行情/汇率/基本面/收盘价）不在快照里，
重建后为空，服务启动时会自动重新拉取。
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SNAP = ROOT / "data" / "snapshot"
DB = ROOT / "data" / "st.db"
NULL = r"\N"

csv.field_size_limit(1 << 30)


def _schema() -> str:
    # 直接读 app/db.py 的 SCHEMA 文本，避免 import app（会连带初始化默认库路径）
    src = (ROOT / "app" / "db.py").read_text(encoding="utf-8")
    start = src.index('SCHEMA = """') + len('SCHEMA = """')
    return src[start: src.index('"""', start)]


def build(out: Path) -> dict:
    manifest = json.loads((SNAP / "MANIFEST.json").read_text(encoding="utf-8"))
    if out.exists():
        out.unlink()
    con = sqlite3.connect(out)
    con.executescript(_schema())
    # 与 app/db.py init_db() 里的老库补列保持一致（列顺序要和线上库一样，逐行比对才对得上）
    # 列类型也要一致：无类型列不会把 CSV 里的 "191.36" 转成数字，逐行比对就对不上（12-24 同步因此失败）
    for table, col in (("positions", "quality TEXT"), ("positions", "quality_note TEXT"),
                       ("closed_trades", "quality TEXT"), ("closed_trades", "quality_note TEXT"),
                       ("trade_events", "quality TEXT"), ("trade_events", "quality_note TEXT"),
                       ("plan_log", "note TEXT"), ("trade_events", "holding_days REAL")):
        try:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
        except sqlite3.OperationalError:
            pass
    counts = {}
    for name, info in manifest["tables"].items():
        path = ROOT / info["csv"]
        with path.open(encoding="utf-8", newline="") as fh:
            rd = csv.reader(fh)
            cols = next(rd)
            have = {r[1] for r in con.execute(f"PRAGMA table_info({name})")}
            if not have:  # 快照里有、SCHEMA 里没有的表：按 CSV 表头建一张无类型表，保证不丢数据
                con.execute(f"CREATE TABLE {name}({', '.join(cols)})")
            else:          # 老库后补的列（init_db 里 ALTER 加的）：SCHEMA 没写就补上
                for col in cols:
                    if col not in have:
                        con.execute(f"ALTER TABLE {name} ADD COLUMN {col}")
            ph = ",".join("?" * len(cols))
            n = 0
            for row in rd:
                con.execute(f"INSERT INTO {name}({','.join(cols)}) VALUES ({ph})",
                             [None if v == NULL else v for v in row])
                n += 1
        if n != info["rows"]:
            raise SystemExit(f"{name}: 快照行数 {info['rows']}，实际导入 {n}")
        counts[name] = n
    con.commit()
    con.execute("PRAGMA journal_mode=WAL")
    con.close()
    return counts


def compare(a: Path, b: Path, tables) -> list[str]:
    ca, cb = sqlite3.connect(a), sqlite3.connect(b)
    diffs = []
    for t in tables:
        cols = [r[1] for r in ca.execute(f"PRAGMA table_info({t})")]
        q = f"SELECT {','.join(cols)} FROM {t} ORDER BY {','.join(cols)}"
        ra, rb = ca.execute(q).fetchall(), cb.execute(q).fetchall()
        if ra != rb:
            bad = next((i for i, (x, y) in enumerate(zip(ra, rb)) if x != y), min(len(ra), len(rb)))
            diffs.append(f"{t}: {len(ra)} vs {len(rb)} 行，首个差异在第 {bad} 行："
                         f"{ra[bad] if bad < len(ra) else None} ≠ {rb[bad] if bad < len(rb) else None}")
    return diffs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    if args.check:
        tmp = Path(tempfile.mkdtemp()) / "restore_check.db"
        counts = build(tmp)
        diffs = compare(DB, tmp, counts.keys())
        for d in diffs:
            print("  [diff]", d)
        print(("PASS" if not diffs else "FAIL") + f"：{len(counts)} 张表 / {sum(counts.values())} 行")
        return 0 if not diffs else 1

    out = Path(args.out) if args.out else DB
    if out.exists() and not args.out:
        if not args.force:
            print(f"{out} 已存在；确认要用快照覆盖请加 --force（旧库会先改名备份）")
            return 1
        bak = out.with_name(f"st.db.bak-{datetime.now():%Y%m%d-%H%M%S}")
        out.rename(bak)
        for suf in ("-wal", "-shm"):
            p = out.with_name(out.name + suf)
            if p.exists():
                p.rename(bak.with_name(bak.name + suf))
        print("旧库已备份为", bak.name)
    counts = build(out)
    print(f"完成：{out}  {len(counts)} 张表 / {sum(counts.values())} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
