"""Mutation test for reservations: the commit does not ask the reservation again, so an opening whose entry check
passed before a reservation was made lands a pool. test/py/a58_reserve.py line 2 must be red.
  B_ROOT=<tree> python3 test/plants/reserve_no_commit_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''            // a reservation made after the entry check (while the payment was pulled) holds here as well
            switch (reserveRefusal(r.caller, o.token0, o.token1)) {
              case (?e) return refundAll(e);
              case null {};
            };
'''
assert s.count(a) == 1
s = s.replace(a, '')
open(p, 'w').write(s)
print('planted: reserve_no_commit_check')
