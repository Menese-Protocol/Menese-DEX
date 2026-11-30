"""Plant for docs/TESTS.md, cancel exits: Round.solve fills side A pro rata again (the second
implementation keeps arrival order). The ride case must be red.
  B_ROOT=<tree> python3 test/plants/arrival_prorata.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/engine/Round.mo'); s = open(p).read()
a = "      if (o.zeroForOne == zeroIn and scaled) { let u = Nat.min(net, room); usedV[k] := u; room -= u } else usedV[k] := net;"
assert s.count(a) == 1
s = s.replace(a, "      if (o.zeroForOne == zeroIn and scaled) { let u = (net * naUse) / na; usedV[k] := u; room -= Nat.min(u, room) } else usedV[k] := net;")
open(p, 'w').write(s)
print('planted: side A pro rata in Round.solve')
