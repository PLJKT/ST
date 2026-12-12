# -*- coding: utf-8 -*-
"""富途 OpenAPI 一次性授权（OAuth 2.1 + PKCE，只读 trade:read）。

refresh_token 到期后跑这个：浏览器会打开富途授权页，登录并确认后
自动收到回调、换 token、写回 <仓库上级>/secrets/futu_token.json。

用法：
    python -X utf8 tools/futu_auth.py
    python -X utf8 tools/futu_auth.py --scope "quote:read trade:read accid:..."
"""
import argparse
import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRETS = os.environ.get("FUTU_SECRETS") or os.path.join(os.path.dirname(ROOT), "secrets")
TOKEN_FILE = os.path.join(SECRETS, "futu_token.json")

AUTH_URL = "https://webapi.futunn.com/oauth2/authorize/confirm"
TOKEN_URL = "https://webapi.futunn.com/oauth2/token"
REDIRECT = "http://localhost:60355/callback"
DEFAULT_SCOPE = ("quote:read quote:write trade:read "
                 "accid:281756473416084369 accid:281756481048871114")

_code = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if "code" in q:
            _code["code"] = q["code"][0]
            _code["state"] = (q.get("state") or [""])[0]
            body = "<h2>授权完成，可以关掉这个页面了。</h2><p>回到终端继续。</p>"
        else:
            body = f"<h2>没有拿到 code</h2><pre>{self.path}</pre>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, *a):
        pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", default=os.environ.get("FUTU_SCOPE", DEFAULT_SCOPE))
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--timeout", type=int, default=600)
    args = ap.parse_args()

    tok = json.load(open(TOKEN_FILE, encoding="utf-8")) if os.path.exists(TOKEN_FILE) else {}
    client_id = tok.get("client_id") or "3be216b3-790d-4062-8191-021289705dc5"

    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(16)

    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
        "scope": args.scope, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })

    srv = HTTPServer(("127.0.0.1", 60355), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("回调已监听 http://localhost:60355/callback")
    print("授权链接（若浏览器没自动打开，手动粘到浏览器）：\n" + url + "\n", flush=True)
    if not args.no_browser:
        webbrowser.open(url)

    t0 = time.time()
    while "code" not in _code and time.time() - t0 < args.timeout:
        time.sleep(1)
    srv.shutdown()
    if "code" not in _code:
        print("等了 %d 秒没收到回调，授权未完成。" % args.timeout)
        return 1
    if _code.get("state") and _code["state"] != state:
        print("state 不匹配，出于安全放弃。")
        return 1

    form = urllib.parse.urlencode({
        "grant_type": "authorization_code", "code": _code["code"],
        "client_id": client_id, "redirect_uri": REDIRECT, "code_verifier": verifier,
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=form, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as r:
        new = json.loads(r.read().decode())

    tok.update({
        "client_id": client_id,
        "access_token": new["access_token"],
        "refresh_token": new.get("refresh_token"),
        "scope": new.get("scope", args.scope),
        "token_type": new.get("token_type", "Bearer"),
        "expires_in": new.get("expires_in", 7200),
        "obtained_at": int(time.time()),
        # refresh_token 的签发时间：只在浏览器授权时写，采集器刷新 access_token 不会动它
        "refresh_issued_at": int(time.time()),
    })
    os.makedirs(SECRETS, exist_ok=True)
    json.dump(tok, open(TOKEN_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("token 已保存到", TOKEN_FILE)
    print("scope:", tok["scope"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())