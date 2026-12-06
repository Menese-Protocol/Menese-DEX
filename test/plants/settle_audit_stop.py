"""Mutation test for settling doubt: a token in auditStop is read and settled like any other.
test/py/a43_settle.py line 5 must be red.
  B_ROOT=<tree> python3 test/plants/settle_audit_stop.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
for a, b in (('    let ?tk = pick else return;\n    if (Map.containsKey(auditStop, Principal.compare, tk)) return;\n', '    let ?tk = pick else return;\n'),
             ('    if (not Map.containsKey(noRepeat, Principal.compare, tk) or Map.containsKey(auditStop, Principal.compare, tk)) return;\n',
              '    if (not Map.containsKey(noRepeat, Principal.compare, tk)) return;\n'),
             ('    if (Map.containsKey(auditStop, Principal.compare, tk) or not Map.containsKey(noRepeat, Principal.compare, tk)) return;\n',
              '    if (not Map.containsKey(noRepeat, Principal.compare, tk)) return;\n')):
    assert s.count(a) == 1, a
    s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: settle_audit_stop')
