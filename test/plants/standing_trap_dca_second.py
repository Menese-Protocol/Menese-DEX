"""Test build (docs/TESTS.md, the DCA return case): every DCA execution after an order's first traps,
so its order is stopped while an earlier slice can still be in a round.
  B_ROOT=<tree> python3 test/plants/standing_trap_dca_second.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '  func executeOrder(o : Standing) {\n'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, '  func executeOrder(o : Standing) {\n    switch (o.kind) { case (#dca _) { if (o.rows.size() >= 1) Runtime.trap("test build: a DCA execution after the first") }; case _ {} };\n'))
print('planted: DCA executions after the first trap')
