"""Email an alert for each trade TOM makes. A separate program: it only READS TOM's account file, so TOM's code, rules
and the live test are untouched, and if this fails TOM never notices. Runs once a minute from tom-trade-alert.timer.

  trade_alert.py           send an email for every trade not yet reported (the first run only marks old trades as seen)
  trade_alert.py --test    send one test email
  trade_alert.py --preview print the email for the latest trade; sends nothing
Settings (from /etc/tom_alert.env, root-only): ALERT_GMAIL, ALERT_APP_PASSWORD. Mail goes from that Gmail to itself.
"""
import json
import os
import smtplib
import ssl
import sys
import time
from datetime import datetime
from email.message import EmailMessage

ACCOUNT = os.path.expanduser("~/tom/tom_data/users/tom/virtual_trading.json")
STATE = os.path.expanduser("~/tom_alerts/state.json")
LOGIN_PAUSE = 30 * 60          # after a refused login, wait: hammering Gmail every minute could lock the account


def trades(path):
    with open(path, encoding="utf-8") as fh:
        return [t for t in json.load(fh).get("transactions", []) if t.get("type") in ("BUY", "SELL")]


def key(t):
    return "|".join(str(t.get(k)) for k in ("timestamp", "type", "symbol", "quantity", "price"))


def compose(t):
    """(subject, body) with the stock, side, quantity, price and time."""
    side = "BOUGHT" if t["type"] == "BUY" else "SOLD"
    when = datetime.fromisoformat(t["timestamp"]).strftime("%d %b %Y, %H:%M:%S IST")
    qty, price = f"{float(t['quantity']):g}", f"₹{float(t['price']):,.2f}"
    return (f"TOM {side} {qty} {t['symbol']} at {price}",
            f"Stock:     {t['symbol']}\nAction:    {t['type']}\nQuantity:  {qty}\nPrice:     {price}\nTime:      {when}\n\n"
            "Paper trade with virtual money.\n")


def send(subject, body):
    me = os.environ["ALERT_GMAIL"]
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = me, me, subject
    m.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20, context=ssl.create_default_context()) as s:
        s.login(me, os.environ["ALERT_APP_PASSWORD"])
        s.send_message(m)


def save(state, path):
    with open(path + ".new", "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    os.replace(path + ".new", path)


def run(account=ACCOUNT, state_path=STATE, sender=send, now=time.time):
    """Send what is new. Each trade is marked right after its own email, so a failure is retried and nothing is lost."""
    try:
        ts = trades(account)
    except (OSError, ValueError):
        return "TOM's account could not be read this minute; trying again next minute"
    if not os.path.exists(state_path):
        save({"seen": [key(t) for t in ts]}, state_path)
        return f"first run: {len(ts)} earlier trades marked as seen, no emails"
    with open(state_path, encoding="utf-8") as fh:
        state = json.load(fh)
    if now() < state.get("pause_until", 0):
        return "paused after a refused Gmail login"
    seen, sent = set(state["seen"]), 0
    for t in ts:
        if key(t) in seen:
            continue
        try:
            sender(*compose(t))
        except smtplib.SMTPAuthenticationError:
            state["pause_until"] = now() + LOGIN_PAUSE
            save(state, state_path)
            return f"Gmail refused the login; {sent} sent, trying again in 30 minutes"
        except (OSError, smtplib.SMTPException) as exc:
            return f"email failed ({type(exc).__name__}); {sent} sent, the rest next minute"
        seen.add(key(t)); state["seen"].append(key(t)); sent += 1
        save(state, state_path)
    return f"{sent} alert(s) sent" if sent else ""


def main(argv):
    if argv[:1] == ["--preview"]:
        print("Subject: %s\n\n%s" % compose(trades(ACCOUNT)[-1]))
        return 0
    if not (os.environ.get("ALERT_GMAIL") and os.environ.get("ALERT_APP_PASSWORD")):
        print("not set up: no Gmail settings")
        return 1
    if argv[:1] == ["--test"]:
        try:
            send("TOM trade alerts: test", "It works. You will get one email for each trade TOM makes.\n\nPaper trades with virtual money.\n")
        except (OSError, smtplib.SMTPException) as exc:
            print("TEST FAILED:", type(exc).__name__, "- check the Gmail address and the app password")
            return 1
        print("test email sent")
        return 0
    msg = run()
    if msg:
        print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
