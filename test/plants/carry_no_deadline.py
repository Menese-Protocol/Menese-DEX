"""Plant for docs/TESTS.md, 1c-6: the deadline is not tested for an order with earlier fills.
  B_ROOT=<tree> python3 test/plants/carry_no_deadline.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''                  case null { if (now() > q.deadline) List.add(refunds, (r, q, "deadline passed")) else List.add(live, { r; q; z; g = grossOf(r, q) }) };'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''                  case null { if (now() > q.deadline and not Map.containsKey(carries, Nat.compare, r.id)) List.add(refunds, (r, q, "deadline passed")) else List.add(live, { r; q; z; g = grossOf(r, q) }) };'''))
print('planted: no deadline for carried orders')
