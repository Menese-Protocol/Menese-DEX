"""Plant for docs/TESTS.md (CO-5): a carried order's output is paid at every round it fills in,
as before carry held it. CO-1, CO-2 (multi) and CO-3 must be red on it.
  B_ROOT=<tree> python3 test/plants/carry_pay_per_round.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''            addTo(escrow, o.q.tokenOut, fin);
            Map.add(heldOut, Nat.compare, o.r.id, heldOf(o.r.id) + fin);'''
assert s.count(a) == 1
s = s.replace(a, '''            addLeg(o.r, o.q.tokenOut, o.r.caller, o.q.to, fin, "swap output");''')
open(p, 'w').write(s)
print('planted: a carried order paid at every round it fills in')
