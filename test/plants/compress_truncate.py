"""Plant for docs/TESTS.md, line ML-C4 (neg_ticks): the tick compression truncates toward zero (v3 floors). ML-C4 proof 1, against the replay, must be red.
  B_ROOT=<tree> python3 test/plants/compress_truncate.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/engine/Pool.mo', '    let compressed = floorDiv(tick, sp);', '    let compressed = tick / sp;')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: compress_truncate')
