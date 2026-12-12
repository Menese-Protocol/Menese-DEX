"""Mutation test for the wake-up near the freezing line: a wake-up whose time has passed is not placed again by the next
update call. test/py/wake_walk.py (on the probe build test/probes/cycles_burn.py, applied after this plant) must be red.
  B_ROOT=<tree> python3 test/plants/wake_not_replaced.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
pairs = [('      case (?id) { if (wakeAt == t and t > now()) return; Timer.cancelTimer(id) };',
          '      case (?id) { if (wakeAt == t) return; Timer.cancelTimer(id) };'),
         ('    if (wakeAt <= now()) setWake<system>(nextWake());\n', '')]
for a, b in pairs:
    assert s.count(a) == 1, a
    s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: wake_not_replaced')
