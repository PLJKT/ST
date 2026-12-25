# -*- coding: utf-8 -*-
"""每日自动同步：富途 OpenAPI → 台账 → 纪律/计划核对 → 静态站 → 双仓库推送。

一条命令跑完整条链，任何一步失败即停，不会把半成品发布出去；失败、token 将到期、
纪律超限、计划外交易都会通过 app/notify.py 推送（Windows 通知 + 可选 Telegram/邮件/Webhook）：
  0. 检查富途授权剩余天数（≤3 天提醒）
  1. tools/futu_collect.py    拉最新流水/持仓快照（退出码 3 = refresh_token 已失效）
  2. tools/update_from_api.py 新流水与持仓并入 data/st.db；认不出的流水进隔离区，不阻塞
  3. app.plans.audit()        新成交逐笔对上「模拟/预检」计划，标出计划外交易
  4. 确保本机 8300 服务在跑（当前源码起的进程）
  5. /api/discipline          纪律体检，超限即推送
  6. tools/export_static.py   重算指标、导出 docs/，再生成 NUMBERS.md
  7. tools/redact_audit.py    脱敏扫描，必须 PASS
  8. tools/publish_public.py  生成公开镜像
  9. 数据收尾：WAL checkpoint → 表快照 CSV → manifest → verify_data → 不变量测试（tests/）
 10. git commit + push（私有 ST-archive、公开 ST 各一次）

用法：
    python -X utf8 tools/daily_sync.py                # 正式跑
    python -X utf8 tools/daily_sync.py --dry-run      # 只拉取与核对，不写不发布
    python -X utf8 tools/daily_sync.py --no-push      # 本地更新，不推远端
    python -X utf8 tools/daily_sync.py --no-notify    # 不推送（只写 alerts.jsonl）

日志：data/logs/daily_sync_YYYYMMDD_HHMMSS.log，状态：data/logs/last_status.json，告警：data/logs/alerts.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import notify, syncstatus  # noqa: E402  (只依赖标准库与 app.db)

PUBLIC = Path(os.environ.get("ST_PUBLIC", str(ROOT.parent / "ST-public")))
PY = Path(sys.executable)
GIT = os.environ.get("ST_GIT", r"C:\Program Files\Git\cmd\git.exe")
BASE = os.environ.get("ST_BASE", "http://127.0.0.1:8300")
TOKEN_WARN_DAYS = 3

STATE = ROOT / "data" / "logs"
STATE.mkdir(parents=True, exist_ok=True)
stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
LOGFILE = STATE / f"daily_sync_{stamp}.log"

NOTIFY = True
status: dict = {}


def log(msg: str) -> None:
    line = f"[{datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    with open(LOGFILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def alert(title: str, body: str, level: str = "warn") -> None:
    rec = notify.send(title, body, level, dry=not NOTIFY)
    log(f"告警[{level}] {title} → {rec.get('channels') or '仅记录'}")
    status.setdefault("alerts", []).append({"level": level, "title": title})


def run(args: list, timeout: int = 600) -> tuple[int, str]:
    log("执行：" + " ".join(str(a) for a in args))
    p = subprocess.run([str(a) for a in args], cwd=str(ROOT), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout)
    out = (p.stdout or "") + (p.stderr or "")
    for line in out.splitlines():
        if any(k in line for k in ("完成：", "已写入", "待补", "PASS", "FAIL", "跳过", "镜像已生成",
                                   "失败", "隔离区", "TOKEN_EXPIRED")):
            log("  " + line.strip())
    if p.returncode != 0:  # 失败时把最后几行原样留在日志里，下次不用猜原因
        for line in out.strip().splitlines()[-15:]:
            log("  | " + line)
    return p.returncode, out


def save_status() -> None:
    (STATE / "last_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")


def fail(code: str, msg: str, next_action: str = "", level: str = "danger") -> int:
    log(msg)
    status.update({"ok": False, "error": code, "finished": datetime.now().isoformat(timespec="seconds")})
    if next_action:
        status["next_action"] = next_action
    save_status()
    body = msg + (f"\n下一步：{next_action}" if next_action else "") + f"\n日志：{LOGFILE.name}"
    alert(f"每日同步失败（{code}）", body, level)
    return 1


def get_json(path: str, timeout: int = 120):
    with urllib.request.urlopen(f"{BASE}{path}", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def service_up() -> bool:
    try:
        with urllib.request.urlopen(f"{BASE}/api/metrics", timeout=90) as r:
            return r.status == 200
    except Exception:
        return False


def _server_is_stale() -> bool:
    """服务进程比 app/*.py 旧 → 跑的是旧代码（2026-11-20 就因此把旧算法导进了快照）。"""
    try:
        up = float(get_json("/api/health", 30).get("uptime_sec") or 0)
    except Exception:
        return False
    started = time.time() - up
    newest = max(p.stat().st_mtime for p in (ROOT / "app").glob("*.py"))
    return newest > started + 1


def _stop_listener() -> None:
    if sys.platform != "win32":
        return
    ps = ("Get-NetTCPConnection -LocalPort 8300 -State Listen -ErrorAction SilentlyContinue | "
          "Select-Object -Expand OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force }")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    time.sleep(3)


LOG_ROTATE_BYTES = 2 * 1024 * 1024
FUTU_KEEP_DAYS = 30
SYNC_LOG_KEEP_DAYS = 60


def rotate_server_logs() -> None:
    """server.*.log 超过 2 MB 就滚动成 .1/.2/.3（最多留 3 份）。"""
    for name in ("server.out.log", "server.err.log"):
        p = STATE / name
        try:
            if not p.exists() or p.stat().st_size < LOG_ROTATE_BYTES:
                continue
            for i in (3, 2, 1):
                src = STATE / f"{name}.{i}"
                if i == 3 and src.exists():
                    src.unlink()
                elif src.exists():
                    src.rename(STATE / f"{name}.{i + 1}")
            p.rename(STATE / f"{name}.1")
            log(f"日志滚动：{name} → {name}.1")
        except OSError as e:
            log(f"日志滚动跳过 {name}：{e}")


def housekeeping() -> None:
    """富途时间戳快照留最近 30 天 + 每月第一份；同步日志留 60 天。只动本机文件（都不进 Git）。"""
    removed = 0
    snaps = sorted((ROOT / "data" / "futu_api").glob("futu_api_*.json"))
    cutoff = (datetime.now() - timedelta(days=FUTU_KEEP_DAYS)).strftime("%Y%m%d")
    first_of_month = {}
    for p in snaps:
        first_of_month.setdefault(p.name[9:15], p)          # futu_api_YYYYMMDD-… → YYYYMM
    for p in snaps:
        day = p.name[9:17]
        if day < cutoff and first_of_month.get(p.name[9:15]) != p:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    lcut = (datetime.now() - timedelta(days=SYNC_LOG_KEEP_DAYS)).strftime("%Y%m%d")
    for p in STATE.glob("daily_sync_*.log"):
        if p.name[11:19] < lcut:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
    if removed:
        log(f"清理本机旧快照/日志 {removed} 个")


def ensure_service() -> bool:
    if service_up():
        if not _server_is_stale():
            log("8300 服务已在跑（代码为最新）")
            return True
        log("8300 服务启动早于 app/ 最近一次改动，重启以加载新代码")
        _stop_listener()
    else:
        log("8300 未监听，用当前源码启动")
    rotate_server_logs()          # 只有服务不在跑时文件才没被占用，Windows 下这时才能改名
    subprocess.Popen([str(PY), "-X", "utf8", "server.py"], cwd=str(ROOT),
                     stdout=open(STATE / "server.out.log", "a", encoding="utf-8"),
                     stderr=open(STATE / "server.err.log", "a", encoding="utf-8"),
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(30):
        time.sleep(3)
        if service_up():
            log("服务已就绪")
            return True
    log("服务 90 秒内没有起来")
    return False


def check_token() -> None:
    tk = syncstatus.token_info()
    if not tk.get("found"):
        log("未找到 secrets/futu_token.json，跳过授权有效期检查")
        return
    if tk.get("days_left") is None:
        log(f"授权有效期读取失败：{tk.get('error')}")
        return
    left = tk["days_left"]
    status["token_days_left"] = left
    log(f"富途授权签发于 {tk['issued_at']}，到期 {tk['expires_at']}，剩余 {left:.1f} 天"
        + ("" if tk.get("exact") else "（旧 token 无签发时间，按最近一次取得时间估算）"))
    if left <= TOKEN_WARN_DAYS:
        alert("富途授权即将到期",
              f"refresh_token 将在 {tk['expires_at']} 失效（剩 {left:.1f} 天）。\n"
              "请在电脑上运行：.venv\\Scripts\\python.exe -X utf8 tools\\futu_auth.py",
              "danger" if left <= 1 else "warn")


def discipline_check() -> dict | None:
    """缓冲带 + 只推变坏（app/alertpolicy.py）。返回体检结果供每周汇总使用。"""
    try:
        d = get_json("/api/discipline", 180)
    except Exception as e:
        log(f"纪律体检取数失败（不阻塞发布）：{e}")
        return None
    from app import alertpolicy
    status["discipline"] = d.get("summary")
    prev = (syncstatus.last_status() or {}).get("discipline_state")
    ev = alertpolicy.evaluate(d.get("rules") or [], prev)
    status["discipline_state"] = ev["state"]
    status.pop("discipline_sig", None)
    if ev["active"]:
        log("纪律体检（生效级别）：\n  " + "\n  ".join(alertpolicy.line(r) for r in ev["active"]))
    else:
        log("纪律体检：全部通过")
    if ev["first"]:
        log("首次按新策略记录纪律状态：只建基线，不推送（持续超限会进每周汇总）")
    for r in ev["improved"]:
        log(f"  好转：{r['label']} {r['from']} → {r['to']}（进每周汇总，不单独推送）")
        status.setdefault("discipline_improved", []).append(f"{r['label']} {r['from']}→{r['to']}")
    if ev["escalated"]:
        lvl = "danger" if any(r["to"] == "danger" for r in ev["escalated"]) else "warn"
        body = "\n".join(f"{alertpolicy.line(r)}  ← 原为 {r['from']}" for r in ev["escalated"])
        others = [r for r in ev["active"] if r["key"] not in {x["key"] for x in ev["escalated"]}]
        if others:
            body += f"\n另有 {len(others)} 项持续超限（见每周汇总）"
        alert(f"纪律变差 {len(ev['escalated'])} 项", body, lvl)
    d["_active"] = ev["active"]
    return d


def plan_audit() -> None:
    try:
        from app import plans
        res = plans.audit()
    except Exception as e:
        log(f"计划核对失败（不阻塞）：{e}")
        return
    un = res["new_unplanned"]
    status["plan_audit"] = {"new": len(res["new"]), "unplanned": len(un), "since": res["since"]}
    # 不再单独推「计划外成交」：自动复盘（/api/reviews/run）逐笔标记，进每周汇总
    log(f"计划核对：新成交 {len(res['new'])} 笔，计划外 {len(un)} 笔（追踪起点 {res['since']}）")


def post_json(path: str, timeout: int = 600):
    req = urllib.request.Request(f"{BASE}{path}", data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def suspension_scan() -> None:
    try:
        res = post_json("/api/suspensions/scan", 300)
    except Exception as e:
        log(f"停牌扫描失败（不阻塞）：{e}")
        return
    act = res.get("active") or []
    status["suspended"] = [a["symbol"] for a in act]
    log(f"停牌扫描：在停 {len(act)} 只（{'、'.join(a['symbol'] for a in act) or '无'}），"
        f"新增 {len(res.get('added') or [])}，解除 {len(res.get('cleared') or [])}")
    for a in res.get("added") or []:
        alert(f"{a['symbol']} 疑似停牌", f"{a['note']}\n已从可交易权益与纪律敞口中剔除；确认后可在本机标记为手动停牌并写明公告。", "warn")
    for s in res.get("cleared") or []:
        alert(f"{s} 价格恢复跳动", "自动识别的停牌标记已解除。", "info")


def review_run() -> None:
    try:
        res = post_json("/api/reviews/run", 900)
    except Exception as e:
        log(f"自动复盘失败（不阻塞）：{e}")
        return
    status["reviews"] = {"new": res.get("new"), "total": res.get("reviewed_total")}
    log(f"自动复盘：新增 {res.get('new')} 笔（累计 {res.get('reviewed_total')}）" + (f"；{res['note']}" if res.get("note") else ""))


def weekly_digest(disc: dict | None) -> None:
    """周一第一次成功同步（或距上次汇总 ≥7 天）推一次：持续超限、好转、复盘、停牌、授权。"""
    prev = syncstatus.last_status() or {}
    last = prev.get("last_digest_at")
    now = datetime.now()
    week = (prev.get("discipline_improved_week") or []) + (status.get("discipline_improved") or [])
    status["discipline_improved_week"] = week[-20:]
    if last and last[:10] == now.strftime("%Y-%m-%d"):
        due = False
    elif now.weekday() == 0:
        due = True
    elif last:
        try:
            due = (now - datetime.fromisoformat(last[:19])).days >= 7
        except ValueError:
            due = True
    else:
        due = False
    if not due:
        status["last_digest_at"] = last
        return
    from app import alertpolicy
    act = (disc or {}).get("_active") or []
    parts = ["【纪律】" + ("全部通过" if not act else f"{len(act)} 项超限\n" + "\n".join(alertpolicy.line(r) for r in act))]
    if week:
        parts.append("【本周好转】" + "；".join(week))
    try:
        rv = get_json("/api/reviews", 180).get("week") or {}
        if rv.get("trades"):
            parts.append("【复盘】" + rv.get("text", ""))
    except Exception as e:
        log(f"取复盘汇总失败：{e}")
    if status.get("suspended"):
        parts.append("【停牌】" + "、".join(status["suspended"]) + "（不计可交易权益）")
    if status.get("token_days_left") is not None:
        parts.append(f"【富途授权】剩 {status['token_days_left']:.1f} 天")
    alert("每周汇总", "\n\n".join(parts), "info")
    status["last_digest_at"] = now.isoformat(timespec="seconds")
    status["discipline_improved_week"] = []


def data_pack() -> bool:
    """收尾四件套：WAL 落盘 → 表快照 → manifest → 校验。任何一步不过就不提交。"""
    try:
        c = sqlite3.connect(ROOT / "data" / "st.db")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.close()
    except Exception as e:
        log(f"WAL checkpoint 失败：{e}")
        return False
    for script in ("export_data_pack.py", "manifest_data.py", "verify_data.py"):
        rc, out = run([PY, "-X", "utf8", f"tools/{script}"], 300)
        if rc != 0:
            return False
    # 口径不变量测试（纯本地、几秒钟）：改坏了就不提交
    rc, out = run([PY, "-X", "utf8", "-m", "unittest", "discover", "-s", "tests"], 300)
    tail = (out.strip().splitlines() or [""])[-1]
    log(f"  不变量测试：{tail}")
    return rc == 0


def main() -> int:
    global NOTIFY, status
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--since", default=os.environ.get("ST_SYNC_SINCE", "2024-08-01"))
    args = ap.parse_args()
    NOTIFY = not args.no_notify and not args.dry_run

    prev = syncstatus.last_status() or {}
    status = {"started": datetime.now().isoformat(timespec="seconds"), "ok": False,
              "last_ok_at": prev.get("last_ok_at") or (prev.get("finished") if prev.get("ok") else None)}
    # 跨天保留的状态：纪律生效级别（缓冲带要用）、上次周汇总时间、本周好转记录
    for k in ("discipline_state", "last_digest_at", "discipline_improved_week"):
        if prev.get(k) is not None:
            status[k] = prev[k]
    log(f"开始每日同步{'（dry-run）' if args.dry_run else ''}")

    # 0. 授权有效期
    check_token()

    # 1. 拉取
    rc, out = run([PY, "-X", "utf8", "tools/futu_collect.py", "--since", args.since], 600)   # 多了逐笔成交分页，留足时间
    if rc == 3 or "TOKEN_EXPIRED" in out:
        return fail("token_expired", "富途 refresh_token 已失效，今天没有拉到数据，也没有发布。",
                    "在电脑上运行 .venv\\Scripts\\python.exe -X utf8 tools\\futu_auth.py 重新授权，再手动跑一次本脚本")
    if rc != 0:
        return fail("collect_failed", "富途接口采集失败（网络或接口异常），本次不动数据、不发布。",
                    "先跑 tools/futu_collect.py --check 看具体报错")

    # 2. 入账（认不出的流水进隔离区，不阻塞）
    rc, out = run([PY, "-X", "utf8", "tools/update_from_api.py"] + (["--dry-run"] if args.dry_run else []), 180)
    if rc != 0:
        return fail("merge_failed", "流水/持仓入账脚本报错，已停止（数据库未发布）。",
                    "看日志末尾的报错行；修复后手动重跑")
    m = re.search(r"隔离区：新增 (\d+) 行，未处理合计 (\d+) 行", out)
    if m:
        status["pending_flows"] = int(m.group(2))
        if int(m.group(1)) and not args.dry_run:
            alert(f"有 {m.group(1)} 行券商流水类型未识别",
                  f"已放进隔离区（cash_flows_pending，未处理合计 {m.group(2)} 行），其余流水照常入账。\n"
                  "确认类型后把它加进 tools/update_from_api.py 的 TYPE_MAP，再重跑同步即可自动补记。", "warn")
    if args.dry_run:
        log("dry-run 结束，未写库、未发布")
        return 0

    # 3. 计划 vs 实际
    plan_audit()

    # 4-5. 服务 + 停牌扫描 + 自动复盘 + 纪律
    if not ensure_service():
        return fail("server_down", "本机 8300 服务起不来，无法导出静态站。", "看 data/logs/server.err.log")
    suspension_scan()
    review_run()
    disc = discipline_check()

    # 6. 导出（先把「本次成功」写进状态，快照里的状态灯才是新的；后面任何一步失败都会覆盖它）
    status.update({"ok": True, "last_ok_at": datetime.now().isoformat(timespec="seconds"), "phase": "exporting"})
    save_status()
    rc, out = run([PY, "-X", "utf8", "tools/export_static.py", "--universe-limit", "65"], 900)
    if rc != 0 or "失败 0 个" not in out:
        status["last_ok_at"] = (prev.get("last_ok_at") or None)
        return fail("export_failed", "静态站导出不完整，未发布。", "看日志里 fail 开头的接口")
    run([PY, "-X", "utf8", "tools/gen_numbers.py"], 120)   # NUMBERS.md：文档里「当前数字」的唯一出处

    # 7. 脱敏
    rc, out = run([PY, "-X", "utf8", "tools/redact_audit.py"], 300)
    if rc != 0 or "PASS" not in out:
        status["last_ok_at"] = (prev.get("last_ok_at") or None)
        return fail("redact_failed", "脱敏扫描未通过，未发布（可能有姓名/账号进了导出数据）。",
                    "跑 tools/redact_audit.py 看命中项")

    # 8. 公开镜像
    rc, _ = run([PY, "-X", "utf8", "tools/publish_public.py"], 300)
    if rc != 0:
        status["last_ok_at"] = (prev.get("last_ok_at") or None)
        return fail("publish_failed", "公开镜像生成失败，未发布。")

    # 9. 数据收尾
    if not data_pack():
        return fail("datapack_failed", "表快照 / 数据清单校验未通过，未提交。", "跑 tools/verify_data.py 看差异")

    # 10. 双仓库提交推送
    if not args.no_push:
        d = datetime.now().strftime("%Y-%m-%d %H:%M")
        for repo, msg in ((ROOT, f"sync: futu daily update {d}"),
                          (PUBLIC, f"publish: futu daily update {d}")):
            if not repo.exists():
                log(f"跳过 {repo}（不存在）")
                continue
            run([GIT, "-C", repo, "add", "-A"], 300)
            rc, out = run([GIT, "-C", repo, "commit", "-m", msg], 300)
            if "nothing to commit" in out or "无需提交" in out:
                log(f"{repo.name}：没有变化，不提交")
            rc, out = run([GIT, "-C", repo, "push"], 300)
            if rc != 0:                       # 网络偶发（12-14 就遇到过）：等 60 秒重试一次再告警
                log(f"{repo.name} 推送失败，60 秒后重试一次")
                time.sleep(60)
                rc, out = run([GIT, "-C", repo, "push"], 300)
            if rc != 0:
                return fail("push_failed", f"{repo.name} 推送失败（已重试），本地已提交但线上未更新。",
                            "检查网络 / gh auth status，然后在该仓库手动 git push")
        log("已推送到 GitHub，Pages 约 60–90 秒后生效")

    # 收尾状态
    try:
        r = get_json("/api/metrics", 180).get("recon") or {}
        from app import db  # noqa: E402
        status.update({
            "positions_snapshot": r.get("positions_snapshot"),
            "cash_broker_usd": r.get("cash_broker_usd"),
            "mv_broker": r.get("mv_broker"),
            "cash_gap": r.get("cash_gap"),
            "total_pnl_est": r.get("total_pnl_est"),
            "rows": db.one("SELECT COUNT(*) AS n FROM cash_flows WHERE account_id='futu_main'")["n"],
        })
    except Exception as e:  # 状态写失败不影响同步本身
        log(f"状态汇总失败：{e}")
    weekly_digest(disc)
    housekeeping()
    status.pop("phase", None)
    status["finished"] = datetime.now().isoformat(timespec="seconds")
    save_status()
    log(f"完成：快照 {status.get('positions_snapshot')}，现金 {status.get('cash_broker_usd')}，"
        f"市值 {status.get('mv_broker')}，现金差 {status.get('cash_gap')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
