"""Plant for docs/TESTS.md "Part B steps 2, 3 and 5", step 5: the swap step's fee, when the step reaches its target or the
swap is exact-out, is rounded down (mulDiv) instead of up (mulDivRoundingUp): one unit lower whenever the division is
not exact. Proof 2 (v3step.py) must stop at the first op it affects.
  B_ROOT=<tree> python3 test/plants/swap_fee_round_down.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/math/SwapMath.mo'); s = open(p).read()
a = '      let ?f = U.mulDivRoundingUp(amountIn, feePips, feeComplement) else return null;'
assert s.count(a) == 1
s = s.replace(a, '      let ?f = U.mulDiv(amountIn, feePips, feeComplement) else return null;')
open(p, 'w').write(s)
print('planted: the swap step fee rounded down')
