"""Mutation test for the least value: the entry does not check it, so a deposit too small is pulled and only refused at
its commit (a row is written and the money goes out and back). test/py/pool_open_fee.py line 3 must be red.
  B_ROOT=<tree> python3 test/plants/pf_min_entry_skip.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '        case (?e) return #err(RC.poolTooSmall(e));'
b = '        case (?_) {};'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: pf_min_entry_skip')
