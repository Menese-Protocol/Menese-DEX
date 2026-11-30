"""The bounded state reads (docs/TESTS.md: SJ-1, SJ-2, SJ-6).

  python3 test/py/statepages.py <run_dir> <candidate wasm> <reference wasm> [max_positions=5000]
The reference build is the candidate with stateText put back beside the pages (test/plants/wholeread.py); it is
test only. One pool, positions added in steps (each addLiquidity makes one position, on a range of its own), with and
without 300 swaps after each step's adds, so the ticks crossed and the positions under them carry fee growth.

- SJ-1, on the reference build: at every step while stateText answers, the pages of sections 0 to 5, read in order
  at take 1, 7, 200 and 500, equal stateText byte for byte. The first difference names its step, take and character.
- SJ-2, on the candidate: at every step (with swaps) up to max_positions, every page at take 200 answers. The largest
  page in bytes is written. On the reference build the step where stateText is first refused is written too.
- SJ-6, on the candidate: section 6 gives empty text and no next; an after past a section's end gives empty text and
  no next; take 0 is read as 1 and take 10^6 as 500 (each compared with the page it must equal)."""
import json, os, random, sys, time
from xc import *
from load11 import open_pair

LP = who(1901)
US = [who(1902 + i) for i in range(40)]
STEPS = (250, 500, 1000, 2000, 3000, 4000, 5000)
P1, P2 = [], []


def f1(x): P1.append(x); print('  P1', x[:300], flush=True)
def f2(x): P2.append(x); print('  P2', x[:300], flush=True)


def page(e, k, after, take): return e.q(e.x, 'stateTextPage', (Nat, k), (Opt(Nat), after), (Nat, take))


def world(wasm):
    e = Env(2, [LP] + US, exchange_wasm=wasm)
    t0, t1 = e.ledgers
    r = open_pair(e, LP, t0, t1, 3000, -887220, 887220, 10 ** 12, 10 ** 12); assert 'ok' in r, r
    e.settle()
    return e, t0, t1, e.q(e.x, 'listPools')[0]['id']


def grow(e, t0, t1, pid, made, step, swaps):
    while made < step:
        u = US[made % len(US)]; k = made % 4000
        r = e.call(u, e.x, 'addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': -60 * (k + 1), 'upper': 60 * (k + 1), 'amount0': 10 ** 6,
                                                      'amount1': 10 ** 6, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
        if 'ok' not in r: raise AssertionError(f'add {made}: {str(r)[:200]}')
        made += 1
    rng = random.Random(step)
    for k in range(swaps):
        u = US[k % len(US)]; a, b = (t0, t1) if k % 2 == 0 else (t1, t0)
        e.swap(u, a, rng.randint(10 ** 9, 2 * 10 ** 11), [pid], b)
    e.settle()
    return made


def pages_all(e, take):
    """every page of sections 0 to 5 at this take: (text, pages, largest page bytes); raises on a refused page"""
    out, n, big = [], 0, 0
    for k in range(6):
        after = []
        while True:
            r = page(e, k, after, take); out.append(r['text']); n += 1; big = max(big, len(r['text'].encode()))
            if not r['next']: break
            after = [r['next'][0]]
    return ''.join(out), n, big


def sj1(ref, top, swaps, info):
    e, t0, t1, pid = world(ref)
    made, rows = 1, []
    for step in STEPS:
        if step > top: break
        made = grow(e, t0, t1, pid, made, step, swaps)
        try: whole = e.q(e.x, 'stateText')
        except Exception as ex:
            rows.append({'positions': made, 'stateText': 'refused at the limit' if 'exceeded the limit' in str(ex) else str(ex)[:120]})
            print('  SJ-1 ' + json.dumps(rows[-1]), flush=True); break
        row = {'positions': made, 'swaps_per_step': swaps, 'stateText_bytes': len(whole.encode()), 'equal_at_take': []}
        for take in (1, 7, 200, 500):
            txt, n, _ = pages_all(e, take)
            if txt == whole: row['equal_at_take'].append(take)
            else:
                i = next((j for j, (a, b) in enumerate(zip(txt, whole)) if a != b), min(len(txt), len(whole)))
                f2(f'SJ-1 swaps {swaps}, {made} positions, take {take}: pages differ from stateText at character {i} of {len(whole)}: '
                   f'{txt[i:i + 60]!r} / {whole[i:i + 60]!r}')
        rows.append(row); print('  SJ-1 ' + json.dumps(row), flush=True)
    info[f'sj1_swaps_{swaps}'] = rows
    if not any(r.get('equal_at_take') for r in rows): f2(f'SJ-1 swaps {swaps}: no step compared')


def sj2(cand, top, info):
    e, t0, t1, pid = world(cand)
    made, rows = 1, []
    for step in STEPS:
        if step > top: break
        made = grow(e, t0, t1, pid, made, step, 300)
        try:
            txt, n, big = pages_all(e, 200); row = {'positions': made, 'pages': n, 'largest_page_bytes': big, 'total_bytes': len(txt.encode()), 'answered': True}
        except Exception as ex:
            row = {'positions': made, 'answered': False, 'error': str(ex)[:200]}
            f1(f'SJ-2 at {made} positions: a page at take 200 did not answer: {str(ex)[:200]}')
        rows.append(row); print('  SJ-2 ' + json.dumps(row), flush=True)
        if not row['answered']: break
    info['sj2'] = rows
    sj6(e, info)


def sj6(e, info):
    res = {}
    r = page(e, 6, [], 200); res['section_6'] = r
    if r['text'] != '' or r['next']: f1(f'SJ-6 section 6 gave {str(r)[:120]}')
    for k in range(6):
        n, after = 0, []
        while True:
            q = page(e, k, after, 500); n += 1
            if not q['next']: break
            after = [q['next'][0]]
        end = (after[0] if after else 0) + 10 ** 6
        r = page(e, k, [end], 200); res[f'past_end_{k}'] = r
        if (k != 3 and r['text'] != '') or r['next']: f1(f'SJ-6 section {k} after {end}: {str(r)[:120]}')
        if k == 3 and r['text'] != '': f1(f'SJ-6 section 3 after {end}: {str(r)[:120]}')
    for k in range(6):
        a, b = page(e, k, [], 0), page(e, k, [], 1)
        if a != b: f1(f'SJ-6 section {k}: take 0 {str(a)[:100]} differs from take 1 {str(b)[:100]}')
        a, b = page(e, k, [], 10 ** 6), page(e, k, [], 500)
        if a != b: f1(f'SJ-6 section {k}: take 10^6 differs from take 500')
    info['sj6'] = {k: str(v)[:200] for k, v in res.items()}
    print('  SJ-6 ' + json.dumps(info['sj6'])[:600], flush=True)


def main():
    run_dir, cand, ref = sys.argv[1], sys.argv[2], sys.argv[3]
    top = int(sys.argv[4]) if len(sys.argv) > 4 else 5000
    os.makedirs(run_dir, exist_ok=True)
    t = time.time(); info = {'candidate': cand, 'reference': ref}
    try:
        sj1(ref, top, 0, info)
        sj1(ref, top, 300, info)
        sj2(cand, top, info)
    except Exception as ex:
        import traceback; traceback.print_exc(); f1(f'exception {type(ex).__name__}: {str(ex)[:300]}')
    info['proof1'], info['proof2'] = P1, P2
    json.dump(info, open(os.path.join(run_dir, 'statepages.json'), 'w'), indent=1, default=str)
    ok = not P1 and not P2
    print(f'RESULT {"PASS" if ok else "FAIL"}: SJ-1, SJ-2, SJ-6; findings {len(P1)} + {len(P2)}  ({time.time() - t:.0f}s)')


if __name__ == '__main__':
    main()
