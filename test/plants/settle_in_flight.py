"""Mutation test for settling doubt: no "nothing in flight" wait (a payout sending, a call out, a pull in doubt).
test/py/a43_settle.py line 7 must be red.
  B_ROOT=<tree> python3 test/plants/settle_in_flight.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
for a, b in (('              case (#sending) return null;\n', '              case (#sending) {};\n'),
             ('    if (t.inFlight > 0 or inn > 0 or out != doubtSum) return;\n', '    ignore (out, inn, doubtSum);\n')):
    assert s.count(a) == 1, a
    s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: settle_in_flight')
