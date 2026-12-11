"""Mutation test for the notice before an upgrade: preupgrade lets every upgrade through. test/py/a58_notice.py lines 1 and 2 (no notice, and inside the window: refused) must be red.
  B_ROOT=<tree> python3 test/plants/preupgrade_always_passes.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    switch (upgradeNotice) {
      case null Runtime.trap("upgrade refused: no upgrade was announced (dao_announce_upgrade, then upgradeNoticeSec)");'''
b = '''    switch (null : ?UpgradeNotice) {
      case null {};'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: preupgrade_always_passes')
