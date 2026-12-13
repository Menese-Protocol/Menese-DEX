"""Plant for the opening price: the market price is taken from the last reading however old it is. test/py/
pool_open_market.py line 5 must be red (an opening on a feed that failed 400 s ago goes ahead on the old rate).
  B_ROOT=<tree> python3 test/plants/pom_stale_ok.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a, b = '  func marketPrice(t : Principal) : ?UsdPrice { usdWith(t, true) };\n', '  func marketPrice(t : Principal) : ?UsdPrice { usdWith(t, false) };\n'
assert s.count(a) == 1, a
open(p, 'w').write(s.replace(a, b))
print('planted: pom_stale_ok')
