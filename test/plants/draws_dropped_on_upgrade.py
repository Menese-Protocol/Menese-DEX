"""Plant: the upgrade drops pending DCA
draws (a postupgrade that clears dcaDraws). pending_draws must be red: a pending order's replacement missing in run B,
or its due outside [base - j, base].
  B_ROOT=<tree> python3 test/plants/draws_dropped_on_upgrade.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "  let dcaHidden = Set.empty<Nat>();\n"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, a + "  system func postupgrade() { Map.clear(dcaDraws) };\n"))
print('planted: draws_dropped_on_upgrade')
