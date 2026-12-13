"""Plant for the two-round rule: the clear reads a fixed 50 rounds instead of S.Rounds.maxRounds, so a large order is
carried round after round as before the rule. test/py/rounds_cap.py lines 2, 5 and 7 must be red.
  B_ROOT=<tree> python3 test/plants/rc_max_rounds_fixed.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = 'if (met + 1 >= roundsSet.maxRounds and not Set.contains(cancelsAtClear'
b = 'if (met + 1 >= 50 and not Set.contains(cancelsAtClear'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: rc_max_rounds_fixed')
