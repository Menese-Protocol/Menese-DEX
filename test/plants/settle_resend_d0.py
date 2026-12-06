"""Mutation test for settling doubt: the d = 0 re-send (removed) put back: at d = 0 the doubtful payouts are
sent again with a new dedupe key. test/py/a43_settle.py line 1 must be red.
  B_ROOT=<tree> python3 test/plants/settle_resend_d0.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    if (not all) return;\n'
b = ('    if (d == 0) {\n      for (g in d1.values()) {\n        g.created := now();\n        g.fee := t.fee;\n'
     '        g.definitive := null;\n        g.doubt := false;\n        g.state := #queued;\n'
     '        Set.add(resentAfterDoubt, Nat.compare, g.id);\n      };\n      return;\n    };\n' + a)
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: settle_resend_d0')
