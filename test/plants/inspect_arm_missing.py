"""Mutation test (D2): runSweep's inspect arm removed. test/py/inspect_lint.py must be
red: the method is refused at ingress until it has an arm.
  B_ROOT=<tree> python3 test/plants/inspect_arm_missing.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = 'case (#activateSettings _ or #runSweep _ or #clearRounds _) arg.size() <= 64 and (isGov(caller) or behind());'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, 'case (#activateSettings _ or #clearRounds _) arg.size() <= 64 and (isGov(caller) or behind());'))
print('planted: inspect_arm_missing')
