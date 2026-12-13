"""Mutation test for the least value: the unknown side of a new pool counts at the opener's own price with no cap, so a
made-up opening price makes a small deposit count as large. test/py/pool_open_fee.py line 4 must be red.
  B_ROOT=<tree> python3 test/plants/pf_open_value_double.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
for a, b in (('        ?(v0 + Nat.min(v0, v1));', '        ?(v0 + v1);'), ('        ?(v1 + Nat.min(v1, v0));', '        ?(v1 + v0);')):
    assert s.count(a) == 1
    s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: pf_open_value_double')
