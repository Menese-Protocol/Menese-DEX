"""Mutation test for the pool fee: a call that joins a pool another call opened first books its fee to the DAO instead of
returning it. test/py/pool_open_fee.py line 8 must be red.
  B_ROOT=<tree> python3 test/plants/pf_fee_on_join.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''            if (fresh) {
              addTo(daoBook, ft, fa);'''
b = '''            if (true) {
              addTo(daoBook, ft, fa);'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: pf_fee_on_join')
