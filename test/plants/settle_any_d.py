"""Mutation test for settling doubt: the doubtful payouts are sent again whatever d is.
test/py/a43_settle.py line 4 must be red.
  B_ROOT=<tree> python3 test/plants/settle_any_d.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    if (d != 0) return;\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, ''))
print('planted: settle_any_d')
