"""WRONGZONE (Akshar's ok, 23 Dec 2026). Run in ~/tom: python -m unittest tests.test_wrongzone"""
import unittest
from datetime import datetime, timedelta, timezone

from tom.debate import _news_time


class WrongZone(unittest.TestCase):
    def test_utc_is_converted_to_ist(self):
        self.assertEqual(_news_time(datetime(2026, 12, 23, 4, 0, tzinfo=timezone.utc)), "23 Dec 09:30 IST")

    def test_ist_stays_ist(self):
        self.assertEqual(_news_time(datetime(2026, 12, 23, 9, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))),
                         "23 Dec 09:30 IST")

    def test_no_zone_gets_no_label_and_none_is_undated(self):
        self.assertEqual(_news_time(datetime(2026, 12, 23, 9, 30)), "23 Dec 09:30")
        self.assertEqual(_news_time(None), "undated")


if __name__ == "__main__":
    unittest.main()
