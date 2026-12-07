"""Mutation test for the exit rule: removeLiquidity refuses while trading is paused.
test/py/a43_exits.py must be red on every paused state.
  B_ROOT=<tree> python3 test/plants/exit_pause_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    if (pr.locked) return #err(RC.coded("locked position: liquidity cannot be removed by anyone"));\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, a + '    if (paused) return #err("trading paused");\n'))
print('planted: exit_pause_check')
