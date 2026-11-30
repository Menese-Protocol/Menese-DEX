"""Plant for docs/TESTS.md, cancel exits: cancelOrder returns an order's rest at once, even in an open
round. front's checked property (the early order fills in its round) must be red.
  B_ROOT=<tree> python3 test/plants/cancel_at_once.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "    if (not paused) {\n      switch (Map.get(rounds, Nat.compare, pid)) {\n        case (?rd) {\n          if (List.find<Nat>(rd.orders, func(id) { id == row }) != null) {\n            Set.add(cancelsAtClear, Nat.compare, row);"
if s.count(a) == 1:
    s = s.replace(a, a.replace("if (not paused) {", "if (false and not paused) {"))
else:   # with cancel exits the condition reads "not paused and clearable"
    a2 = "    if (not paused and clearable) {"
    assert s.count(a2) == 1
    s = s.replace(a2, "    if (false and not paused and clearable) {")
open(p, 'w').write(s)
print('planted: a cancel in an open round returns the rest at once')
