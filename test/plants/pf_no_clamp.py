"""Mutation test for the pool fee: the MENES amount is not held to [poolFeeMenesMin, poolFeeMenesMax], so a MENES/ICP
pool pumped or dumped moves the fee without bound. test/py/pool_open_fee.py line 12 must be red.
  B_ROOT=<tree> python3 test/plants/pf_no_clamp.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    func clamp(x : Nat) : Nat { Nat.min(ps.poolFeeMenesMax, Nat.max(ps.poolFeeMenesMin, x)) };'
b = '    func clamp(x : Nat) : Nat { x };'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: pf_no_clamp')
