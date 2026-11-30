"""Plant (docs/TESTS.md): SO-1: triggers read the pool's current tick instead of the average.
  B_ROOT=<tree> python3 test/plants/standing_spot_trigger.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    let a = avgOf(pid);\n    Map.add(poolCheckLog'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, '    let a : ?Int = switch (Map.get(pools, Nat.compare, pid)) { case (?x) ?x.pool.tick; case null null };\n    Map.add(poolCheckLog'))
print('planted: triggers read the spot tick')
