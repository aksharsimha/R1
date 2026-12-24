import json, os, smtplib, tempfile, unittest
import trade_alert as A


def t(sym, side="BUY", q=12.0, p=388.55, at="2026-12-14T14:30:08.863283+05:30"):
    return {"timestamp": at, "type": side, "symbol": sym, "quantity": q, "price": p, "value": q * p}


class Alerts(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.acc, self.st = os.path.join(self.d, "a.json"), os.path.join(self.d, "s.json")
        self.out = []; self.fail = None; self.clock = 1000.0
    def book(self, *ts):
        with open(self.acc, "w") as f: json.dump({"transactions": list(ts)}, f)
    def go(self):
        def sender(s, b):
            if self.fail: raise self.fail
            self.out.append((s, b))
        return A.run(self.acc, self.st, sender, lambda: self.clock)

    def test_old_trades_are_never_mailed_new_ones_once(self):
        self.book(t("OLD")); self.go(); self.go(); self.assertEqual(self.out, [])
        self.book(t("OLD"), t("ITC"), t("CUPID", "SELL", 9.0, 400.5)); self.go(); self.go()
        self.assertEqual([s for s, _ in self.out], ["TOM BOUGHT 12 ITC at ₹388.55", "TOM SOLD 9 CUPID at ₹400.50"])

    def test_body_has_all_five_facts(self):
        _, b = A.compose(t("JKTYRE"))
        for x in ("JKTYRE", "BUY", "12", "₹388.55", "14 Dec 2026, 14:30:08"): self.assertIn(x, b)

    def test_failed_email_is_retried_not_lost_or_repeated(self):
        self.book(); self.go(); self.book(t("A"), t("B")); self.fail = OSError(); self.go(); self.assertEqual(self.out, [])
        self.fail = None; self.go(); self.go(); self.assertEqual(len(self.out), 2)

    def test_refused_login_waits_30_minutes(self):
        self.book(); self.go(); self.book(t("A")); self.fail = smtplib.SMTPAuthenticationError(535, b"no"); self.go()
        self.fail = None; self.go(); self.assertEqual(self.out, [])
        self.clock += 1801; self.go(); self.assertEqual(len(self.out), 1)

    def test_half_written_account_is_skipped(self):
        self.book(); self.go(); open(self.acc, "w").write('{"transac'); self.assertIn("next minute", self.go())


if __name__ == "__main__":
    unittest.main()
