"""Plant (docs/TESTS.md): SO-8: the rings are transient, so an upgrade seeds them again.
  B_ROOT=<tree> python3 test/plants/standing_transient_ring.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '  let rings : Map.Map<Nat, SO.Ring> = do {'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, '  transient let rings : Map.Map<Nat, SO.Ring> = do {'))
print('planted: the rings are transient')
