"""Check recorded traces (test/py/tracer.py) against proofs/tla/JournalTrace.tla with TLC.

usage: python3 test/py/tracecheck.py <trace dir> <out dir> [--faults N] [--upgrades N] [--retakes N] [--traps]
Every item of every trace file becomes one trace; identical traces are checked once. Writes <out dir>/result.json
and prints one line per distinct trace. Exit 0 when every trace is accepted, 1 when any is rejected, 2 on a TLC
error. A rejected trace is reported with the highest line matched, so the first line no behaviour allows is the
next one.
States outside the model end a trace before that line, and are counted: a leg merged into a claim or returned to
the DAO book (the model's leg ends at claim or paid).
"""
import argparse, glob, hashlib, json, os, re, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _home():
    """the checkout that holds proofs/tla and tools/tla: this tree, or the one its .build link points into (a tree
    composed by stage/compose.sh holds build.sh, src, docs, test and stage only)"""
    if os.path.isdir(os.path.join(ROOT, 'proofs/tla')): return ROOT
    b = os.path.join(ROOT, '.build')
    return os.path.dirname(os.path.realpath(b)) if os.path.islink(b) else ROOT


HOME = _home()
TLA = os.path.join(HOME, 'proofs/tla')
JAR = os.path.join(HOME, 'tools/tla/tla2tools.jar')
# constants of newer model versions, set to the build's behaviour when the model declares them: the outer finally of
# each attempt (version 3), a ledger that refuses a repeat and the search before a repeat after doubt (version 4),
# and the search before a repeat of every outcome not proven (version 4.2, Finding F-2)
NEWER = (('TrapFinally', 'TRUE'), ('Dedup', 'TRUE'), ('SearchFirst', 'TRUE'), ('SearchUnknown', 'TRUE'))


def declared():
    import re
    src = open(os.path.join(TLA, 'Journal.tla')).read()
    block = src[src.index('CONSTANTS'):src.index('ASSUME')]
    return {n for n, _ in NEWER if re.search(r'\b' + n + r'\b', block)}
WINDOW, MARGIN = 86_400, 600   # Exchange.mo WINDOW and MARGIN, in seconds
MIN_FREE_GB = 5                # no TLC run starts with less free disk than this


def norm(kind, raw):
    head = raw.split(':')[0].split(' ')[0]
    if kind == 'pull':
        return head if head in ('queued', 'sending', 'unknown', 'credited', 'failed') else None
    return head if head in ('queued', 'sending', 'unknown', 'paid', 'claim') else None


def traces(trace_dir):
    out, outside = [], {}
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
                if s is None:
                    outside[x['raw'].split(' ')[0]] = outside.get(x['raw'].split(' ')[0], 0) + 1
                    break
                seq.append((x['t'] - t0, s, x['applied']))
            if seq: out.append({'file': os.path.basename(path), 'item': item, 'kind': kind,
                                'timeout': int(settings['callTimeoutSec']) if settings else 120,
                                'timeout_assumed': not settings, 'lines': seq})
    return out, outside


def module(name, seq):
    body = ',\n    '.join(f'[t |-> {t}, st |-> "{s}", applied |-> {a}]' for t, s, a in seq)
    return f'---- MODULE {name} ----\nEXTENDS JournalTrace\nTraceVal == <<\n    {body} >>\n====\n'


def cfg(kind, timeout, a):
    return '\n'.join([
        'CONSTANTS',
        f'    Pulls = {{{"it" if kind == "pull" else ""}}}', f'    Legs = {{{"it" if kind == "leg" else ""}}}', '    I = it',
        f'    W = {WINDOW}', f'    M = {MARGIN}', f'    T = {timeout}', f'    MaxTime = {WINDOW + 1}',
        f'    MaxFaults = {a.faults}', f'    MaxUpgrades = {a.upgrades}', f'    MaxRetakes = {a.retakes}',
        '    LateApply = FALSE', f'    Traps = {"TRUE" if a.traps else "FALSE"}', '    NoProofRule = FALSE', '    TrapFinally = TRUE',
        *[f'    {n} = {v}' for n, v in NEWER if n in declared()],
        '    Trace <- TraceVal', 'INIT TraceInit', 'NEXT TraceNext', 'INVARIANT Unmatched', ''])


def check(work, tr, a):
    free = shutil.disk_usage(work).free // 2 ** 30
    if free < MIN_FREE_GB: raise SystemExit(f'stopped: {free} GB free, below {MIN_FREE_GB} GB, before trace {tr["item"]}')
    key = hashlib.sha256(json.dumps([tr['kind'], tr['timeout'], tr['lines']]).encode()).hexdigest()[:16]
    name = f'Tr_{key}'
    open(os.path.join(work, name + '.tla'), 'w').write(module(name, tr['lines']))
    open(os.path.join(work, name + '.cfg'), 'w').write(cfg(tr['kind'], tr['timeout'], a))
    r = subprocess.run(['java', '-XX:+UseSerialGC', '-XX:CICompilerCount=2', '-Xmx1g', '-cp', JAR, 'tlc2.TLC', '-deadlock',
                        '-metadir', os.path.join(work, 'states', name), '-config', name + '.cfg', name + '.tla'],
                       cwd=work, capture_output=True, text=True, timeout=1800)
    shutil.rmtree(os.path.join(work, 'states', name), ignore_errors=True)
    out = r.stdout + r.stderr
    matched = max([int(m) for m in re.findall(r'<<"matched", (\d+)>>', out)] or [0])
    if 'Invariant Unmatched is violated' in out: verdict = 'accepted'
    elif 'No error has been found' in out: verdict = 'rejected'
    else: verdict = 'error'
    states = re.search(r'([\d,]+) distinct states found', out)
    return key, {'verdict': verdict, 'matched': matched, 'of': len(tr['lines']),
                 'states': states.group(1) if states else None, 'tlc_tail': out[-1500:] if verdict == 'error' else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('trace_dir'); ap.add_argument('out_dir')
    ap.add_argument('--faults', type=int, default=2); ap.add_argument('--upgrades', type=int, default=1)
    ap.add_argument('--retakes', type=int, default=1); ap.add_argument('--traps', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    work = os.path.join(a.out_dir, 'work')
    os.makedirs(work, exist_ok=True)
    for f in ('Journal.tla', 'JournalTrace.tla'): shutil.copy(os.path.join(TLA, f), work)
    trs, outside = traces(a.trace_dir)
    done, items = {}, {}
    for tr in trs:
        key = hashlib.sha256(json.dumps([tr['kind'], tr['timeout'], tr['lines']]).encode()).hexdigest()[:16]
        items.setdefault(key, []).append(f"{tr['file']}:{tr['item']}")
        if key not in done:
            done[key] = check(work, tr, a)[1]
            done[key]['lines'] = tr['lines']; done[key]['kind'] = tr['kind']
            print(key, tr['kind'], done[key]['verdict'], f"{done[key]['matched']}/{done[key]['of']}",
                  'states', done[key]['states'], ' '.join(s for _, s, _ in tr['lines']), flush=True)
    res = {'bounds': {'faults': a.faults, 'upgrades': a.upgrades, 'retakes': a.retakes, 'traps': a.traps,
                      'W': WINDOW, 'M': MARGIN},
           'timeout_assumed_120s_for': sorted({t['file'] for t in trs if t['timeout_assumed']}),
           'items': len(trs), 'distinct': len(done), 'outside_model_ends': outside,
           'accepted': sum(1 for v in done.values() if v['verdict'] == 'accepted'),
           'rejected': {k: v for k, v in done.items() if v['verdict'] == 'rejected'},
           'errors': {k: v for k, v in done.items() if v['verdict'] == 'error'},
           'items_of': {k: v[:20] for k, v in items.items()}, 'traces': done}
    json.dump(res, open(os.path.join(a.out_dir, 'result.json'), 'w'), indent=1)
    print(f"items {len(trs)} distinct {len(done)} accepted {res['accepted']} rejected {len(res['rejected'])} errors {len(res['errors'])}")
    sys.exit(2 if res['errors'] else 1 if res['rejected'] else 0)


if __name__ == '__main__':
    main()
