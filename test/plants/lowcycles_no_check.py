"""Mutation test for the low-cycles refusal: the check never finds the exchange low. test/py/a61_lowcycles.py line 1 (every pulling entry answers E_LOW_CYCLES) must be red.
  B_ROOT=<tree> python3 test/plants/lowcycles_no_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '  func lowCycles() : Bool { Cycles.balance() < cyclesReserve };'
b = '  func lowCycles() : Bool { false };'
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: lowcycles_no_check')
