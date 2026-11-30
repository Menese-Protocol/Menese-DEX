"""Plant for finding F-1 (docs/TESTS.md): notPaid reads pulls through pullOf again, as on SH, so
the reply of an entry whose row was forgotten at commit traps. paid_reply.py must be red on it.
  B_ROOT=<tree> python3 test/plants/notpaid_pullof.py [tree]"""
import os, sys

ROOT = os.environ.get('B_ROOT') or (sys.argv[1] if len(sys.argv) > 1 else None) or sys.exit('B_ROOT is the tree')
p = os.path.join(ROOT, 'src/Exchange.mo')
s = open(p).read()
a = '''      switch (Map.get(pulls, Nat.compare, pid)) {
        case (?p) { switch (p.state) { case (#failed why) return ?("payment did not arrive: " # why); case _ {} } };
        case null {};
      };'''
b = '''      switch (pullOf(pid).state) { case (#failed why) return ?("payment did not arrive: " # why); case _ {} };'''
if s.count(a) != 1: sys.exit(f'plant: expected 1 of the notPaid loop, found {s.count(a)}')
open(p, 'w').write(s.replace(a, b))
print('planted: notPaid reads pulls through pullOf (the SH reply)')
