"""Coins are added only for a payment Razorpay confirms, to the right user, once. Nothing here goes online."""
import os
import sys
import threading
import unittest
from unittest import mock

from google.api_core.exceptions import AlreadyExists, ServiceUnavailable
from google.cloud.firestore_v1.transforms import Increment
from streamlit.testing.v1 import AppTest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "quest_app")]

import coin_payments
import edu_db
import firebase_db

LINK = "plink_ABCdef123456"


class Store:
    """A tiny Firestore: documents by path, and batches that save all or nothing."""

    def __init__(self):
        self.docs, self.lock, self.down = {}, threading.Lock(), False

    def collection(self, name, path=""):
        return mock.Mock(document=lambda key: self.document(f"{path}{name}/{key}"))

    def document(self, path):
        ref = mock.Mock(path=path)
        ref.collection = lambda name: self.collection(name, path + "/")
        ref.get = lambda: mock.Mock(exists=path in self.docs, to_dict=lambda: dict(self.docs[path]))
        ref.set = lambda data, merge=False: self.write(path, data)
        return ref

    def write(self, path, data):
        doc = self.docs.setdefault(path, {})
        for key, value in data.items():
            doc[key] = doc.get(key, 0) + value.value if isinstance(value, Increment) else value

    def batch(self):
        steps = []

        def commit():
            with self.lock:
                if self.down:
                    raise ServiceUnavailable("down")
                if any(new and ref.path in self.docs for new, ref, _ in steps):
                    raise AlreadyExists("exists")
                for _, ref, data in steps:
                    self.write(ref.path, data)
        return mock.Mock(create=lambda ref, data: steps.append((True, ref, data)),
                         set=lambda ref, data, merge=False: steps.append((False, ref, data)), commit=commit)


class CoinPayments(unittest.TestCase):
    def setUp(self):
        self.store, self.local = Store(), {"quest_coins": 0}
        self.link = {"id": LINK, "status": "paid", "currency": "INR", "amount": 50000, "amount_paid": 50000,
                     "notes": {"quest_user": "ann"}}
        self.razorpay = mock.Mock()
        self.razorpay.payment_link.fetch.side_effect = lambda link_id, **k: dict(self.link)
        firebase_db.forget_profiles()
        for patch in (mock.patch.object(firebase_db, "get_db", lambda: self.store),
                      mock.patch.object(edu_db, "load_progress", lambda: dict(self.local)),
                      mock.patch.object(edu_db, "save_progress", lambda p: self.local.update(p)),
                      mock.patch.object(coin_payments, "_client", lambda: self.razorpay)):
            patch.start()
            self.addCleanup(patch.stop)
        self.store.docs["users/ann/data/edu_progress"] = {"quest_coins": 100}

    def coins(self, user="ann"):
        return self.store.docs.get(f"users/{user}/data/edu_progress", {}).get("quest_coins", 0)

    def refused(self, user="ann", link=LINK):
        with self.assertRaises(coin_payments.PaymentError) as caught:
            coin_payments.credit(user, link)
        self.assertEqual((self.coins(), self.coins("bob")), (100, 0))
        return caught.exception

    def test_a_real_payment_adds_the_coins_once(self):
        self.assertEqual(coin_payments.credit("ann", LINK), 5000)
        self.assertEqual(coin_payments.credit("ann", LINK), 0)
        self.assertEqual((self.coins(), self.local["quest_coins"], self.store.docs["users/ann"]["quest_coins"]), (5100,) * 3)

    def test_many_tabs_at_once_still_add_once(self):
        got = []
        tabs = [threading.Thread(target=lambda: got.append(coin_payments.credit("ann", LINK))) for _ in range(12)]
        [t.start() for t in tabs]
        [t.join() for t in tabs]
        self.assertEqual((sorted(got), self.coins()), ([0] * 11 + [5000], 5100))

    def test_unpaid_part_paid_or_foreign_currency_gets_nothing(self):
        for change in ({"status": "created", "amount_paid": 0}, {"status": "cancelled"}, {"amount_paid": 100},
                       {"status": "partially_paid"}, {"currency": "IDR"}, {"id": "plink_other0000"}):
            with self.subTest(change), mock.patch.dict(self.link, change):
                self.refused()

    def test_someone_elses_payment_gets_nothing(self):
        self.refused(user="bob")
        self.link["notes"] = []                          # how Razorpay sends "no notes"
        self.refused()

    def test_made_up_link_ids_never_reach_razorpay(self):
        for link in ("", "plink_", "pay_ABCdef123456", "plink_../../orders", LINK + "?x=1", LINK + "\n"):
            with self.subTest(link):
                self.refused(link=link)
        self.razorpay.payment_link.fetch.assert_not_called()

    def test_a_failure_can_be_tried_again_without_losing_the_payment(self):
        self.store.down = True
        self.assertTrue(self.refused().retry)
        self.store.down = False
        with mock.patch.object(self.razorpay.payment_link, "fetch", side_effect=OSError("offline")):
            self.assertTrue(self.refused().retry)
        self.assertEqual(coin_payments.credit("ann", LINK), 5000)

    def test_a_balance_kept_only_on_the_profile_is_not_lost(self):
        self.store.docs["users/ann/data/edu_progress"] = {"total_xp": 5}
        self.store.docs["users/ann"] = {"quest_coins": 700}
        coin_payments.credit("ann", LINK)
        self.assertEqual(self.coins(), 5700)

    def test_the_link_says_who_it_is_for_and_carries_no_amount_back(self):
        self.razorpay.payment_link.create.return_value = {"short_url": "https://rzp.example/x"}
        coin_payments.create_link("ann", 500, {}, "education")
        sent = self.razorpay.payment_link.create.call_args.args[0]
        self.assertEqual((sent["notes"], sent["amount"]), ({"quest_user": "ann"}, 50000))
        self.assertNotIn("success", sent["callback_url"])
        self.assertNotIn("amt", sent["callback_url"])

    def shop(self, keys=True, **address):
        def page():
            from tabs import shop
            shop.render({"username": "ann"})
        at = AppTest.from_function(page, default_timeout=30)
        for name, value in address.items():
            at.query_params[name] = value
        env = {"RAZORPAY_KEY_ID": "rzp_test_x", "RAZORPAY_KEY_SECRET": "x"} if keys else {}
        with mock.patch.dict(os.environ, env), mock.patch.object(coin_payments, "_keys", (lambda: ("rzp_test_x", "x")) if keys else (lambda: None)):
            at.run()
        self.assertFalse(at.exception)
        return at

    def test_the_old_free_coins_address_does_nothing(self):
        at = self.shop(success="true", amt="100000")
        self.assertEqual((self.coins(), len(at.success)), (100, 0))
        self.assertNotIn("success", at.query_params)

    def test_coming_back_from_razorpay_in_the_shop(self):
        at = self.shop(razorpay_payment_link_id=LINK, razorpay_payment_link_status="paid")
        self.assertIn("5,000", at.success[0].value)
        self.assertEqual(self.coins(), 5100)
        self.assertNotIn("razorpay_payment_link_id", at.query_params)
        self.shop(razorpay_payment_link_id=LINK)
        self.assertEqual(self.coins(), 5100)

    def test_without_keys_the_shop_opens_but_sells_no_coins(self):
        self.assertFalse([b for b in self.shop(keys=False).button if b.label.startswith("Pay")])
        self.assertTrue([b for b in self.shop().button if b.label.startswith("Pay")])


if __name__ == "__main__":
    unittest.main()
