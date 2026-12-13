"""Plant for the price reading: after a reading that missed, the next one waits priceMaxAgeSec, not PRICES_RETRY_SEC.
test/py/pool_open_market.py line 5 must be red (61 s after the feed answers again, the opening is still refused).
  B_ROOT=<tree> python3 test/plants/pom_no_retry.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = 'let w = Nat.min(pricesRetrySec, maxAge);'
assert s.count(a) == 1, a
open(p, 'w').write(s.replace(a, 'let w = maxAge;'))
print('planted: pom_no_retry')
