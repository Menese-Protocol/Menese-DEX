"""Plant for which pairs open at the market price: a coin counts as market-priced only while a price of it is at hand,
so a feed that never answered, or a paused MENES/ICP pool, lets the opener name the price. test/py/pool_open_market.py
lines 6 and 7 must be red.
  B_ROOT=<tree> python3 test/plants/pom_availability_only.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    isDollar(t) or Array.find<S.FeedAsset>(ps.feedAssets, func(f) { f.token == t }) != null
      or (?t == ps.poolFeeToken and ps.menesIcpPool != null) or usdPrice(t) != null;'''
assert s.count(a) == 1, a
open(p, 'w').write(s.replace(a, '    ignore ps;\n    usdPrice(t) != null;'))
print('planted: pom_availability_only')
