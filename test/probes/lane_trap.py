"""Probe build for docs/TESTS.md, "Fewer messages", line 3 (a trapping item does not block the others): the exchange
with one more method, labTrapRow(id, on), governance only; while a row is marked, the sweep's work on it traps at its
start, before any call. A probe is expected green, unlike a plant.
  B_ROOT=<tree> python3 test/probes/lane_trap.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''  public query func costMeter() : async {'''
b = '''  transient let labTrapRows = Set.empty<Nat>();
  public shared ({ caller }) func labTrapRow(id : Nat, on : Bool) : async () {
    if (not isGov(caller)) Runtime.trap("governance only");
    if (on) Set.add(labTrapRows, Nat.compare, id) else Set.remove(labTrapRows, Nat.compare, id);
  };
  public query func costMeter() : async {'''
c = '''      #costMeter : () -> ();'''
d = '''      #costMeter : () -> ();
      #labTrapRow : () -> (Nat, Bool);'''
e = '''      case (#activateSettings _ or #runSweep _ or #clearRounds _)'''
f = '''      case (#labTrapRow _) isGov(caller);
      case (#activateSettings _ or #runSweep _ or #clearRounds _)'''
g = '''        case (#row id) {
          costRows += 1;'''
h = '''        case (#row id) {
          if (Set.contains(labTrapRows, Nat.compare, id)) Runtime.trap("lab: a trap in this row's work");
          costRows += 1;'''
for x in (a, c, e, g): assert s.count(x) == 1, x
s = s.replace(a, b).replace(c, d).replace(e, f).replace(g, h)
open(p, 'w').write(s)
print('probe: labTrapRow')
