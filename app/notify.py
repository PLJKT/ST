# -*- coding: utf-8 -*-
"""告警推送：同步失败、token 将到期、纪律超限、计划外交易。

渠道全部可选，配置放在仓库之外的 secrets/notify.json（不进任何 Git 仓库）：

    {
      "windows_toast": true,
      "telegram": {"bot_token": "123:ABC", "chat_id": "123456"},
      "email": {"smtp_host": "smtp.office365.com", "smtp_port": 587, "starttls": true,
                "user": "<发件邮箱>", "password": "<应用专用密码>", "to": "<收件邮箱>"},
      "webhook": "https://..."      # 可选：POST {"title","body","level"}
    }

没有配置文件时只做两件事：写 data/logs/alerts.jsonl，并在 Windows 上弹系统通知。
任何渠道失败都不抛异常 —— 告警不能反过来把同步搞挂。
"""
from __future__ import annotations

import json
import os
import smtplib
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from email.mime.text import MIMEText
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRETS = Path(os.environ.get("FUTU_SECRETS") or (ROOT.parent / "secrets"))
CONFIG = SECRETS / "notify.json"
ALERTS = ROOT / "data" / "logs" / "alerts.jsonl"

ICON = {"danger": "🔴", "warn": "🟠", "info": "🔵", "ok": "🟢"}


def _config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _toast(title: str, body: str) -> str:
    if sys.platform != "win32":
        return "skip(non-windows)"
    def esc(s: str) -> str:
        return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                 .replace('"', "&quot;").replace("'", "&apos;"))
    xml = (f"<toast><visual><binding template='ToastGeneric'><text>{esc(title)}</text>"
           f"<text>{esc(body[:600])}</text></binding></visual></toast>")
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] > $null;"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        f"$x.LoadXml(@'\n{xml}\n'@);"
        "$t = [Windows.UI.Notifications.ToastNotification]::new($x);"
        "$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show($t)"
    )
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       capture_output=True, text=True, timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return "ok" if p.returncode == 0 else f"fail({(p.stderr or '').strip()[:120]})"


def _telegram(cfg: dict, text: str) -> str:
    tok, chat = cfg.get("bot_token"), cfg.get("chat_id")
    if not tok or not chat:
        return "skip"
    data = urllib.parse.urlencode({"chat_id": chat, "text": text[:3900]}).encode()
    with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=data, timeout=20) as r:
        return "ok" if r.status == 200 else f"http {r.status}"


def _email(cfg: dict, title: str, body: str) -> str:
    if not cfg.get("smtp_host") or not cfg.get("to"):
        return "skip"
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = title, cfg.get("user") or cfg["to"], cfg["to"]
    port = int(cfg.get("smtp_port") or 465)
    if port == 465 and not cfg.get("starttls"):
        s = smtplib.SMTP_SSL(cfg["smtp_host"], port, timeout=30)
    else:
        s = smtplib.SMTP(cfg["smtp_host"], port, timeout=30)
        s.starttls()
    with s:
        if cfg.get("user"):
            s.login(cfg["user"], cfg.get("password") or "")
        s.send_message(msg)
    return "ok"


def _webhook(url: str, payload: dict) -> str:
    if not url:
        return "skip"
    req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        return "ok" if r.status < 300 else f"http {r.status}"


def send(title: str, body: str, level: str = "warn", dry: bool = False) -> dict:
    """发一条告警；返回各渠道结果。dry=True 只落 alerts.jsonl。"""
    head = f"{ICON.get(level, '')} ST · {title}".strip()
    rec = {"at": datetime.now().isoformat(timespec="seconds"), "level": level,
           "title": title, "body": body, "channels": {}}
    if not dry:
        cfg = _config()
        jobs = []
        if cfg.get("windows_toast", True):
            jobs.append(("toast", lambda: _toast(head, body)))
        if cfg.get("telegram"):
            jobs.append(("telegram", lambda: _telegram(cfg["telegram"], f"{head}\n{body}")))
        if cfg.get("email"):
            jobs.append(("email", lambda: _email(cfg["email"], head, body)))
        if cfg.get("webhook"):
            jobs.append(("webhook", lambda: _webhook(cfg["webhook"], {"title": head, "body": body, "level": level})))
        for name, fn in jobs:
            try:
                rec["channels"][name] = fn()
            except Exception as e:  # noqa: BLE001
                rec["channels"][name] = f"fail({type(e).__name__}: {str(e)[:120]})"
    try:
        ALERTS.parent.mkdir(parents=True, exist_ok=True)
        with open(ALERTS, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return rec


def recent(n: int = 20) -> list[dict]:
    try:
        lines = ALERTS.read_text(encoding="utf-8").splitlines()[-n:]
        return [json.loads(x) for x in reversed(lines)]
    except Exception:
        return []


if __name__ == "__main__":  # python -X utf8 -m app.notify "标题" "正文"  —— 测试各渠道
    t = sys.argv[1] if len(sys.argv) > 1 else "测试通知"
    b = sys.argv[2] if len(sys.argv) > 2 else "如果你看到这条，说明告警渠道是通的。"
    print(json.dumps(send(t, b, "info"), ensure_ascii=False, indent=1))
