"""Plant for ML-21 (docs/TESTS.md, lessons batch 2): in a copy of the exchange source, the pull
continuation traps when the pull amount is 777 units, after the ledger's reply and before the next await.
Never applied to src. Usage: python3 test/plants/ml21_trap_after_pull.py <tree>  (patches <tree>/src/Exchange.mo)"""
import os, sys
p = os.path.join(sys.argv[1], 'src/Exchange.mo')
s = open(p).read()
i = s.index('func pullOnce(p : Pull)')
j = s.index('    switch reply {\n', i)
s = s[:j] + '    if (p.amount == 777) Runtime.trap("planted: ML-21");\n' + s[j:]
open(p, 'w').write(s)
print('ML-21 plant applied to', p)
