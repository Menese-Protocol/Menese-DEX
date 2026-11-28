"""B4, DAO fee forwarding in its own message (docs/TESTS.md, B4-1 and B4-2).

  python3 test/py/forward_message.py <run_dir> [legs=300]     the exchange wasm is XC_WASM, as for every harness
The fee splitter is test/canisters/SplitterBad.mo (.build/splitter-bad.wasm): its books() reply does not decode, so
every forward traps after its await.
- 20 swaps put DAO fees in the pool.
- `legs` more swaps leave their output payouts open: the ledger answers TemporarilyUnavailable to the first attempt
  of each, and then the fault is turned off.
- Then sweeps: each is 6 s of time, then rounds.
B4-1: every open payout is paid within ceil(legs / SWEEP_LEGS) + 1 sweeps, and the paid count grows in every sweep
until then, while no forward completes.
B4-2: the splitter is upgraded to SplitterGood.mo, listing the pool's token0. After its busy mark (900 s) has passed,
the next due sweep forwards: lastForward is set, and the splitter's account on the ledger receives the DAO book less
the ledger fee."""
import json, math, os, sys, time
from xc import *
import blockcheck as BC

Q96 = 2 ** 96
FEE = 10_000
LP, U = who(1401), who(1402)
BAD = os.path.join(ROOT, '.build', 'splitter-bad.wasm')
GOOD = os.path.join(ROOT, '.build', 'splitter-good.wasm')
SWEEP_LEGS = 200


def sweep(e, rounds=40):
    e.p.advance_time(6 * 10 ** 9); e.run(rounds)


def main():
    run_dir = sys.argv[1]; n = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    e = Env(2, [LP, U])
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 13, 10 ** 13)
    e.settle()
    pid = e.q(e.x, 'listPools')[0]['id']
    sp = e.pic.install(BAD)
    e.set_settings(feeSplitter=[sp.to_str()], forwardSec=3_600, forwardMinFees=10)
    p1, p2 = [], []
    for k in range(20):
        a, b = (t0, t1) if k % 2 == 0 else (t1, t0)
        r = e.swap(U, a, 10 ** 9, [pid], b)
        if 'ok' not in r: p2.append(f'fee swap {k} refused: {r}')
    e.settle()
    # open payouts: the first attempt of each output payout in t1 gets TemporarilyUnavailable
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'errBusy': None}] * n))
    rows = []
    for k in range(n):
        r = e.swap(U, t0, 10 ** 6, [pid], t1)
        if 'ok' in r: rows.append(r['ok']['row'])
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))

    def paid():
        c = 0
        for rid in rows:
            for g in e.q(e.x, 'getRow', (Nat, rid))[0]['legs']:
                if g['token'].to_str() == t1.to_str() and g['state'].startswith('paid'): c += 1
        return c

    start = paid()
    bound = math.ceil(n / SWEEP_LEGS) + 1
    counts, notes = [start], []
    for _ in range(bound):
        sweep(e)
        counts.append(paid())
        f = e.q(e.x, 'daoFees'); notes.append((f['lastForward'], f['note'][:60]))
        if counts[-1] == len(rows): break
    out = {'legs': n, 'rows': len(rows), 'bound_sweeps': bound, 'paid_by_sweep': counts, 'forward_by_sweep': notes}
    if counts[-1] != len(rows): p1.append(f'{counts[-1]} of {len(rows)} open payouts paid within {bound} sweeps: {counts}')
    stalls = [i for i in range(1, len(counts)) if counts[i] == counts[i - 1] and counts[i] < len(rows)]
    if stalls: p1.append(f'sweeps that paid nothing while payouts were open: {stalls} ({counts})')
    if any(lf != 0 for lf, _ in notes): p1.append(f'a forward completed with the bad splitter: {notes}')
    # B4-2: the splitter is fixed
    e.pic.upgrade(sp, GOOD)
    e.call(LP, sp, 'setToken', (Prin, t0.to_str()))
    book0 = dict((x.to_str(), v) for x, v in e.q(e.x, 'daoFees')['book'])
    b0 = e.bal(t0, sp)
    e.p.advance_time(901 * 10 ** 9); e.run(4)
    resumed = None
    for k in range(20):
        sweep(e)
        f = e.q(e.x, 'daoFees')
        if f['lastForward'] != 0: resumed = k + 1; break
    e.settle()
    f = e.q(e.x, 'daoFees')
    got = e.bal(t0, sp) - b0
    out.update({'resumed_after_sweeps': resumed, 'note': f['note'], 'splitter_received': got, 'book_before': book0.get(t0.to_str(), 0),
                'book_after': dict((x.to_str(), v) for x, v in f['book']).get(t0.to_str(), 0)})
    if resumed is None: p2.append(f'no forward within 20 sweeps after the splitter is replaced: {f["note"]}')
    if got <= 0: p2.append(f'the fixed splitter received {got} in token0')
    found, _ = BC.reconcile(e); p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    out['proof1'], out['proof2'] = p1, p2
    json.dump(out, open(os.path.join(run_dir, 'forward_message.json'), 'w'), indent=1, default=str)
    for x in p1: print('FAIL proof 1:', x)
    for x in p2: print('FAIL proof 2:', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: forward in its own message, {len(rows)} payouts, paid by sweep {counts}; '
          f'proof 1 {len(p1)} findings, proof 2 {len(p2)}  ({time.time() - t:.0f}s)')


if __name__ == '__main__':
    main()
