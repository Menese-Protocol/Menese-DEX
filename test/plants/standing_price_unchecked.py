"""Mutation test for the timers armed by work: a price move does not set the standing check (only due times and expiries do). test/py/a61_timers.py line 2 (a limit order fires after a trade moves the price past it) must be red.
  B_ROOT=<tree> python3 test/plants/standing_price_unchecked.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    let roundNs = Nat64.fromNat(settings.roundSec * 1_000_000_000);\n    for (pid in Map.keys(standingPools)) {\n      if (poolStopped(pid) == null) {\n        switch (Map.get(poolStanding, Nat.compare, pid)) {\n          case (?ps) {\n            if (ps.dirty or ps.checks == 0) at(now()) else {\n              let st = settledAt(pid);\n              if (ps.lastCheck < st) at(Nat64.min(ps.lastCheck + roundNs, st));\n            };\n          };\n          case null at(now());\n        };\n      };\n    };\n    m;'
b = '    m;'
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: standing_price_unchecked')
