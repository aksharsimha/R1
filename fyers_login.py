"""
FYERS Login
===========
One-time (or daily, without a PIN configured) login that gives QUEST today's
FYERS access token.

Usage:
    python fyers_login.py

Opens the FYERS login page in your browser. After you log in, FYERS redirects
to the redirect_uri in secrets.toml (http://127.0.0.1:8501/). This script
listens there for a moment to catch the auth code, exchanges it for tokens and
saves them to .streamlit/fyers_token.json. If Streamlit is already using that
port, stop it first, or paste the full address-bar URL when asked.

Built for QUEST.
"""

from __future__ import annotations

import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import fyers_feed

LOGIN_TIMEOUT = 300  # seconds to wait for the browser redirect

_DONE_PAGE = (
    "<html><body style='font-family:sans-serif;background:#111;color:#eee;"
    "text-align:center;padding-top:80px'><h2>FYERS login received</h2>"
    "<p>You can close this tab and go back to the terminal.</p></body></html>"
)


def _extract(url_or_query: str) -> dict:
    query = urlparse(url_or_query).query or url_or_query.lstrip("?")
    return {k: v[0] for k, v in parse_qs(query).items()}


def _wait_for_redirect(host: str, port: int, path: str) -> dict | None:
    """Serve one request on the redirect URI and return its query params."""
    result: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if urlparse(self.path).path.rstrip("/") != path.rstrip("/"):
                self.send_response(404)
                self.end_headers()
                return
            result.update(_extract(self.path))
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(_DONE_PAGE.encode())

        def log_message(self, *args):
            pass

    try:
        server = HTTPServer((host, port), Handler)
    except OSError:
        return None  # port busy (probably Streamlit)
    server.timeout = 1
    deadline = threading.Event()
    timer = threading.Timer(LOGIN_TIMEOUT, deadline.set)
    timer.start()
    try:
        while not result and not deadline.is_set():
            server.handle_request()
    finally:
        timer.cancel()
        server.server_close()
    return result


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    cfg = fyers_feed.load_config()
    if cfg is None:
        print("Missing [fyers] app_id / secret_key / redirect_uri in .streamlit/secrets.toml")
        return 1
    if fyers_feed.fyersModel is None:
        print("fyers-apiv3 is not installed:  pip install fyers-apiv3")
        return 1

    state = secrets.token_urlsafe(16)
    session = fyers_feed.fyersModel.SessionModel(
        client_id=cfg["app_id"],
        secret_key=cfg["secret_key"],
        redirect_uri=cfg["redirect_uri"],
        response_type="code",
        grant_type="authorization_code",
        state=state,
    )
    login_url = session.generate_authcode()

    redirect = urlparse(cfg["redirect_uri"])
    local = redirect.hostname in ("127.0.0.1", "localhost")

    print("Opening the FYERS login page in your browser...")
    print("If it doesn't open, visit:\n  " + login_url + "\n")
    webbrowser.open(login_url)

    params = None
    if local:
        params = _wait_for_redirect(redirect.hostname, redirect.port or 80,
                                    redirect.path or "/")
        if params is None:
            print(f"Port {redirect.port} is busy (is Streamlit running?).")
    if not params:
        pasted = input("After logging in, paste the full URL from the address bar here:\n> ").strip()
        params = _extract(pasted)

    if params.get("state") and params["state"] != state:
        print("State mismatch — that redirect wasn't from this login. Try again.")
        return 1
    auth_code = params.get("auth_code")
    if not auth_code:
        print("No auth_code in the redirect. FYERS said:", params.get("message") or params)
        return 1

    session.set_token(auth_code)
    resp = session.generate_token()
    if resp.get("s") != "ok" or not resp.get("access_token"):
        print("Token exchange failed:", resp.get("message") or resp)
        return 1

    fyers_feed.save_login(resp["access_token"], resp.get("refresh_token"))
    print("Logged in. Token saved to .streamlit/fyers_token.json (valid until 6:30 AM IST tomorrow).")
    if not cfg.get("pin"):
        print("Tip: add  pin = \"....\"  under [fyers] in secrets.toml to auto-renew for 15 days.")

    q = fyers_feed.get_quote("RELIANCE.NS")
    if q:
        print(f"Test quote: RELIANCE ₹{q['ltp']} (prev close {q['prev_close']})")
    else:
        print("Logged in, but the test quote failed — check the app has Market Data permission.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
