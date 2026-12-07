"""Mutation test: the row that returns a standing order's rest is not listed in the order's rows. a43_exits.py
(the "standing cancel" exit: its payout row from the reply) must be red.
  B_ROOT=<tree> python3 test/plants/standing_return_unlisted.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "    o.rows := Array.concat<Nat>(o.rows, [r.id]); // the order's view lists the row that returned what was left\n"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, ''))
print('planted: standing_return_unlisted')
