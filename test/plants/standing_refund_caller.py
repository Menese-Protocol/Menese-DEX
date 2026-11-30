"""Plant (docs/TESTS.md): SO-6: cancel and expiry pay the owner's default account, not the account the order was pulled from.
  B_ROOT=<tree> python3 test/plants/standing_refund_caller.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    addLeg(r, o.tokenIn, o.owner, o.from, o.left, "standing order " # why);'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, '    addLeg(r, o.tokenIn, o.owner, { owner = o.owner; subaccount = null }, o.left, "standing order " # why);'))
print("planted: returns go to the owner's default account")
