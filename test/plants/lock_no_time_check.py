"""Mutation test for owner locks: removeLiquidity ignores a time lock that has not ended (only a lock with no end
still holds). test/py/a43_locks.py line 1 must be red.
  B_ROOT=<tree> python3 test/plants/lock_no_time_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '      case (?(?t)) { if (secNow() < t) ?lockText(?t) else null };\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '      case (?(?_t)) null;\n'))
print('planted: lock_no_time_check')
