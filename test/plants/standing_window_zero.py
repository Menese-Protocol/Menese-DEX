"""Plant (docs/TESTS.md): SO-4: the average window is 0, so the average is the spot tick.
  B_ROOT=<tree> python3 test/plants/standing_window_zero.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '  func avgOf(pid : Nat) : ?Int { avgOver(pid, standingSet.standingAvgWindowSec) };'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, '  func avgOf(pid : Nat) : ?Int { switch (Map.get(pools, Nat.compare, pid)) { case (?x) ?x.pool.tick; case null null } };'))
print('planted: the average is the spot tick')
