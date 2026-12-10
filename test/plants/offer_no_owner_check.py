"""Mutation test for the position transfer: offerPosition does not check the caller owns the position. test/py/a58_transfer.py line 3 (an offer by a stranger to another principal is refused, and that principal cannot take the position) must be red.
  B_ROOT=<tree> python3 test/plants/offer_no_owner_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    if (pr.owner != caller) return #err(RC.coded("not your position"));
    if (pr.locked) return #err(RC.coded("a launch's locked position cannot be offered"));'''
b = '''    if (pr.locked) return #err(RC.coded("a launch's locked position cannot be offered"));'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: offer_no_owner_check')
