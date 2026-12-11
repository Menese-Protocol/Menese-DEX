"""Mutation test for the timers armed by work: no timer is set for a round. test/py/a61_timers.py line 2 (the round clears within 2 s of its due time) must be red.
  B_ROOT=<tree> python3 test/plants/round_timer_never_armed.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    switch (roundsNext()) {\n      case (?t) armAt<system>(roundSlot, Nat64.max(t, now() + TICK_NS), roundJob);\n      case null {};\n    };\n'
b = ''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: round_timer_never_armed')
