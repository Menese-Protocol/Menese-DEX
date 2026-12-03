"""Parse `#print axioms` output: every listed theorem must depend only on propext, Classical.choice, Quot.sound.
usage: python3 -I scripts/axioms.py THEOREMS.txt <lean output>"""
import re, sys
OK = {'propext', 'Classical.choice', 'Quot.sound'}
names = [l.strip() for l in open(sys.argv[1]) if l.strip()]
out = open(sys.argv[2]).read()
bad = []
for n in names:
    m = re.search(r"'" + re.escape(n) + r"' depends on axioms: \[([^\]]*)\]", out)
    m0 = re.search(r"'" + re.escape(n) + r"' does not depend on any axioms", out)
    if m:
        ax = {a.strip() for a in m.group(1).split(',') if a.strip()}
        if not ax <= OK: bad.append((n, sorted(ax - OK)))
    elif not m0:
        bad.append((n, ['no #print axioms output']))
if bad:
    for n, a in bad: print(f'AXIOMS FAIL {n}: {a}')
    sys.exit(1)
print(f'AXIOMS OK: {len(names)} theorems, only propext Classical.choice Quot.sound')
