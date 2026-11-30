"""Plant (docs/TESTS.md): SO-2: an execution's minimum is 0, not its floor.
  B_ROOT=<tree> python3 test/plants/standing_no_floor.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = 'route = [o.pool]; tokenOut = o.tokenOut; minOut = floorFor(o, x, f);'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, 'route = [o.pool]; tokenOut = o.tokenOut; minOut = 0;'))
print('planted: executions have no minimum')
