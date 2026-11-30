"""Plant for docs/TESTS.md, line ML-08 (argbytes): inspect admits any argument size from anyone. ML-08 (c), a 1,900,000-byte swap argument refused before decoding, must be red.
  B_ROOT=<tree> python3 test/plants/inspect_no_arg_bound.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/Exchange.mo', '      case _ { isGov(caller) or arg.size() <= 4_096 };', '      case _ { ignore arg; true };')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: inspect_no_arg_bound')
