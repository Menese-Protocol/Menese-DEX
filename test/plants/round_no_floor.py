"""Plant for docs/TESTS.md, cancel exits (1c-7): a round's fill ignores the order's price
limit (roundFloor gives 1 whatever the limit). 1c-7's first property (every fill meets its limit) must be red.
  B_ROOT=<tree> python3 test/plants/round_no_floor.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "        Nat.max(1, lim)\n      };\n      case null 1;"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, "        ignore lim; 1\n      };\n      case null 1;"))
print('planted: a round ignores the price limit')
