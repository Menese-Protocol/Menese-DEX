"""Plant for docs/TESTS.md, line 3-7: put is taken from the deposit, not from what the mint used.
  B_ROOT=<tree> python3 test/plants/basis_from_deposit.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''        own(r.caller, posId, a0, a1);'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''        own(r.caller, posId, q.amount0, q.amount1);'''))
print('planted: basis put = the deposit')
