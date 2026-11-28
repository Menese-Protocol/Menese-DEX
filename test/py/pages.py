"""D-2 to D-4, the paged list queries (docs/TESTS.md, D-2 to D-4).

  python3 test/py/pages.py <run_dir> [page_bytes]          the exchange wasm is XC_WASM, as for every harness
page_bytes is the build's PAGE_BYTES (1,000,000; the probe build of test/probes/page_bytes_small.py has 2,000).

The state: gate 1's setup (test/py/gate1.py, seed 1: 12 tokens and 10 launch tokens, 50 pools, 10 launches,
positions on every pool) with its faults turned off, then 1,200 narrow positions on one fee-500 pool (ticks), and
1,200 swaps from one owner whose output is below the ledger fee (claims). Each list query is read whole and then a
page at a time from start 0, following `next`, at limits 1, 7, 1000 and 10^6. Each paged query's raw reply is
measured in bytes."""
import json, os, sys, time
import gate1 as G
from xc import *

PAGE_ITEMS = 1_000
LIMITS = [1, 7, 1_000, 10 ** 6]
SLACK = 16            # a page's `next` (opt nat, at most 11 bytes) and `total` beside the empty page's


def build_state():
    w = G.setup(1)
    G.faults_off(w)
    e = w.e
    e.settle()
    # ticks: 1,200 positions of nested ranges on one fee-500 pool, two new ticks each
    pid = next(p for p, v in w.pools.items() if v['fee'] == 500)
    tick = e.pool(pid)['tick']; sp = 10
    made = 0
    for k in range(1_200):
        u = w.users[1 + (k % 30)]
        lo = (tick // sp - 1 - k) * sp; hi = (tick // sp + 1 + k) * sp
        r = e.add(u, pid, lo, hi, 10 ** 12, 10 ** 12)
        made += 1 if 'ok' in r else 0
    e.settle()
    # claims: one owner's swaps whose output is below the ledger fee
    owner = w.users[35]
    small = next(p for p, v in w.pools.items() if v['fee'] == 3000)
    t0, t1 = w.pools[small]['t0'], w.pools[small]['t1']
    for k in range(1_200):
        e.swap(owner, t0, 777, [small], t1)
        if k % 100 == 99: e.settle()
    e.settle()
    return w, pid, owner, made


def raw(e, m, *tv):
    e.p.set_anonymous_sender()
    b = e.pic.query(e.x, m, enc(*tv))
    return len(b), dec(b)


def norm(v): return json.dumps(v, sort_keys=True, default=str)


def walk(e, m, lead, limit, page_bytes):
    """every page from 0; returns (items, pages, findings)"""
    items, pages, bad, start, total = [], 0, [], 0, None
    base, _ = raw(e, m, *lead, (Nat, 2 ** 64), (Nat, 1))   # the same reply with no items: its header and fields
    while True:
        n, pg = raw(e, m, *lead, (Nat, start), (Nat, limit))
        pages += 1
        if total is None: total = pg['total']
        if pg['total'] != total: bad.append(f'{m} limit {limit}: total {pg["total"]} at start {start}, {total} at first')
        k = len(pg['items'])
        if k > min(limit, PAGE_ITEMS): bad.append(f'{m} limit {limit}: {k} items at start {start}')
        if k > 1 and n - base > page_bytes + SLACK: bad.append(f'{m} limit {limit}: items {n - base} bytes at start {start}, {k} items')
        nxt = pg['next'][0] if pg['next'] else None
        items += pg['items']
        if nxt is None: break
        if nxt <= start: bad.append(f'{m} limit {limit}: next {nxt} at start {start}'); break
        if k == 0 and m != 'myClaimsPage': bad.append(f'{m} limit {limit}: empty page with next {nxt}'); break
        start = nxt
        if pages > 20_000: bad.append(f'{m} limit {limit}: more than 20,000 pages'); break
    return items, pages, total, bad


def main():
    run_dir = sys.argv[1]; page_bytes = int(sys.argv[2]) if len(sys.argv) > 2 else 1_000_000
    os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    w, tpid, owner, made = build_state()
    e = w.e
    print(f'state: {len(w.pools)} pools, {len(w.launches)} launches, {made} narrow positions ({time.time() - t:.0f}s)', flush=True)
    cases = [
        ('listPools', 'listPoolsPage', [], []),
        ('listLaunches', 'listLaunchesPage', [], []),
        ('listTokens', 'listTokensPage', [], []),
        ('books', 'booksPage', [], []),
        ('myClaims', 'myClaimsPage', [(Prin, owner.to_str())], [(Prin, owner.to_str())]),
        ('poolTicks', 'poolTicksPage', [(Nat, tpid)], [(Nat, tpid)]),
    ]
    p1, p2, rec = [], [], {'pools': len(w.pools), 'launches': len(w.launches), 'narrow_positions': made, 'cases': {}}
    for whole_m, page_m, args, lead in cases:
        n_whole, whole = raw(e, whole_m, *args)
        c = {'whole_items': len(whole), 'whole_bytes': n_whole, 'limits': {}}
        for lim in LIMITS:
            items, pages, total, bad = walk(e, page_m, lead, lim, page_bytes)
            p1 += bad
            same = norm(items) == norm(whole)
            c['limits'][lim] = {'pages': pages, 'items': len(items), 'total': total, 'equal': same}
            if not same: p1.append(f'{page_m} limit {lim}: {len(items)} items paged, {len(whole)} whole, not equal')
            # D-3: the positions count every item of the list; myClaims counts the owner's payouts, paid ones included
            if whole_m != 'myClaims' and total != len(whole): p2.append(f'{page_m}: total {total}, whole list {len(whole)}')
        # past the end, and a start beyond the id bound
        for s in (c['limits'][LIMITS[0]]['total'], 2 ** 64):
            _, pg = raw(e, page_m, *lead, (Nat, s), (Nat, 10))
            if pg['items'] or pg['next']: p2.append(f'{page_m} start {s}: {len(pg["items"])} items, next {pg["next"]}')
        rec['cases'][whole_m] = c
        print(f'  {whole_m}: {len(whole)} items, {n_whole} bytes whole; pages {[c["limits"][l]["pages"] for l in LIMITS]} at limits {LIMITS}', flush=True)
    # D-4: what the state must reach for the lines above to mean anything
    need = {'poolTicks': 2_000, 'myClaims': 1_001, 'listPools': 50, 'listLaunches': 10}
    for k, v in need.items():
        if rec['cases'][k]['whole_items'] < v: p2.append(f'state too small: {k} has {rec["cases"][k]["whole_items"]} items, the lines need {v}')
    if page_bytes < 1_000_000:
        # the probe build: the byte budget must have cut pages below the item cap
        cut = rec['cases']['listLaunches']['limits'][1_000]['pages']
        if cut < 2: p1.append(f'probe: listLaunchesPage at limit 1000 took {cut} page(s); the 2,000-byte budget did not cut it')
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    rec['proof1'], rec['proof2'] = p1, p2
    json.dump(rec, open(os.path.join(run_dir, 'pages.json'), 'w'), indent=1, default=str)
    for x in p1: print('FAIL proof 1:', x)
    for x in p2: print('FAIL proof 2:', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: paged lists, {len(cases)} queries x {len(LIMITS)} limits; '
          f'proof 1 {len(p1)} findings, proof 2 {len(p2)}  ({time.time() - t:.0f}s)')


if __name__ == '__main__':
    main()
