"""Plant: a round has no band. Round.bandInput gives all of
side A, so only the tick cap and the range bound a clear. Gate 5's large-order case, (b) (crossed ticks within
ceil(bandBps / spacing) + 1, and the engine equal to the second implementation), must be red.
  B_ROOT=<tree> python3 test/plants/round_no_band.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/engine/Round.mo'); s = open(p).read()
a = "  func bandInput(p : P.Pool, zeroIn : Bool, na : Nat, tickCap : Nat) : Nat {\n    if (na == 0) return 0;\n"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, a + "    if (true) return na;\n"))
print('planted: round_no_band')
