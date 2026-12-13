"""Plant for the large-order entry (S.Rounds.roundEntryBps): the share is measured on the coin put in against that
coin's reserve, not on the output against the reserve of the coin taken out. test/py/rounds_cap.py line 1 must be red.
  B_ROOT=<tree> python3 test/plants/rc_entry_from_input.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    let held = if (h.plan.zeroForOne) h.rec.pool.reserve1 else h.rec.pool.reserve0;
    held > 0 and P.planOut(h.plan) * 10_000 >= held * roundsSet.roundEntryBps;'''
b = '''    let held = if (h.plan.zeroForOne) h.rec.pool.reserve0 else h.rec.pool.reserve1;
    held > 0 and P.planIn(h.plan) * 10_000 >= held * roundsSet.roundEntryBps;'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: rc_entry_from_input')
