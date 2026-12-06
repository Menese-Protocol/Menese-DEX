"""Mutation test for the kept swap log: a swap step on a zeroForOne plan whose row id is a
multiple of 5 writes no log row. Gate 3's log line and test/py/a43_history.py line 1 must be red.
  B_ROOT=<tree> python3 test/plants/log_skip_step.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    logStep(p, #swap, row, pl.zeroForOne, pl.amount0, pl.amount1, in0, in1, p.lpFeesPaid0 - l0 : Nat, p.lpFeesPaid1 - l1 : Nat);\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '    if (not (pl.zeroForOne and row % 5 == 0)) ' + a.lstrip()))
print('planted: log_skip_step')
