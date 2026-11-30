"""Plant for docs/TESTS.md, R4: a carried order's rest comes back at its next clear, with no floor miss and
before its deadline. R4 (a) or (b) must report an early return with no floor miss.
  B_ROOT=<tree> python3 test/plants/r4_early_return.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''                  case null { if (now() > q.deadline) List.add(refunds, (r, q, "deadline passed")) else List.add(live, { r; q; z; g = grossOf(r, q) }) };'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''                  case null { if (now() > q.deadline or Map.containsKey(carries, Nat.compare, r.id)) List.add(refunds, (r, q, "deadline passed")) else List.add(live, { r; q; z; g = grossOf(r, q) }) };'''))
print('planted: a carried rest comes back at its next clear')
