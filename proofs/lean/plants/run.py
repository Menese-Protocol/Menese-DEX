"""AC-2: every plant must break the proof it is planted against.
usage: python3 -I plants/run.py <out dir> [plant names...]
For each plant: apply it to a temporary copy (scripts/plant.sh), build, and read which declarations fail. Pass: the
build fails and a declaration of plants/EXPECT.txt for that plant is among the failures. M6 plants also run m6check
in the copy (a planted transcription should differ from v3ref somewhere)."""
import os, re, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts'))
from paths import rel
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = sys.argv[1]; os.makedirs(out, exist_ok=True)
exp = {l.split()[0]: l.split()[1:] for l in open(os.path.join(ROOT, 'plants/EXPECT.txt')) if l.strip()}
names = sys.argv[2:] or list(exp)
cmd = r'''set -u; export PATH=$HOME/.elan/bin:$PATH; export LEAN_NUM_THREADS=2
scripts/lk.sh build Exchange > build.log 2>&1; echo "BUILD-EXIT $?"
cp build.log "$PLANT_LOG"
grep -E "^error: [^ ]+\.lean:[0-9]+:[0-9]+" build.log | sed -E 's/^error: ([^:]+):([0-9]+):.*/\1 \2/' | sort -u > errs.txt
while read f l; do python3 -I - "$f" "$l" <<'PY'
import re, sys
f, l = sys.argv[1], int(sys.argv[2]); lines = open(f).read().split('\n'); ns = ''
for x in lines:
    m = re.match(r'namespace (\S+)', x)
    if m: ns = m.group(1)
decl = None
for i in range(min(l, len(lines)) - 1, -1, -1):
    m = re.match(r'(?:@\[[^\]]*\] )?(?:theorem|lemma|def|structure|noncomputable def) (\S+)', lines[i])
    if m: decl = m.group(1); break
print('FAILED', ns + '.' + decl if decl else f + ':' + str(l))
PY
done < errs.txt
if [ "${M6CHECK:-0}" = 1 ]; then
  scripts/lk.sh build m6check > m6b.log 2>&1 && (nice -n 10 python3 -I m6check/vectors.py 4 | nice -n 10 .lake/build/bin/m6check) || echo "M6CHECK build failed"
fi'''
allok = True
summary = open(os.path.join(out, 'plants.txt'), 'a')
for n in names:
    env = dict(os.environ, M6CHECK='1' if n.startswith('Q') else '0',
               PLANT_LOG=os.path.abspath(os.path.join(out, f'{n}.build.log')))
    r = subprocess.run(['scripts/plant.sh', f'plants/{n}.patch', 'bash', '-c', cmd], cwd=ROOT, capture_output=True, text=True, env=env)
    o = r.stdout
    if os.path.exists(env['PLANT_LOG']):
        lg = open(env['PLANT_LOG']).read(); open(env['PLANT_LOG'], 'w').write(rel(lg))
    exitl = re.search(r'BUILD-EXIT (\d+)', o)
    failed = sorted(set(re.findall(r'FAILED (\S+)', o)))
    m6 = re.search(r'M6CHECK .*', o)
    ok = bool(exitl) and exitl.group(1) != '0' and any(f in exp[n] for f in failed)
    line = f'PLANT {n}: build exit {exitl.group(1) if exitl else "?"}, failing {failed}, expected one of {exp[n]}' + \
           (f'; {m6.group(0)}' if m6 else '') + f' -> {"RED AS REQUIRED" if ok else "FAIL"}'
    print(line, flush=True); summary.write(line + '\n'); summary.flush()
    open(os.path.join(out, f'{n}.log'), 'w').write(rel(o + '\n--- stderr ---\n' + r.stderr))
    allok &= ok
print(f'PLANTS {"OK" if allok else "FAIL"}: {sum(1 for _ in names)} run')
sys.exit(0 if allok else 1)
