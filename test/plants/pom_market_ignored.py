"""Plant for the opening price: a new pool of two market-priced coins opens at the opener's price, as before the
market-price opening. test/py/pool_open_market.py lines 1, 2, 3 and 5 must be red.
  B_ROOT=<tree> python3 test/plants/pom_market_ignored.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a, b = '          case (#market sp) ?{ o with sqrtPriceX96 = sp };\n', '          case (#market _) open0;\n'
assert s.count(a) == 1, a
open(p, 'w').write(s.replace(a, b))
print('planted: pom_market_ignored')
