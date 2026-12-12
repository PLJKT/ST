# -*- coding: utf-8 -*-
"""数据新鲜度与同步健康：给首页「状态灯」和每日同步共用。

只输出状态，不输出任何凭据内容（token 只读签发时间，算剩余天数）。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from . import db

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "data" / "logs" / "last_status.json"
SECRETS = Path(os.environ.get("FUTU_SECRETS") or (ROOT.parent / "secrets"))
REFRESH_TTL_DAYS = 14          # 富途 refresh_token 绝对寿命
STALE_HOURS = 36               # 超过这么久没成功同步就算「数据过期」


def token_info() -> dict:
    for p in (SECRETS / "futu_token.json", ROOT / "secrets" / "futu_token.json"):
        if p.exists():
            try:
                t = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return {"found": True, "error": "unreadable"}
            issued = t.get("refresh_issued_at")
            exact = bool(issued)
            issued = issued or t.get("obtained_at")
            if not issued:
                return {"found": True, "error": "no_timestamp"}
            got = datetime.fromtimestamp(float(issued))
            exp = got + timedelta(days=REFRESH_TTL_DAYS)
            left = (exp - datetime.now()).total_seconds() / 86400
            return {"found": True, "issued_at": got.isoformat(timespec="minutes"),
                    "expires_at": exp.isoformat(timespec="minutes"),
                    "days_left": round(left, 1), "exact": exact}
    return {"found": False}


def last_status() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def status() -> dict:
    st = last_status()
    try:
        pending = (db.one("SELECT COUNT(*) AS n FROM cash_flows_pending WHERE resolved=0") or {}).get("n", 0)
    except Exception:
        pending = None
    last_ok = st.get("last_ok_at") or (st.get("finished") if st.get("ok") else None)
    age_h = None
    if last_ok:
        try:
            age_h = round((datetime.now() - datetime.fromisoformat(last_ok[:19])).total_seconds() / 3600, 1)
        except ValueError:
            pass
    tk = token_info()
    lights = []
    if st and not st.get("ok"):
        lights.append({"level": "danger", "text": f"最近一次同步失败：{st.get('error') or '未知'}"
                       + (f"；{st['next_action']}" if st.get("next_action") else "")})
    if age_h is not None and age_h > STALE_HOURS:
        lights.append({"level": "danger", "text": f"数据已 {age_h / 24:.1f} 天没有成功同步"})
    if tk.get("days_left") is not None and tk["days_left"] <= 3:
        lights.append({"level": "danger" if tk["days_left"] <= 1 else "warn",
                       "text": f"富途授权 {tk['days_left']:.1f} 天后到期（{tk['expires_at'][:10]}），需跑 tools/futu_auth.py"})
    if pending:
        lights.append({"level": "warn", "text": f"隔离区有 {pending} 行券商流水待确认类型"})
    return {"last": {k: st.get(k) for k in ("ok", "started", "finished", "error", "next_action",
                                             "positions_snapshot", "last_ok_at")},
            "age_hours": age_h, "token": {k: tk.get(k) for k in ("found", "expires_at", "days_left", "exact")},
            "pending_flows": pending, "lights": lights,
            "as_of": datetime.now().isoformat(timespec="seconds")}
