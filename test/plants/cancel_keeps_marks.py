"""Plant for docs/TESTS.md, B1-1: a cancel lowers the flow but keeps the marks.
  B_ROOT=<tree> python3 test/plants/cancel_keeps_marks.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''          Map.add(flows, Nat.compare, pid, flowFromOrders(rd));'''
assert s.count(a) == 1
b = '''          let fl = flowStored(rd);
          let rb = flowFromOrders(rd);
          fl.n0 := rb.n0; fl.n1 := rb.n1;'''
open(p, 'w').write(s.replace(a, b))
print('planted: a cancel keeps the marks')
