"""Mutation test for the price reads: every pool opening reads the feed and the MENES/ICP pool again, whatever their
age, so each opening spends a feed call's cycles. test/py/pool_open_fee.py line 5 must be red.
  B_ROOT=<tree> python3 test/plants/pf_prices_every_open.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    if (pricesReading or now() < pricesReadAt + Nat64.fromNat(ps.priceMaxAgeSec * 1_000_000_000)) return;'
b = '    if (pricesReading) return;'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: pf_prices_every_open')
