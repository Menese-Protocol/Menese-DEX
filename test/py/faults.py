"""Gate 8: failure injection at every await, with an independent check from the ledgers' blocks.

  python3 test/py/faults.py <run_dir> [scenarios=30] [permille=350] [seed=20261126]
"""
import os, sys, json, random, time
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import blockcheck as BC

E = 10 ** 8
MODES = [{'rejectBefore': None}, {'applyThenReject': None}, {'applyThenErr': None}, {'okWithoutApply': None}, {'dupLie': None},
         {'errBusy': None}, {'delay': 3}, {'errGeneric': None}, {'applyThenFalseErr': None}]
METHODS = ['icrc2_transfer_from', 'icrc1_transfer', 'icrc3_get_blocks']


def scenario(seed, permille, n_small=16, n_large=3, n_add=4, n_remove=3, n_collect=2):
    rng = random.Random(seed)
    lp0 = who(100)
    traders = [who(110 + i) for i in range(n_small + n_large)]
    adders = [who(140 + i) for i in range(n_add)]
    lps = [who(160 + i) for i in range(n_remove + n_collect)]
    e = Env(2, [lp0] + traders + adders + lps)
    t0, t1 = e.ledgers
    e.open_pool(lp0, 3000, 2 ** 96, -887220, 887220, 20000 * E, 20000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    pos = {}
    for u in lps:
        c = rng.randint(-20, 20) * 60
        r = e.add(u, pid, c - 1200, c + 1200, 300 * E, 300 * E); pos[u.to_str()] = pos_id(r['ok'])
    for _ in range(4): e.swap(lp0, t0, 50 * E, [pid], t1); e.swap(lp0, t1, 50 * E, [pid], t0)
    e.settle()
    mseed = rng.randrange(2 ** 32)
    for i, l in enumerate(e.ledgers):
        e.call(GOV, l, 'setRandomFaults', (Nat, mseed + i), (Nat, permille), (Vec(Mode), MODES), (Vec(Text), METHODS))
    asks = []  # (person, kind, msg, tin, tout)
    for k, u in enumerate(traders):
        z = rng.random() < 0.5
        amt = (rng.randint(1, 20) if k < n_small else rng.randint(400, 900)) * E
        tin, tout = (t0, t1) if z else (t1, t0)
        asks.append((u, 'swap', e.submit(u, e.x, 'swap', (SwapArgs, e.swap_args(u, tin, amt, [pid], tout))), tin, tout))
    for u in adders:
        c = rng.randint(-20, 20) * 60
        asks.append((u, 'add', e.submit(u, e.x, 'addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': c - 600, 'upper': c + 600,
                     'amount0': rng.randint(10, 200) * E, 'amount1': rng.randint(10, 200) * E, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []})), None, None))
    for i, u in enumerate(lps):
        if i < n_remove: asks.append((u, 'remove', e.submit(u, e.x, 'removeLiquidity', (Nat, pos[u.to_str()]), (Opt(Nat), []), (Opt(Account), [])), None, None))
        else: asks.append((u, 'collect', e.submit(u, e.x, 'collectFees', (Nat, pos[u.to_str()]), (Opt(Account), [])), None, None))
    rng.shuffle(asks)
    replies = {}
    for it in range(300):
        e.p.advance_time(3 * 10 ** 9); e.run(2)
        for k, (u, kind, m, _, _) in enumerate(asks):
            if k not in replies:
                st = e.status(m)
                if st is not None: replies[k] = st
        if len(replies) == len(asks) and it > 20:
            w = e.q(e.x, 'openWork')
            if w['pulls'] == 0 and w['legs'] == 0 and e.q(e.x, 'getRound', (Nat, pid)) == []: break
    # faults off; the sweeper finishes what is left (claims retry on their own)
    for l in e.ledgers: e.call(GOV, l, 'setRandomFaults', (Nat, 0), (Nat, 0), (Vec(Mode), []), (Vec(Text), []))
    for _ in range(200):
        e.p.advance_time(6 * 10 ** 9); e.run(3)
        w = e.q(e.x, 'openWork')
        if w['pulls'] == 0 and w['legs'] == 0 and e.q(e.x, 'getRound', (Nat, pid)) == []: break
    # proof 1: the exchange's own view
    p1 = []
    if len(replies) != len(asks): p1.append(f'{len(asks) - len(replies)} requests never answered')
    for m, st in replies.items():
        if isinstance(st, dict) and 'reject' in st: p1.append(f'request rejected: {st["reject"][:120]}')
    w = e.q(e.x, 'openWork')
    if w['pulls'] or w['legs']: p1.append(f'open work left {w}')
    if not e.books_ok(): p1.append(f'books differ from ledger balances {e.books_check()}')
    if not all(a for _, a in e.q(e.x, 'audits')): p1.append('pool audit failed')
    # proof 2: the ledgers' blocks
    p2, by_memo = BC.reconcile(e)
    outcomes = {}
    for u, kind, m, tin, tout in asks:
        if kind == 'swap':
            o = BC.outcome(e, u, tin, tout, by_memo)
            outcomes[o.split(':')[0]] = outcomes.get(o.split(':')[0], 0) + 1
            if o.startswith('mixed'): p2.append(f'person {u.to_str()[:8]}: {o}')
    claims = sum(len(e.q(e.x, 'myClaims', (Prin, u.to_str()))) for u, *_ in asks)
    faults = sum(e.q(l, 'callCount', (Text, mth)) for l in e.ledgers for mth in METHODS)
    return {'seed': seed, 'requests': len(asks), 'answered': len(replies), 'ledger_calls': faults, 'claims_left': claims,
            'swap_outcomes': outcomes, 'proof1': p1, 'proof2': p2}


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    pm = int(sys.argv[3]) if len(sys.argv) > 3 else 350
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 20261126
    t = time.time(); rep = []
    for i in range(n):
        try: r = scenario(seed + i, pm)
        except Exception as ex:
            import traceback; traceback.print_exc()
            r = {'seed': seed + i, 'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': ['not run']}
        rep.append(r)
        print(f"scenario {i} seed {seed + i}: proof1 {len(r['proof1'])} findings, proof2 {len(r['proof2'])} findings; "
              f"outcomes {r.get('swap_outcomes')}; claims left {r.get('claims_left')}; ledger calls {r.get('ledger_calls')}", flush=True)
        for f in (r['proof1'] + r['proof2'])[:5]: print('   ', f, flush=True)
    f1 = sum(len(r['proof1']) for r in rep); f2 = sum(len(r['proof2']) for r in rep)
    ok = f1 == 0 and f2 == 0
    print(f'RESULT {"PASS" if ok else "FAIL"}: {n} scenarios, faults at {pm} per 1000 calls; proof1 findings {f1}; proof2 findings {f2}  ({time.time() - t:.0f}s)')
    json.dump({'pass': ok, 'scenarios': rep}, open(os.path.join(run_dir, 'faults.json'), 'w'), indent=1, default=str)
