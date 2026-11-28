"""Plant for docs/TESTS.md, B3-1: collectLaunchFees takes any fee at all.
  B_ROOT=<tree> python3 test/plants/launch_fees_no_floor.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''      share > feeOf(token)'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''      ignore token; e > 0'''))
print('planted: launch fees collected at any amount')
