"""Plant for docs/TESTS.md, B4-1: the sweeper awaits the forward inline.
  B_ROOT=<tree> python3 test/plants/forward_inline.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    if (forwardDue()) ignore forwardTask();'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''    try { ignore await* forward() } catch (_) { forwardingUntil := 0 };'''))
print('planted: the sweeper awaits the forward')
