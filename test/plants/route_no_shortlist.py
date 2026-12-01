"""Plant for the bounded route search: every candidate is planned exactly (the routePlans bound removed); the budget
check stays. With the budget, route_worst must stay at most 50% of the limit with no trap: this run shows the budget
alone bounds the search.
  B_ROOT=<tree> python3 test/plants/route_no_shortlist.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "    let k = Nat.min(routePlans, ranked.size());\n"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, "    let k = ranked.size();\n"))
print('planted: route_no_shortlist')
