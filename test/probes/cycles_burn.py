"""Probe build for docs/TESTS.md, "The wake-up near the freezing line": the exchange with one more method, labBurn(n),
governance only, which burns n cycles of its own balance (the IC burns at most what is above the freezing reserve).
The test lowers the balance to a given distance from the reserve by spending it, as the exchange's own work and idle
cost would, with the freezing threshold left at its real value. A probe is expected green, unlike a plant.
  B_ROOT=<tree> python3 test/probes/cycles_burn.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''  public query func costMeter() : async {'''
b = '''  public shared ({ caller }) func labBurn(n : Nat) : async Nat {
    if (not isGov(caller)) Runtime.trap("governance only");
    Cycles.burn<system>(n);
  };
  public query func costMeter() : async {'''
c = '''      #costMeter : () -> ();'''
d = '''      #costMeter : () -> ();
      #labBurn : () -> Nat;'''
e = '''      case (#activateSettings _ or #runSweep _ or #clearRounds _)'''
f = '''      case (#labBurn _) isGov(caller);
      case (#activateSettings _ or #runSweep _ or #clearRounds _)'''
for x in (a, c, e): assert s.count(x) == 1, x
s = s.replace(a, b).replace(c, d).replace(e, f)
open(p, 'w').write(s)
print('probe: labBurn')
