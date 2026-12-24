"""Tests for the headless FYERS daily-login (TOTP + PIN). No network, no real creds."""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fyers_daily_login as fdl


# RFC 6238 Appendix B secret: base32 of "12345678901234567890" (SHA-1, 6 digits, 30s step).
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


class TotpTests(unittest.TestCase):
    def test_rfc6238_vectors(self):
        # 8-digit RFC values 94287082 / 89005924 -> last 6 digits.
        self.assertEqual(fdl.totp_now(RFC_SECRET, at=59), "287082")
        self.assertEqual(fdl.totp_now(RFC_SECRET, at=1234567890), "005924")

    def test_handles_spaces_and_lowercase(self):
        spaced = "gezd gnbv gy3t qojq gezd gnbv gy3t qojq"
        self.assertEqual(fdl.totp_now(spaced, at=59), "287082")


class _FakeResp:
    def __init__(self, body):
        self._body, self.status_code, self.text = body, 200, "ok"

    def json(self):
        return self._body


class _FakeSession:
    """Scripts a reply per endpoint; records the Authorization header set before /token."""
    def __init__(self):
        self.headers = {}
        self.calls = []

    def post(self, url, json=None, timeout=None):
        self.calls.append(url)
        if url.endswith("/send_login_otp"):
            return _FakeResp({"request_key": "rk1"})
        if url.endswith("/verify_otp"):
            return _FakeResp({"request_key": "rk2"})
        if url.endswith("/verify_pin"):
            return _FakeResp({"data": {"access_token": "PORTAL"}})
        if url.endswith("/token"):
            assert self.headers.get("authorization") == "Bearer PORTAL"
            return _FakeResp({"Url": "https://127.0.0.1/?auth_code=AC123&state=None"})
        raise AssertionError("unexpected url " + url)


class _FakeSessionModel:
    def __init__(self, **kw):
        self.kw = kw
        self.code = None

    def set_token(self, code):
        self.code = code

    def generate_token(self):
        assert self.code == "AC123"
        return {"s": "ok", "access_token": "ACCESS_TOKEN", "refresh_token": "REFRESH"}


class LoginFlowTests(unittest.TestCase):
    def test_headless_login_mints_and_saves_a_token(self):
        cfg = {"app_id": "ABCD1234-100", "secret_key": "sk", "redirect_uri": "https://127.0.0.1/",
               "client_id": "XK0001", "pin": "1234", "totp_secret": RFC_SECRET}
        saved = {}
        with mock.patch.object(fdl.fyers_feed, "load_config", lambda: cfg), \
             mock.patch.object(fdl.fyers_feed, "fyersModel",
                               types.SimpleNamespace(SessionModel=_FakeSessionModel)), \
             mock.patch.object(fdl.fyers_feed, "save_login",
                               lambda a, r=None: saved.update(access=a, refresh=r)), \
             mock.patch.object(fdl.requests, "Session", _FakeSession):
            token = fdl.login()
        self.assertEqual(token, "ACCESS_TOKEN")
        self.assertEqual(saved, {"access": "ACCESS_TOKEN", "refresh": "REFRESH"})

    def test_missing_credentials_raises_a_clear_error(self):
        with mock.patch.object(fdl.fyers_feed, "load_config", lambda: {"app_id": "A-100"}):
            with self.assertRaises(RuntimeError) as cm:
                fdl.login()
        self.assertIn("FYERS_TOTP_SECRET", str(cm.exception))

    def test_a_bad_pin_is_not_retried(self):
        # verify_pin fails -> exactly one /verify_pin call, no loop (never lock the account).
        cfg = {"app_id": "A-100", "secret_key": "sk", "redirect_uri": "https://127.0.0.1/",
               "client_id": "XK0001", "pin": "9999", "totp_secret": RFC_SECRET}

        class PinFails(_FakeSession):
            def post(self, url, json=None, timeout=None):
                if url.endswith("/verify_pin"):
                    self.calls.append(url)
                    return _FakeResp({"s": "error", "message": "invalid pin"})
                return super().post(url, json=json, timeout=timeout)

        sess = PinFails()
        with mock.patch.object(fdl.fyers_feed, "load_config", lambda: cfg), \
             mock.patch.object(fdl.requests, "Session", lambda: sess):
            with self.assertRaises(RuntimeError) as cm:
                fdl.login()
        self.assertIn("PIN not retried", str(cm.exception))
        self.assertEqual(sum(1 for u in sess.calls if u.endswith("/verify_pin")), 1)


if __name__ == "__main__":
    unittest.main()
