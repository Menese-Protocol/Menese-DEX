"""Plant for the bounded route search: the budget check before each exact plan is removed. Ruled
to go red on route_worst at tickCap 200.
  B_ROOT=<tree> python3 test/plants/route_no_budget.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = """      if (Prim.performanceCounter(0) + next > budget) {
        complete := false;
        break plans;
      };
"""
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, "      ignore next;\n"))
print('planted: route_no_budget')
