"""Plant for docs/TESTS.md, B2-1: a settings method outside the dao_* doors is back (changeSettings).
  B_ROOT=<tree> python3 test/plants/restore_direct_settings.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''  public func activateSettings() : async Bool { activateDue() };'''
assert s.count(a) == 1
s = s.replace(a, a + '''
  public shared ({ caller }) func changeSettings(s : S.Settings) : async { #ok : Nat64; #err : Text } {
    if (not isGov(caller)) return #err("governance only");
    switch (settingsRefusal(s)) { case (?e) return #err(e); case null {} };
    #ok(schedule(s))
  };''')
a2 = '''    #getPendingSettings : () -> ();'''
assert s.count(a2) == 1
s = s.replace(a2, a2 + '''\n    #changeSettings : () -> S.Settings;''')
open(p, 'w').write(s)
print('planted: changeSettings back')
