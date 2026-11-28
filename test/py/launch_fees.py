"""B3, the ledger-fee floor of collectLaunchFees (docs/TESTS.md, B3-1 and B3-2).

  python3 test/py/launch_fees.py <run_dir> [calls=1000]      the exchange wasm is XC_WASM, as for every harness
One launch graduates (graduationTarget 10^10). Then, `calls` times:
- a tiny swap in its pool, quote into the launch token, every tenth the other way;
- then collectLaunchFees from a caller who is neither creator nor governance.
Each call is read in full. A refused call must leave rowCount and the state hash as they were. An accepted one must pay
the creator a share above the ledger fee in each token it collects, and the shares must add up to what it
collected."""
import json, os, re, sys, time
from launchx import *
import blockcheck as BC

FEE = 10_000
C, B, T, X = who(1201), who(1202), who(1203), who(1204)


def graduated_launch(e):
    lr = e.launch(C, 'Fee floor', 'FF', FEE)
    assert 'ok' in lr, lr
    lid = lr['ok']['id']
    for _ in range(100):
        e.p.advance_time(2 * 10 ** 9); e.run(3)
        if e.view(lid)['stage'] in ('opening round', 'live'): break
    e.p.advance_time(70 * 10 ** 9); e.run(4); e.settle()
    r = e.buy(B, lid, 3 * 10 ** 10)
    assert 'ok' in r, r
    e.settle()
    v = e.view(lid)
    assert v['stage'] == 'graduated', v['stage']
    led = v['ledger'][0]
    e.launch_ledgers[led] = FEE
    return lid, led, v['pool'][0]


def main():
    run_dir = sys.argv[1]; calls = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
    os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    e = LEnv([C, B, T, X], graduationTarget=10 ** 10)
    lid, led, pid = graduated_launch(e)
    bps = e.q(e.x, 'getSettings')['creatorFeeBps']
    p = e.pool(pid)
    tok0, tok1 = pstr(p['token0']), pstr(p['token1'])
    q = e.quote
    # the trader gets some launch tokens once, and approves the exchange on them
    r = e.swap(T, q, 10 ** 8, [pid], led); e.settle()
    assert 'ok' in r, r
    a = e.approve(T, led); assert 'Ok' in a, a
    p1, p2, refused, accepted, sums = [], [], 0, 0, {'c': [0, 0], 'creator': [0, 0], 'dao': [0, 0]}
    rows_by_collect = []
    for k in range(calls):
        tin, tout = (led, q) if k % 10 == 9 else (q, led)
        amt = 10 ** 5 if tin == q else max(1, e.bal(led, T) // 50_000)
        r = e.swap(T, tin, amt, [pid], tout)
        if 'ok' not in r: p2.append(f'call {k}: tiny swap refused {r}'); break
        e.settle()
        n0, h0 = e.q(e.x, 'rowCount'), e.state_hash()
        dao0 = dict((pstr(x), v) for x, v in e.q(e.x, 'daoBookView'))
        r = e.call(X, e.x, 'collectLaunchFees', (Nat, lid))
        if 'err' in r:
            refused += 1
            if e.q(e.x, 'rowCount') != n0 or e.state_hash() != h0: p1.append(f'call {k}: refused ({r["err"][:60]}) but wrote: rowCount {n0} -> {e.q(e.x, "rowCount")}')
            continue
        accepted += 1
        e.settle()
        rec = r['ok']
        c0, c1, s0, s1 = map(int, re.findall(r'\d+', rec['result'])[:4])
        dao1 = dict((pstr(x), v) for x, v in e.q(e.x, 'daoBookView'))
        for i, (tok, c, s_) in enumerate(((tok0, c0, s0), (tok1, c1, s1))):
            d = dao1.get(tok, 0) - dao0.get(tok, 0)
            sums['c'][i] += c; sums['creator'][i] += s_; sums['dao'][i] += d
            if s_ + d != c: p2.append(f'call {k}: token {i}: creator {s_} + DAO {d} != collected {c}')
            if s_ != c * bps // 10_000: p2.append(f'call {k}: token {i}: creator share {s_} of {c} at {bps} bps')
            if c > 0 and s_ <= FEE: p1.append(f'call {k}: token {i} collected with a creator share {s_}, not above the ledger fee {FEE}')
        legs = e.row(rec['row'])['legs']
        rows_by_collect.append({'call': k, 'row': rec['row'], 'c': (c0, c1), 'legs': [(g['amount'], g['state']) for g in legs]})
        for g in legs:
            if g['amount'] <= FEE: p1.append(f'call {k}: leg of {g["amount"]}, not above the ledger fee')
        if k % 100 == 99: print(f'  {k + 1} calls: {accepted} collected, {refused} refused ({time.time() - t:.0f}s)', flush=True)
    e.settle()
    below = [g for g in e.q(e.x, 'myClaims', (Prin, C.to_str())) if g['state'].startswith('claim: below')]
    if below: p1.append(f'{len(below)} creator claims below the ledger fee')
    if accepted == 0: p2.append('no call collected: the run shows nothing about the accepted path')
    if refused == 0: p2.append('no call refused: the run shows nothing about the floor')
    found, _ = BC.reconcile(e); p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    out = {'calls': calls, 'accepted': accepted, 'refused': refused, 'creator_fee_bps': bps, 'sums': sums,
           'creator_claims_below_fee': len(below), 'collects': rows_by_collect[:50], 'proof1': p1[:50], 'proof2': p2[:50]}
    json.dump(out, open(os.path.join(run_dir, 'launch_fees.json'), 'w'), indent=1, default=str)
    for x in p1[:20]: print('FAIL proof 1:', x)
    for x in p2[:20]: print('FAIL proof 2:', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: launch fee floor, {calls} calls, {accepted} collected, {refused} refused; '
          f'proof 1 {len(p1)} findings, proof 2 {len(p2)}  ({time.time() - t:.0f}s)')


if __name__ == '__main__':
    main()
