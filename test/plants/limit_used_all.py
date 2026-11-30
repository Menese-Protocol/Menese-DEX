"""Plant for docs/TESTS.md, line ML-C8 (limit_early): an exact-input swap stopped by its price limit reports its whole input as used. ML-C8 must be red.
  B_ROOT=<tree> python3 test/plants/limit_used_all.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/engine/Pool.mo', '    let (amount0, amount1) = if (zeroForOne == exactInput) (amountSpecified - remaining, calculated) else (calculated, amountSpecified - remaining);', '    let usedIn = if (exactInput and sqrtP == sqrtPriceLimitX96) amountSpecified else amountSpecified - remaining;\n    let (amount0, amount1) = if (zeroForOne == exactInput) (usedIn, calculated) else (calculated, usedIn);')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: limit_used_all')
