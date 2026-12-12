"""Mutation test for the timers armed by work: the sweep counts the pulls and payouts on its schedule as no work. test/py/a61_timers.py line 2 (a refused pull and a refused payout are completed by the sweep within 15 s) must be red.
  B_ROOT=<tree> python3 test/plants/sweep_disarms_with_queue.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    switch (Map.minEntry(tryIx)) {
      case (?(k, _)) at(k.0);
      case null {};
    };
    if (Map.size(watches) > 0) at(watchNext);'''
b = '''    if (Map.size(watches) > 0) at(watchNext);'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: sweep_disarms_with_queue')
