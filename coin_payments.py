"""Quest Coin top-ups through Razorpay.

Coins are added only when Razorpay itself says a payment link was paid, by this user, and only once per link.
Nothing in the browser's address is trusted: it only tells us which link to ask Razorpay about.

Keys are never written in the code. Set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET in the environment, or in
.streamlit/secrets.toml:

    [razorpay]
    key_id = "..."
    key_secret = "..."
"""
import os
import re
from urllib.parse import urlsplit

import streamlit as st
from firebase_admin import firestore
from google.api_core.exceptions import AlreadyExists

import edu_db
import firebase_db

try:
    import razorpay
except ImportError:
    razorpay = None

COINS_PER_RUPEE = 10
_LINK_ID = re.compile(r"plink_[A-Za-z0-9]{6,40}")


class PaymentError(Exception):
    """The payment can't be credited. `retry` is True when asking again later may work."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


def _keys():
    key_id, secret = os.environ.get("RAZORPAY_KEY_ID"), os.environ.get("RAZORPAY_KEY_SECRET")
    if not (key_id and secret):
        try:
            section = st.secrets["razorpay"]
            key_id, secret = section["key_id"], section["key_secret"]
        except Exception:                       # no secrets file, or no [razorpay] part in it
            return None
    return key_id, secret


def is_ready() -> bool:
    return razorpay is not None and _keys() is not None


def is_test_mode() -> bool:
    keys = _keys()
    return bool(keys) and keys[0].startswith("rzp_test_")


def _client():
    if not is_ready():
        raise PaymentError("Coin top-ups are not set up yet.")
    return razorpay.Client(auth=_keys())


def _return_address(workspace: str) -> str:
    """The Shop page of the site the user is on now."""
    try:
        here = urlsplit(st.context.url or "")
    except Exception:
        here = urlsplit("")
    site = f"{here.scheme}://{here.netloc}" if here.scheme and here.netloc else "http://localhost:8501"
    return f"{site}/?workspace={'professional' if workspace == 'professional' else 'education'}&page=Shop"


def create_link(username: str, amount_inr: int, user_info: dict, workspace: str) -> str:
    """A Razorpay checkout address for this user and amount."""
    if not username:
        raise PaymentError("Please sign in first.")
    link = _client().payment_link.create({
        "amount": int(amount_inr) * 100,        # paise
        "currency": "INR",
        "accept_partial": False,
        "description": f"Top-Up QUEST Coins (₹{int(amount_inr)})",
        "customer": {
            "name": user_info.get("display_name", "QUEST user"),
            "email": user_info.get("email", "test@example.com"),
            "contact": "9876543210",
        },
        "notify": {"sms": False, "email": False},
        "reminder_enable": False,
        "notes": {"quest_user": username},      # who gets the coins; checked again when it is paid
        "callback_url": _return_address(workspace),
        "callback_method": "get",
    }, timeout=15)
    return link.get("short_url", "")


def credit(username: str, link_id: str) -> int:
    """Add the coins for a paid link. Returns how many, or 0 if this link was already credited."""
    if not username or not _LINK_ID.fullmatch(link_id or ""):
        raise PaymentError("That is not a valid payment.")
    client = _client()
    try:
        link = client.payment_link.fetch(link_id, timeout=15)
    except Exception as exc:
        raise PaymentError("Could not reach Razorpay to check this payment. Reload the page to try again.", retry=True) from exc

    if link.get("id") != link_id or (link.get("notes") or {}).get("quest_user") != username:
        raise PaymentError("This payment does not belong to your account.")
    paid = int(link.get("amount_paid") or 0)
    if link.get("status") != "paid" or link.get("currency") != "INR" or paid <= 0 or paid < int(link.get("amount") or 0):
        raise PaymentError("Razorpay has not confirmed this payment yet. If you paid, reload the page in a minute.", retry=True)

    coins = paid * COINS_PER_RUPEE // 100
    try:
        db = firebase_db.get_db()
        user = db.collection("users").document(username)
        # An older account can have its balance only on the profile; add to that instead of starting from 0.
        old_balance = 0 if "quest_coins" in firebase_db.get_edu_progress(username) else firebase_db.get_user_quest_coins(username)
        # One step: the receipt and the coins are saved together or not at all, and create() refuses a
        # receipt that exists, so the same payment can never be credited twice.
        batch = db.batch()
        batch.create(db.collection("coin_payments").document(link_id), {
            "username": username, "amount_paise": paid, "coins": coins, "credited_at": firestore.SERVER_TIMESTAMP,
        })
        batch.set(user.collection("data").document("edu_progress"), {"quest_coins": firestore.Increment(old_balance + coins)}, merge=True)
        batch.commit()
    except AlreadyExists:
        return 0
    except Exception as exc:
        raise PaymentError("Your payment is safe, but the coins could not be saved. Reload the page to try again.", retry=True) from exc

    _copy_balance(username)
    return coins


def _copy_balance(username: str) -> None:
    """Bring the profile and the local file in line with the balance that was just saved."""
    try:
        balance = int(firebase_db.get_edu_progress(username)["quest_coins"])
        progress = edu_db.load_progress()
        progress["quest_coins"] = balance
        edu_db.save_progress(progress)
        firebase_db.get_db().collection("users").document(username).set({"quest_coins": balance}, merge=True)
        firebase_db.forget_profiles()
    except Exception as exc:
        print(f"[coin_payments] Coins are saved, but a copy of the balance was not updated: {exc}")
