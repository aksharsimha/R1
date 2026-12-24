"""Turn TOM's delivery cost table into the intraday one (STT 0.025% on the sale only, stamp 0.003%, no depository fee)."""
import sys
src, dst = sys.argv[1:3]; s = open(src, encoding="utf-8").read()
for a, b in (("    stt_share: float = 0.001\n", "    stt_share: float = 0.00025           # intraday: 0.025%, sale only\n"),
             ("    stamp_buy: float = 0.00015\n", "    stamp_buy: float = 0.00003\n"),
             ("    dp_per_sell: float = 16.0\n", "    dp_per_sell: float = 0.0             # intraday: shares never reach the depository\n"),
             ("        stt = value * rates.stt_share\n", "        stt = value * rates.stt_share if selling else 0.0\n"),
             ('"""What a paper trade would really cost in India (NSE, delivery).', '"""INTRADAY COPY: same-day trades (rates below in CostRates); the table describes delivery.')):
    assert s.count(a) == 1, a
    s = s.replace(a, b)
open(dst, "w", encoding="utf-8").write(s)
