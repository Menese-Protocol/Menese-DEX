"""Mutation test for the position transfer: acceptPosition does not check the recipient's position cap. test/py/a58_transfer.py line 3 (an accept over the cap is refused and the offer stays) must be red.
  B_ROOT=<tree> python3 test/plants/accept_no_cap_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    if (ownedCount(caller) >= settings.maxPositionsPerOwner) return #err(RC.coded("too many positions: the offer stays"));'''
b = ''''''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: accept_no_cap_check')
