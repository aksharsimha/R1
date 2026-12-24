"""NOTEST (Akshar's ok, 23 Dec 2026): SHORTPOOL must stay fixed: the morning pass ranks 30 names, all with a news read,
he trades 10 and 20 wait in reserve. Run inside Intraday TOM's folder: python -m unittest test_shortpool"""
import inspect
import unittest

import tom.intraday as I


class ShortPool(unittest.TestCase):
    def test_pool_is_30_and_list_is_10(self):
        self.assertEqual((I.POOL, I.WATCH), (30, 10))

    def test_main_ranks_the_whole_pool_with_news(self):
        self.assertIn("stock_filter.WATCHLIST_SIZE, stock_filter.EVENT_SHORTLIST = POOL, POOL", inspect.getsource(I.main))


if __name__ == "__main__":
    unittest.main()
