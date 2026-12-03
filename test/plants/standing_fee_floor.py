"""Mutation test (F6): the standing fee reserve back to floor(g x standingFeeBps / 10,000). test/py/standing_fee.py's
by_hand line must be red on it.
  B_ROOT=<tree> python3 test/plants/standing_fee_floor.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    let reserve = if (standingSet.standingFeeBps == 0) 0 else (g * standingSet.standingFeeBps + 9_999) / 10_000;\n'
assert s.count(a) == 1, 'anchor'
s = s.replace(a, '    let reserve = (g * standingSet.standingFeeBps) / 10_000;\n')
open(p, 'w').write(s)
print('planted: standing_fee_floor')
