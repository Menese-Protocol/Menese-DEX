"""Mutation test for owner locks: a shorter until is accepted. test/py/a43_locks.py line 3 must be red.
  B_ROOT=<tree> python3 test/plants/lock_shorten.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '      case (?(?cur), ?t) { if (t < cur) return #err(RC.coded("a lock can only be extended: it holds until second " # Nat64.toText(cur))) };\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, ''))
print('planted: lock_shorten')
