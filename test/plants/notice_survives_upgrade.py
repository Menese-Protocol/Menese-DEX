"""Mutation test for the notice before an upgrade: postupgrade keeps the notice, so one notice opens every later upgrade. test/py/a58_notice.py line 2 (the notice is cleared, the next upgrade needs its own) must be red.
  B_ROOT=<tree> python3 test/plants/notice_survives_upgrade.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    // Every upgrade needs its own notice.
    upgradeNotice := null;
'''
b = ''''''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: notice_survives_upgrade')
