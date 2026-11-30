"""Plant for docs/TESTS.md, R4: a round order's deadline is tested 20 s late, beyond the first clear after it
(rounds are 15 s). R4 (b) must report a late return.
  B_ROOT=<tree> python3 test/plants/r4_late_return.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''                  case null { if (now() > q.deadline) List.add(refunds, (r, q, "deadline passed")) else List.add(live, { r; q; z; g = grossOf(r, q) }) };'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''                  case null { if (now() > q.deadline + 20_000_000_000) List.add(refunds, (r, q, "deadline passed")) else List.add(live, { r; q; z; g = grossOf(r, q) }) };'''))
print('planted: the round deadline tested 20 s late')
