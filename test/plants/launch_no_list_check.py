"""Plant for docs/TESTS.md (LM-6): the launch-module approval does not look at ledgerModules.
LM-1 must be red on it.
  B_ROOT=<tree> python3 test/plants/launch_no_list_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    let entry = switch (onList(a.sha256)) {
      case (?n) n;
      case null return #err("the launch module " # hex(a.sha256) # " is not on ledgerModules; add it through dao_fee_settings first");
    };'''
assert s.count(a) == 1
s = s.replace(a, '''    let entry = switch (onList(a.sha256)) { case (?n) n; case null "none" };''')
open(p, 'w').write(s)
print('planted: the launch-module approval without the list check')
