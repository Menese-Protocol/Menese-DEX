"""AC-4: replay the exchange's recorded traces through the Lean step function and compare with TLC's verdicts.

usage: python3 -I replay/replay.py <out dir> [<run dir>...]
       (default: every run under traces/, the recorded trace-validation runs this directory carries)

Each <run dir> is a trace-validation run of the exchange: <dir>/traces/*.jsonl (test/py/tracer.py)
and TLC's verdicts in <dir>/check/result.json (or <dir>/result.json), with the TLC config of each trace in
<dir>/check/work/Tr_<key>.cfg when it is kept. Traces are cut and keyed exactly as test/py/tracecheck.py does
(`norm` and `traces` below are its rule, copied; the file's sha256 is in run-info.txt). Constants a config
does not set take the value of the model version before they existed: TrapFinally FALSE, Dedup TRUE, SearchFirst
FALSE, SearchUnknown FALSE. Pass: for every distinct trace, Lean's verdict and highest matched line equal TLC's.
"""
import glob, hashlib, json, os, re, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(ROOT))
DEFAULTS = {'TrapFinally': 'FALSE', 'Dedup': 'TRUE', 'SearchFirst': 'FALSE', 'SearchUnknown': 'FALSE'}
KEYS = ['W', 'M', 'T', 'MaxTime', 'MaxFaults', 'MaxUpgrades', 'MaxRetakes', 'LateApply', 'Traps', 'NoProofRule',
         'TrapFinally', 'Dedup', 'SearchFirst', 'SearchUnknown']


# ---- test/py/tracecheck.py's rule, copied ----
def norm(kind, raw):
    head = raw.split(':')[0].split(' ')[0]
    if kind == 'pull':
        return head if head in ('queued', 'sending', 'unknown', 'credited', 'failed') else None
    return head if head in ('queued', 'sending', 'unknown', 'paid', 'claim') else None


def traces(trace_dir):
    out = []
    for path in sorted(glob.glob(os.path.join(trace_dir, '*.jsonl'))):
        lines = [json.loads(x) for x in open(path)]
        settings = lines[0]['settings']
        by = {}
        for x in lines[1:]: by.setdefault(x['item'], []).append(x)
        for item, xs in by.items():
            kind = item.split(':')[0]
            t0, seq = xs[0]['t'], []
            for x in xs:
                s = norm(kind, x['raw'])
                if s is None: break
                seq.append((x['t'] - t0, s, x['applied']))
            if seq: out.append({'kind': kind, 'timeout': int(settings['callTimeoutSec']) if settings else 120,
                                'lines': seq})
    return out


def key_of(tr):
    return hashlib.sha256(json.dumps([tr['kind'], tr['timeout'], tr['lines']]).encode()).hexdigest()[:16]


def consts(work, key, res, tr):
    cfg = os.path.join(work, f'Tr_{key}.cfg')
    c = dict(DEFAULTS)
    if os.path.exists(cfg):
        for line in open(cfg):
            m = re.match(r'\s*(\w+)\s*=\s*(\S+)\s*$', line)
            if m: c[m.group(1)] = m.group(2)
        src = 'cfg'
    else:   # the config tracecheck writes from the bounds in result.json
        b = res['bounds']
        c.update({'W': str(b['W']), 'M': str(b['M']), 'T': str(tr['timeout']), 'MaxTime': str(b['W'] + 1),
                  'MaxFaults': str(b['faults']), 'MaxUpgrades': str(b['upgrades']), 'MaxRetakes': str(b['retakes']),
                  'LateApply': 'FALSE', 'Traps': 'TRUE' if b['traps'] else 'FALSE', 'NoProofRule': 'FALSE'})
        src = 'bounds'
    return [c[k] for k in KEYS], src


def main():
    out_dir, dirs = sys.argv[1], sys.argv[2:]
    if not dirs:
        dirs = sorted(os.path.dirname(t) for t in glob.glob(os.path.join(ROOT, 'traces', '*', 'traces'))
                      if os.path.exists(os.path.join(os.path.dirname(t), 'check', 'result.json'))
                      or os.path.exists(os.path.join(os.path.dirname(t), 'result.json')))
    os.makedirs(out_dir, exist_ok=True)
    relp = lambda p: os.path.basename(os.path.abspath(p))   # a run's name
    sha = lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest()
    with open(os.path.join(out_dir, 'run-info.txt'), 'w') as ri:
        ri.write(f"source tree {subprocess.run([os.path.join(ROOT, 'scripts/treehash.sh')], capture_output=True, text=True).stdout.strip()}\n")
        tc = os.path.join(REPO, 'test/py/tracecheck.py')
        if os.path.exists(tc): ri.write(f'test/py/tracecheck.py {sha(tc)}\n')
        for d in dirs:
            m = [os.path.join(d, x, 'Journal.tla') for x in ('check/work', 'work')]
            m = [x for x in m if os.path.exists(x)]
            ri.write(f'{relp(d)}: Journal.tla {sha(m[0])[:16] if m else "not kept"}\n')
    allok = True
    summary = open(os.path.join(out_dir, 'replay.txt'), 'a')
    for d in dirs:
        check = os.path.join(d, 'check') if os.path.isdir(os.path.join(d, 'check')) else d
        res = json.load(open(os.path.join(check, 'result.json')))
        work = os.path.join(check, 'work')
        trs, done = traces(os.path.join(d, 'traces')), {}
        for tr in trs: done.setdefault(key_of(tr), tr)
        inp, meta = [], {}
        for k, tr in done.items():
            c, src = consts(work, k, res, tr)
            meta[k] = src
            inp.append(f'T {k}\nP {" ".join(c)}\nK {tr["kind"]}\n' +
                       ''.join(f'L {t} {s} {a}\n' for t, s, a in tr['lines']) + 'END\n')
        env = dict(os.environ, PATH=os.path.expanduser('~/.elan/bin') + ':' + os.environ['PATH'])
        r = subprocess.run(['nice', '-n', '10', 'lake', 'env', 'lean', '-j2', '--run', 'Main/Replay.lean'], cwd=ROOT,
                           input=''.join(inp), capture_output=True, text=True, env=env)
        got = {}
        for line in r.stdout.splitlines():
            p = line.split()
            if p and p[0] == 'R': got[p[1]] = (p[2], int(p[3]), int(p[4]), int(p[6]))
        rows, ok = [], True
        for k, tr in done.items():
            tlc = res['traces'].get(k)
            lean = got.get(k)
            same = tlc is not None and lean is not None and tlc['verdict'] == lean[0] and tlc['matched'] == lean[1]
            ok &= same
            rows.append({'key': k, 'kind': tr['kind'], 'lines': tr['lines'], 'tlc': tlc and [tlc['verdict'], tlc['matched']],
                         'lean': lean and list(lean), 'same': same, 'constants_from': meta[k]})
        acc = sum(1 for x in rows if x['lean'] and x['lean'][0] == 'accepted')
        rej = [x for x in rows if x['lean'] and x['lean'][0] == 'rejected']
        name = os.path.basename(os.path.abspath(d))
        line = (f'TRACES {name}: distinct {len(rows)}, Lean = TLC on {sum(x["same"] for x in rows)}, accepted {acc}, '
                f'rejected {len(rej)} (at lines {[x["lean"][1] + 1 for x in rej]}) -> {"PASS" if ok else "FAIL"}')
        print(line); summary.write(line + '\n')
        json.dump({'run': relp(d), 'rows': rows, 'stderr': r.stderr[-2000:]}, open(os.path.join(out_dir, f'{name}.json'), 'w'), indent=1)
        allok &= ok
    sys.exit(0 if allok else 1)


if __name__ == '__main__':
    main()
