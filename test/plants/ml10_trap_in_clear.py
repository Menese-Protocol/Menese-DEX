"""Plant for ML-10 (docs/TESTS.md, lessons batch 3): in a copy of the exchange source,
clearing the round of any pool at the 0.05% fee level (fee 500) traps. Never applied to src.
Usage: python3 test/plants/ml10_trap_in_clear.py <tree>"""
import os, re, sys
p = os.path.join(sys.argv[1], 'src/Exchange.mo')
s = open(p).read()
m = re.search(r'  func clearRound\(pid : Nat\)[^{]*\{\n', s)
if not m: sys.exit('ml10 plant: clearRound(pid : Nat) not found')
s = s[:m.end()] + '    if (switch (Map.get(pools, Nat.compare, pid)) { case (?x) x.pool.fee == 500; case null false }) Runtime.trap("planted: ML-10");\n' + s[m.end():]
open(p, 'w').write(s)
print('ML-10 plant applied to', p)
