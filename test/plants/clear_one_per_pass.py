"""Plant for docs/TESTS.md, line ML-01 (ml01.py): a clearing pass clears only the first due round. ML-01 proof 1 (every round within its tick bound) must be red.
  B_ROOT=<tree> python3 test/plants/clear_one_per_pass.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/Exchange.mo', '      label rs for (pid in ds.values()) {\n        clearStarted := ?pid;', '      label rs for (pid in Array.sliceToArray<Nat>(ds, 0, Nat.min(1, ds.size())).values()) {\n        clearStarted := ?pid;')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: clear_one_per_pass')
