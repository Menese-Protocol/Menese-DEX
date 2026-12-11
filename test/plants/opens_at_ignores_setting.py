"""Mutation test for the notice before an upgrade: an announcement opens 7 days on whatever upgradeNoticeSec says. test/py/a58_notice.py line 4 (after upgradeNoticeSec becomes 3 days, the next announcement opens 3 days on) must be red.
  B_ROOT=<tree> python3 test/plants/opens_at_ignores_setting.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    upgradeNotice := ?{ moduleHash = a.moduleHash; opensAt = now + Nat64.fromNat(upgradeNoticeSec); reason = a.reason; announcedAt = now; now = false };'''
b = '''    upgradeNotice := ?{ moduleHash = a.moduleHash; opensAt = now + 604_800; reason = a.reason; announcedAt = now; now = false };'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: opens_at_ignores_setting')
