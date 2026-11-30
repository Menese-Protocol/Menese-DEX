"""Plant (docs/TESTS.md): SO-5: DCA slices take the normal lane, not the round.
  B_ROOT=<tree> python3 test/plants/standing_dca_instant.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    forceRound := isTimeKind(o);'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, '    forceRound := (switch (o.kind) { case (#at _) true; case _ false });'))
print('planted: DCA slices take the normal lane')
