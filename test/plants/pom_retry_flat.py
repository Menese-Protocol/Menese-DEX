"""Plant for the price reading: the wait after a missed reading stays at PRICES_RETRY_SEC instead of doubling, so a feed
that stays down is read every 60 s. test/py/pool_open_market.py line 8 must be red.
  B_ROOT=<tree> python3 test/plants/pom_retry_flat.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = 'pricesRetrySec := Nat.min(pricesRetrySec * 2, maxAge);'
assert s.count(a) == 1, a
open(p, 'w').write(s.replace(a, 'pricesRetrySec := PRICES_RETRY_SEC;'))
print('planted: pom_retry_flat')
