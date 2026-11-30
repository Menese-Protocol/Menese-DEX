"""Plant (docs/TESTS.md): SO-3: a fired order is put back in the queue after its execution.
  B_ROOT=<tree> python3 test/plants/standing_requeue.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    forceRound := false;\n    if (r.stage == #committed) standingFilled(r, unfilledIn(r, q.tokenIn));'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, '    forceRound := false;\n    if (o.state != #fired and isOpen(o)) { o.state := #fired; Map.add(firedQ, Nat.compare, o.seq, o.id) };\n    if (r.stage == #committed) standingFilled(r, unfilledIn(r, q.tokenIn));'))
print('planted: an executed order goes back in the fired queue')
