"""Plant for docs/TESTS.md, 2-4: the opening round's rate is always the round's average B / X (the rule
before O1), with the rest of O1 in place. opening_sellback.py must be red, and gate 7 red on the opening fills.
  B_ROOT=<tree> python3 test/plants/o1_average.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/engine/Curve.mo'); s = open(p).read()
a = "    if (b * t1 <= x * q1) (x, q1, t1) else (x, b, x)"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, "    if (b == 0) (x, q1, t1) else (x, b, x)"))
print('planted: the opening rate is the average')
