"""Plant (docs/TESTS.md): SO-3 (c), a test build: the execution of any order on a pool of fee 500 traps.
  B_ROOT=<tree> python3 test/plants/standing_trap_one.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '  func executeOrder(o : Standing) {\n'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, '  func executeOrder(o : Standing) {\n    switch (Map.get(pools, Nat.compare, o.pool)) { case (?x) { if (x.pool.fee == 500) Runtime.trap("test build: execution on fee 500") }; case null {} };\n'))
print('planted: executions on fee-500 pools trap')
