"""Mutation test for the maintenance calls: the ingress inspect admits runSweep, clearRounds and activateSettings from
anyone at any time. test/py/fewer_messages.py line doors must be red.
  B_ROOT=<tree> python3 test/plants/door_open_to_anyone.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = 'case (#activateSettings _ or #runSweep _ or #clearRounds _) arg.size() <= 64 and (isGov(caller) or behind());'
b = 'case (#activateSettings _ or #runSweep _ or #clearRounds _) arg.size() <= 64;'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: door_open_to_anyone')
