"""Mutation test for the position transfer: acceptPosition takes the position whoever the offer names. test/py/a58_transfer.py line 3 (an accept by a stranger, an accept by the first principal after a new offer to another) must be red.
  B_ROOT=<tree> python3 test/plants/accept_no_offer_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    if (to != caller) return #err(RC.coded("not your offer: this position is offered to another principal"));'''
b = '''    ignore to;'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: accept_no_offer_check')
