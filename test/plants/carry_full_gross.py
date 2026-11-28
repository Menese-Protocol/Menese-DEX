"""Plant for docs/TESTS.md, 1c-1: a carried order brings its whole amountIn into every round again.
  B_ROOT=<tree> python3 test/plants/carry_full_gross.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "  func grossOf(r : Row, q : SwapReq) : Nat { switch (Map.get(carries, Nat.compare, r.id)) { case (?c) c.left; case null q.amountIn } };"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, "  func grossOf(r : Row, q : SwapReq) : Nat { switch (Map.get(carries, Nat.compare, r.id)) { case (?c) q.amountIn; case null q.amountIn } };"))
print('planted: a carried order brings its whole input again')
