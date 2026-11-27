"""The trapped continuation (docs/TESTS.md, 5-1 to 5-4).

  python3 test/py/ml21_finally.py <mode> <plant.wasm> <run_dir>
modes:
  every   the ML-21 plant (every 777-unit pull traps after the reply): never "sending" in the 3 sweeps after the trap;
          past the dedupe window the window path credits the pull (5-1 proof 2)
  first   a 777-unit pull traps on its first attempt only (after the reply, or after verifyBlock): never "sending" in the
          3 sweeps after the trap; credited 777 within 160 sweeps (5-1, 5-3; the row's 900 s busy mark,
          docs/TESTS.md); on a module without the outer finally the same must stay "sending" (5-4)
  leg     every leg traps on its first attempt: the swap's output leg never "sending" in the 3 sweeps after the trap, and
          "paid" with one block and no claim within 20 sweeps (5-2)
A sweep is 6 s of time and two rounds of messages. Prints PASS or FAIL lines and a RESULT
line; the expectation for the 5-4 run (red) is read from the RESULT line by the person reading it, not inverted here."""
import json, os, sys, time
from xc import *
import blockcheck as BC

Q96 = 2 ** 96
FEE = 10_000
WINDOW_NS = 86_400_000_000_000 - 600_000_000_000   # src/Exchange.mo WINDOW - MARGIN


def sweep(e):
    e.p.advance_time(6 * 10 ** 9); e.run(2)


def setup(w):
    LP, U = who(895), who(896)
    e = Env(2, [LP, U], exchange_wasm=w)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    e.settle()
    pid = e.q(e.x, 'listPools')[0]['id']
    return e, U, t0, t1, pid


def newest_row(e):
    n = e.q(e.x, 'rowCount')
    return next(i for i in range(n - 1, -1, -1) if e.q(e.x, 'getRow', (Nat, i)))


def memo_blocks(by_memo, tok, kind, iid):
    return len(by_memo.get((tok.to_str(), kind, iid), []))


def run_pull(mode, w):
    e, U, t0, t1, pid = setup(w)
    b0 = e.bal(t0, U)
    try: reply = str(e.swap(U, t0, 777, [pid], t1))[:200]
    except Exception as x: reply = 'rejected: ' + str(x)[:200]
    rid = newest_row(e)
    pulls = lambda: e.q(e.x, 'getPulls', (Nat, rid))
    p0 = pulls()[0]
    out = {'mode': mode, 'reply': reply, 'row': rid, 'pull': p0['id'], 'after_reply': p0['state'], 'reads': []}
    p1, p2 = [], []
    for _ in range(3):
        sweep(e)
        st = pulls()[0]['state']; out['reads'].append(st)
        if st == 'sending': p1.append(f'pull "sending" in the 3 sweeps after the trap: {out["reads"]}')
    if mode == 'every':
        e.p.advance_time(WINDOW_NS + 10 ** 9); e.run(2)
        n = 0
        while n < 50 and not pulls()[0]['state'].startswith('credited'):
            sweep(e); n += 1
        out['sweeps_past_window'] = n
    else:
        # the row's busy mark set by the trapped call holds for 900 s (docs/TESTS.md, 5-1): 160 sweeps
        n = 0
        while n < 160 and not pulls()[0]['state'].startswith('credited'):
            sweep(e); n += 1
        out['sweeps_to_credit'] = n
    e.settle()
    p = pulls()[0]
    out.update({'end': p['state'], 'attempts': p.get('attempts'), 'paid': b0 - e.bal(t0, U), 'openWork': e.q(e.x, 'openWork'),
                'books_ok': e.books_ok()})
    if not p['state'].startswith('credited'): p1.append(f'pull ends "{p["state"]}", not credited')
    if p['amount'] != 777: p1.append(f'pull amount {p["amount"]}')
    if out['paid'] < 777 + FEE: p1.append(f'payer down {out["paid"]}, expected at least 777 + fee (and its output back)')
    if not out['books_ok']: p1.append(f'books differ {e.books_check()}')
    # a 777-unit swap's output is below the ledger fee: its leg is a claim, owed to the user, and counts in openWork
    claims = e.q(e.x, 'myClaims', (Prin, U.to_str()))
    row_legs = [g['state'] for g in e.q(e.x, 'getRow', (Nat, rid))[0]['legs']]
    out['claims'] = len(claims); out['row_legs'] = row_legs
    if pl_open(out['openWork']) != (0, len(claims)): p1.append(f'open work {out["openWork"]}, claims listed {len(claims)}')
    bad = [st for st in row_legs if not (st.startswith('paid') or st == 'claim: below the ledger fee')]
    if bad: p1.append(f'row legs not paid or a below-fee claim: {row_legs}')
    found, by_memo = BC.reconcile(e)
    nb = memo_blocks(by_memo, t0, BC.PULL, p['id'])
    out['blocks_with_pull_memo'] = nb
    if nb != 1: p2.append(f'{nb} blocks with the pull memo')
    p2 += found
    return out, p1, p2


def run_leg(w):
    e, U, t0, t1, pid = setup(w)
    try: reply = str(e.swap(U, t0, 10 ** 8, [pid], t1))[:200]
    except Exception as x: reply = 'rejected: ' + str(x)[:200]
    rid = newest_row(e)
    legs = lambda: e.q(e.x, 'getRow', (Nat, rid))[0]['legs']
    out_leg = lambda: [g for g in legs() if g['token'].to_str() == t1.to_str()]
    out = {'mode': 'leg', 'reply': reply, 'row': rid, 'reads': []}
    p1, p2 = [], []
    for _ in range(3):
        sweep(e)
        st = [g['state'] for g in out_leg()]; out['reads'].append(st)
        if 'sending' in st: p1.append(f'output leg "sending" in the 3 sweeps after the trap: {out["reads"]}')
    n = 0
    while n < 20 and not all(g['state'].startswith('paid') for g in out_leg() or [{'state': ''}]):
        sweep(e); n += 1
    out['sweeps_to_paid'] = n
    e.settle()
    gs = out_leg()
    out.update({'end': [g['state'] for g in gs], 'openWork': e.q(e.x, 'openWork'), 'books_ok': e.books_ok(),
                'claims': len(e.q(e.x, 'myClaims', (Prin, U.to_str())))})
    if len(gs) != 1 or not gs[0]['state'].startswith('paid'): p1.append(f'output leg ends {out["end"]}')
    if out['claims']: p1.append(f'{out["claims"]} claims')
    if not out['books_ok']: p1.append(f'books differ {e.books_check()}')
    if pl_open(out['openWork']) != (0, 0): p1.append(f'open work {out["openWork"]}')
    found, by_memo = BC.reconcile(e)
    if gs:
        nb = memo_blocks(by_memo, t1, BC.PAY, gs[0]['id']); out['blocks_with_leg_memo'] = nb
        if nb != 1: p2.append(f'{nb} blocks with the output leg memo')
    p2 += found
    p2 += [f'memo {k} in {len(v)} blocks' for k, v in by_memo.items() if len(v) > 1]
    return out, p1, p2


if __name__ == '__main__':
    mode, w, run_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    try:
        out, p1, p2 = run_leg(w) if mode == 'leg' else run_pull(mode, w)
    except Exception as ex:
        import traceback; traceback.print_exc()
        out, p1, p2 = {'mode': mode}, [f'exception {type(ex).__name__}: {str(ex)[:300]}'], []
    out['proof1'], out['proof2'] = p1, p2
    print(json.dumps(out, indent=1, default=str))
    ok = not p1 and not p2
    print(f'RESULT {"PASS" if ok else "FAIL"}: {mode}; proof1 findings {len(p1)}; proof2 findings {len(p2)}  ({time.time() - t:.0f}s)')
    json.dump(out, open(os.path.join(run_dir, 'ml21_finally.json'), 'w'), indent=1, default=str)
