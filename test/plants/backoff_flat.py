"""Mutation test for the next-try times: every step of the back-off is 5 s, so a pull the ledger keeps refusing is
tried every 5 s. test/py/fewer_messages.py line backoff must be red.
  B_ROOT=<tree> python3 test/plants/backoff_flat.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '  transient let BACKOFF_SEC : [Nat] = [5, 30, 120, 300, 900, 1800];'
b = '  transient let BACKOFF_SEC : [Nat] = [5, 5, 5, 5, 5, 5];'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: backoff_flat')
