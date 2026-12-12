"""Mutation test for the timers armed by work: install and upgrade do not arm the duties from the state (only housekeeping does, after its period). test/py/a61_timers.py line 3 (the work waiting at an upgrade finishes on time) must be red.
  B_ROOT=<tree> python3 test/plants/timer_not_rearmed_postupgrade.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '  transient let _armed = do { housekeepingAt := now() + HOUSEKEEPING_NS; kick<system>(); setWake<system>(nextWake()); true };'
b = '  transient let _armed = do { housekeepingAt := now() + HOUSEKEEPING_NS; setWake<system>(nextWake()); true };'
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: timer_not_rearmed_postupgrade')
