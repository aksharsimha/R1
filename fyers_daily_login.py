"""Headless daily FYERS login (TOTP + PIN) -> today's access token.

Why this exists
---------------
FYERS access tokens die at 6:30 AM IST. The old 15-day *refresh token* that used to
auto-renew them has been **disabled by FYERS to comply with SEBI** (the refresh API now
returns error -16). So the only way to get a token is a fresh daily login. This script
does that login without a browser, using a TOTP 2FA seed + the trading PIN, so a systemd
timer can run it every trading morning before the market session.

It ONLY mints and saves a FYERS access token (via ``fyers_feed.save_login``). It never
touches TOM's trading logic, settings or risk limits.

Credentials come from the environment (systemd loads them from /etc/tom.env) — never
from this file:

    FYERS_CLIENT_ID     your FYERS login id (e.g. XK01234)
    FYERS_APP_ID        the API app id, full, e.g. ABCD1234-100
    FYERS_SECRET_KEY    the app secret key
    FYERS_REDIRECT_URI  the app's redirect uri
    FYERS_PIN           your trading PIN
    FYERS_TOTP_SECRET   the base32 TOTP seed from FYERS "My Account -> Enable TOTP"

Safety: the PIN is tried exactly ONCE (a wrong PIN must never lock the account); only the
TOTP step retries, and only because a code can expire at a 30s boundary. On any failure it
logs a clear reason and exits non-zero, leaving the previous token (if any) untouched.

Flow (FYERS v3 vagator login, confirmed against working community implementations):
  1. POST api-t2.fyers.in/vagator/v2/send_login_otp  {fy_id, app_id:"2"}      -> request_key
  2. POST api-t2.fyers.in/vagator/v2/verify_otp      {request_key, otp}       -> request_key
  3. POST api-t2.fyers.in/vagator/v2/verify_pin      {request_key, pin}       -> data.access_token (portal)
  4. POST api-t1.fyers.in/api/v3/token  (Bearer portal) {fyers_id, app_id, ...} -> Url?auth_code=...
  5. SessionModel(...).set_token(auth_code).generate_token()                  -> access_token
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import struct
import sys
import time
from urllib.parse import parse_qs, urlparse

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fyers_feed

log = logging.getLogger("fyers_login")

VAGATOR = "https://api-t2.fyers.in/vagator/v2"
TOKEN_URL = "https://api-t1.fyers.in/api/v3/token"   # v2 is deprecated (returns -410); v3 is current
APP_TYPE_DEFAULT = "100"
WEB_LOGIN_APP_ID = "2"          # FYERS' constant for a web-portal login (not our API app id)


def totp_now(secret: str, at: float | None = None) -> str:
    """A 6-digit RFC 6238 TOTP (30s step, SHA-1) with no third-party library.

    Keeps the main venv untouched (``pyotp`` is not installed). ``at`` overrides the
    clock for testing.
    """
    clean = secret.strip().replace(" ", "").upper()
    clean += "=" * ((8 - len(clean) % 8) % 8)          # pad to a base32 boundary
    key = base64.b32decode(clean)
    counter = int((time.time() if at is None else at) // 30)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def _post(session: requests.Session, url: str, payload: dict, label: str) -> dict:
    """POST JSON and return the parsed body, raising a clear error on a non-JSON reply."""
    resp = session.post(url, json=payload, timeout=10)
    try:
        return resp.json()
    except ValueError:
        raise RuntimeError(f"{label}: HTTP {resp.status_code}, non-JSON: {resp.text[:140]}")


def login() -> str:
    """Run the headless login and return the fresh access token, or raise RuntimeError."""
    cfg = fyers_feed.load_config() or {}
    required = ("app_id", "secret_key", "redirect_uri", "client_id", "pin", "totp_secret")
    missing = [f"FYERS_{k.upper()}" for k in required if not cfg.get(k)]
    if missing:
        raise RuntimeError("missing credentials in the environment: " + ", ".join(missing))
    if fyers_feed.fyersModel is None:
        raise RuntimeError("fyers-apiv3 is not installed")

    sess = requests.Session()

    body = _post(sess, f"{VAGATOR}/send_login_otp",
                 {"fy_id": cfg["client_id"], "app_id": WEB_LOGIN_APP_ID}, "send_login_otp")
    request_key = body.get("request_key")
    if not request_key:
        raise RuntimeError(f"send_login_otp failed: {body.get('message') or body}")

    # Only the TOTP step retries (a code can lapse at a 30s boundary); never the PIN.
    request_key_2 = None
    for attempt in range(1, 3):
        body = _post(sess, f"{VAGATOR}/verify_otp",
                     {"request_key": request_key, "otp": totp_now(cfg["totp_secret"])}, "verify_otp")
        request_key_2 = body.get("request_key")
        if request_key_2:
            break
        log.warning("verify_otp attempt %d failed: %s", attempt, body.get("message") or body)
        if attempt < 2:
            time.sleep(31)                              # wait for a fresh TOTP window
    if not request_key_2:
        raise RuntimeError("TOTP verification failed; aborting before the PIN step")

    body = _post(sess, f"{VAGATOR}/verify_pin",
                 {"request_key": request_key_2, "identity_type": "pin",
                  "identifier": str(cfg["pin"]), "recaptcha_token": ""}, "verify_pin")
    portal_token = (body.get("data") or {}).get("access_token")
    if not portal_token:
        raise RuntimeError(f"verify_pin failed (PIN not retried): {body.get('message') or body}")

    bare_app_id, _, app_type = str(cfg["app_id"]).partition("-")
    app_type = app_type or APP_TYPE_DEFAULT
    sess.headers.update({"authorization": f"Bearer {portal_token}"})
    body = _post(sess, TOKEN_URL,
                 {"fyers_id": cfg["client_id"], "app_id": bare_app_id, "redirect_uri": cfg["redirect_uri"],
                  "appType": app_type, "code_challenge": "", "state": "None", "scope": "",
                  "nonce": "", "response_type": "code", "create_cookie": True}, "token")
    url = body.get("Url") or body.get("url")
    if not url:
        raise RuntimeError(f"auth-code step failed: {body.get('message') or body}")
    auth_code = parse_qs(urlparse(url).query).get("auth_code", [None])[0]
    if not auth_code:
        raise RuntimeError("no auth_code in the redirect URL")

    session = fyers_feed.fyersModel.SessionModel(
        client_id=cfg["app_id"], secret_key=cfg["secret_key"], redirect_uri=cfg["redirect_uri"],
        response_type="code", grant_type="authorization_code")
    session.set_token(auth_code)
    resp = session.generate_token()
    access_token = resp.get("access_token")
    if resp.get("s") != "ok" or not access_token:
        raise RuntimeError(f"token exchange failed: {resp.get('message') or resp}")

    fyers_feed.save_login(access_token, resp.get("refresh_token"))
    return access_token


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        login()
    except Exception as exc:
        log.error("fyers daily login FAILED: %s", exc)
        return 1
    log.info("fyers daily login OK — fresh access token saved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
