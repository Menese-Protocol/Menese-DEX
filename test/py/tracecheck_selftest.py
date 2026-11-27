"""TV-0 (docs/TESTS.md, trace validation): tracecheck.py on hand-written traces with known verdicts.
usage: python3 test/py/tracecheck_selftest.py <out dir>     (cases: test/tv/selftest-cases.json)"""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
out = sys.argv[1]
cases = json.load(open(os.path.join(HERE, '../tv/selftest-cases.json')))
tdir = os.path.join(out, 'traces'); os.makedirs(tdir, exist_ok=True)
for name, (kind, lines, _, _) in cases.items():
    with open(os.path.join(tdir, f'{name}.jsonl'), 'w') as f:
        f.write(json.dumps({'exchange': 'synthetic', 'settings': {'callTimeoutSec': 120}}) + '\n')
        for t, raw, applied in lines:
            f.write(json.dumps({'item': f'{kind}:1', 'token': 'synthetic', 't': t, 'raw': raw, 'applied': applied}) + '\n')
subprocess.run([sys.executable, os.path.join(HERE, 'tracecheck.py'), tdir, os.path.join(out, 'check')])
res = json.load(open(os.path.join(out, 'check', 'result.json')))
fails = []
for name, (kind, lines, want, want_matched) in cases.items():
    key = next(k for k, v in res['items_of'].items() if f'{name}.jsonl:{kind}:1' in v)
    got = res['traces'][key]
    ok = got['verdict'] == want and (want_matched is None or got['matched'] == want_matched)
    print(('PASS' if ok else 'FAIL'), name, 'want', want, want_matched, 'got', got['verdict'], got['matched'], 'states', got['states'])
    if not ok: fails.append(name)
print('TV-0', 'PASS' if not fails else f'FAIL {fails}')
sys.exit(1 if fails else 0)
