"""Mutation test for reservations: the end of a reservation is ignored, so it holds after its last second.
test/py/a58_reserve.py line 3 (a stranger opens after the end) must be red.
  B_ROOT=<tree> python3 test/plants/reserve_ignore_expiry.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '          if (secNow() < rv.until and caller != rv.holder) {\n'
assert s.count(a) == 1
s = s.replace(a, '          if (caller != rv.holder) {\n')
open(p, 'w').write(s)
print('planted: reserve_ignore_expiry')
