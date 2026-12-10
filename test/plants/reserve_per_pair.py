"""Mutation test for reservations: the reservation covers one pair only (the token against the launch quote token), so
a stranger opens the token against another token while its quote pair is reserved. test/py/a58_reserve.py line 1 must
be red.
  B_ROOT=<tree> python3 test/plants/reserve_per_pair.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '          if (secNow() < rv.until and caller != rv.holder) {\n'
assert s.count(a) == 1
s = s.replace(a, '          if (secNow() < rv.until and caller != rv.holder and (if (t == a) b else a) == settings.launchQuote) {\n')
open(p, 'w').write(s)
print('planted: reserve_per_pair')
