"""B5, returned money goes to the account it was pulled from (docs/TESTS.md, B5-1 and
B5-2).

  python3 test/py/refund_from.py <run_dir> [cases]     the exchange wasm is XC_WASM, as for every harness
Every case pulls from subaccount X of its user, never the default account. The money goes from the default account
to X before the case, with an approval from X.
cases:
  swap     a swap refused at commit: its minOut is its quote, and a swap the same way submitted just before it commits
           first and lowers the price; the whole input comes back as a "refund"
  partial  a swap with a price limit just past the current price: the unused input comes back as an "unfilled part"
  mid      a route t0 -> t1 -> t2 whose second pool runs out of liquidity: the t1 left over comes back as an "unfilled
           part", to the first pull's account (the only pull of the row is in t0)
  add      an add at full range with twice the token1 it needs: the rest comes back as an "unused deposit"
  cancel   a large order joins a round, then it is cancelled: its input comes back
  buy      a launch buy larger than the curve can sell: the unused quote comes back as "unused input"
B5-1 (proof 1, the exchange's record): every returning leg of the case's row is to (user, X).
B5-2 (proof 2, the ledger): outputs are sent to X too (`to`), so every leg of the row is to X. The block of each paid
leg is a transfer to (user, X) of its amount less the fee. X's balance change in each token equals what the legs sent
less what the pulls took (amount plus fee). The default account receives no block during the case. Then books, blockcheck and the open work."""
import json, os, sys, time
from launchx import *
import blockcheck as BC

Q96 = 2 ** 96
FEE = 10_000
SUB = bytes([0x58]) * 32
RETURNS = ('refund', 'unfilled part', 'unused deposit', 'unused input', 'launch fee refund')
LP, U = who(1501), who(1502)


def fund_sub(e, u, ledgers, amt=10 ** 14):
    for l in ledgers:
        r = e.call(u, l, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(u, list(SUB)), 'amount': amt, 'fee': [], 'memo': [], 'created_at_time': []}))
        assert 'Ok' in r, r
        r = e.call(u, l, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [list(SUB)], 'spender': acct(e.x), 'amount': BIG, 'expected_allowance': [],
                                                          'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
        assert 'Ok' in r, r


def sub_bal(e, l, u): return e.q(l, 'icrc1_balance_of', (Account, acct(u, list(SUB))))


def swap_x(e, u, tin, amt, route, tout, min_out=0, limit=None, deadline=None, submit=False):
    a = e.swap_args(u, tin, amt, route, tout, min_out, limit, deadline); a['fromSubaccount'] = [list(SUB)]; a['to'] = [acct(u, list(SUB))]
    return e.call(u, e.x, 'swap', (SwapArgs, a))


def blocks_to_default(e, u):
    return sum(1 for l in e.ledgers for b in BC.parse(e, l) if b['to'] == (u.to_str(), b''))


def check(e, u, rid, want_why, p1, p2, case):
    """the record and the ledger for row rid. Every leg of the case is to X (outputs are sent there with `to`), so
    returns what the paid legs sent to X, by token."""
    row = e.q(e.x, 'getRow', (Nat, rid))[0]
    back = [g for g in row['legs'] if g['why'] in RETURNS]
    if not any(g['why'] == want_why for g in back): p1.append(f'{case}: no "{want_why}" leg in row {rid}: {[(g["why"], g["amount"]) for g in row["legs"]]}')
    for g in back:
        k = BC.acct_key(g['to'])
        if k != (u.to_str(), SUB): p1.append(f'{case}: {g["why"]} leg {g["id"]} of {g["amount"]} to {k[0][:8]} sub {k[1][:2].hex() or "default"}, not X')
    sent = {}
    for g in row['legs']:
        if BC.acct_key(g['to']) != (u.to_str(), SUB): continue
        if not g['state'].startswith('paid'): p2.append(f'{case}: {g["why"]} leg {g["id"]} not paid: {g["state"]}'); continue
        idx = int(g['state'].split()[1]); tok = g['token'].to_str()
        b = [x for x in BC.parse(e, g['token']) if x['i'] == idx]
        if not b or b[0]['to'] != (u.to_str(), SUB) or b[0]['amt'] != g['amount'] - FEE:
            p2.append(f'{case}: block {idx} of leg {g["id"]}: {b[:1]}, not {g["amount"] - FEE} to X')
        sent[tok] = sent.get(tok, 0) + g['amount'] - FEE
    return sent


def finish(e, out, p2, before, u, b_default):
    e.p.advance_time(3_700 * 10 ** 9); e.run(4); e.settle(200)
    for tok, (b0, pulled, sent) in before.items():
        d = sub_bal(e, Principal.from_str(tok), u) - b0
        if d != sent - sum(a + FEE for a in pulled): p2.append(f'X balance change on {tok[:5]}: {d}, not {sent} back less {pulled} pulled with fees')
    if blocks_to_default(e, u) != b_default: p2.append(f'the default account received {blocks_to_default(e, u) - b_default} blocks during the case')
    found, _ = BC.reconcile(e); p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    w = e.q(e.x, 'openWork')
    if pl_open(w)[0] or pl_open(w)[1]: p2.append(f'open work at the end: {w}')


def pool_env(n=2):
    e = Env(n, [LP, U])
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 13, 10 ** 13)
    e.settle()
    p = e.q(e.x, 'listPools')[0]
    t0 = next(l for l in e.ledgers if l.to_str() == p['token0'].to_str())
    t1 = next(l for l in e.ledgers if l.to_str() == p['token1'].to_str())
    fund_sub(e, U, e.ledgers)
    return e, t0, t1, p['id']


def run_swap_like(case, make):
    e, t0, t1, pid = pool_env()
    p1, p2 = [], []
    b0 = {l.to_str(): sub_bal(e, l, U) for l in e.ledgers}; bd = blocks_to_default(e, U)
    r, amt, tin, why = make(e, t0, t1, pid)
    out = {'case': case, 'reply': str(r)[:300]}
    if 'ok' not in r: p1.append(f'{case}: {str(r)[:200]}'); return out, p1, p2
    e.settle()
    sent = check(e, U, r['ok']['row'], why, p1, p2, case)
    before = {l.to_str(): (b0[l.to_str()], [amt] if l.to_str() == tin.to_str() else [], sent.get(l.to_str(), 0)) for l in e.ledgers}
    out['returned'] = sent
    finish(e, out, p2, before, U, bd)
    return out, p1, p2


def case_swap():
    # An instant swap whose minOut is above its quote is refused at entry, before any pull, so nothing comes back.
    # The refusal at commit is reached this way: U's minOut is exactly U's quote; U's entry passes and its payment is
    # held at the ledger (a fault gate on its icrc2_transfer_from); a swap the same way then commits and lowers the
    # price; the gate opens, U's commit gives less than minOut and the whole pulled input comes back as a "refund".
    # The order is set by the gate, not by the order the two messages happen to run in. The front swap moves the
    # price by about a quarter of largeOrderBps, so both are instant.
    def make(e, t0, t1, pid):
        amt = 10 ** 9
        lob = e.q(e.x, 'getSettings')['largeOrderBps']
        front = 10 ** 13 * lob // 40_000
        quote = e.q(e.x, 'bestRoute', (Prin, t0.to_str()), (Nat, amt), (Prin, t1.to_str()))[0]['out']
        fa = e.swap_args(LP, t0, front, [pid], t1)
        ua = e.swap_args(U, t0, amt, [pid], t1, min_out=quote); ua['fromSubaccount'] = [list(SUB)]; ua['to'] = [acct(U, list(SUB))]
        e.call(GOV, t0, 'setGate', (Text, 'u'), (Bool, False))
        e.call(GOV, t0, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'hold': 'u'}]))
        rows0 = e.q(e.x, 'rowCount')
        um = e.submit(U, e.x, 'swap', (SwapArgs, ua))
        for _ in range(60):
            e.run(1)
            if e.q(e.x, 'rowCount') > rows0: break
        held = e.q(e.x, 'rowCount') > rows0 and e.status(um) is None
        fm = e.submit(LP, e.x, 'swap', (SwapArgs, fa))
        for _ in range(60):
            e.run(1)
            if e.status(fm) is not None: break
        e.call(GOV, t0, 'setGate', (Text, 'u'), (Bool, True))
        r = None
        for _ in range(60):
            e.run(1)
            r = e.status(um)
            if r is not None: break
        make.info = {'largeOrderBps': lob, 'front': front, 'quote': quote, 'held_before_front': held, 'front_reply': str(e.status(fm))[:160]}
        return r, amt, t0, 'refund'
    out, p1, p2 = run_swap_like('swap', make)
    out.update(getattr(make, 'info', {}))
    return out, p1, p2


def case_partial():
    # zeroForOne lowers the price; a limit 0.01% below the current price fills a little of 10^12 and returns the rest
    def make(e, t0, t1, pid):
        lim = Q96 * 9_999 // 10_000
        return swap_x(e, U, t0, 10 ** 12, [pid], t1, limit=lim), 10 ** 12, t0, 'unfilled part'
    return run_swap_like('partial', make)


def case_mid():
    e = Env(3, [LP, U])
    t = sorted(e.ledgers, key=lambda c: c.bytes)
    a, b, c = t
    # pool A: a/b deep; pool B: b/c with one narrow position of little liquidity, so b is left over at hop two
    e.call(LP, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': a.to_str(), 'tokenB': b.to_str(), 'fee': 3000, 'sqrtPriceX96': Q96}],
                                              'lower': -887220, 'upper': 887220, 'amount0': 10 ** 13, 'amount1': 10 ** 13, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
    e.call(LP, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': b.to_str(), 'tokenB': c.to_str(), 'fee': 3000, 'sqrtPriceX96': Q96}],
                                              'lower': -600, 'upper': 600, 'amount0': 10 ** 7, 'amount1': 10 ** 7, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
    e.settle()
    pools = e.q(e.x, 'listPools')
    pa = next(p['id'] for p in pools if {p['token0'].to_str(), p['token1'].to_str()} == {a.to_str(), b.to_str()})
    pb = next(p['id'] for p in pools if {p['token0'].to_str(), p['token1'].to_str()} == {b.to_str(), c.to_str()})
    fund_sub(e, U, e.ledgers)
    p1, p2 = [], []
    b0 = {l.to_str(): sub_bal(e, l, U) for l in e.ledgers}; bd = blocks_to_default(e, U)
    amt = 10 ** 9
    r = swap_x(e, U, a, amt, [pa, pb], c)
    out = {'case': 'mid', 'reply': str(r)[:300]}
    if 'ok' not in r: p1.append(f'mid: {str(r)[:200]}'); return out, p1, p2
    e.settle()
    row = e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0]
    if not any(g['why'] == 'unfilled part' and g['token'].to_str() == b.to_str() for g in row['legs']):
        p1.append(f'mid: no leftover in the intermediate token: {[(g["why"], g["token"].to_str()[:5], g["amount"]) for g in row["legs"]]}')
    sent = check(e, U, r['ok']['row'], 'unfilled part', p1, p2, 'mid')
    before = {l.to_str(): (b0[l.to_str()], [amt] if l == a else [], sent.get(l.to_str(), 0)) for l in e.ledgers}
    out['returned'] = sent
    finish(e, out, p2, before, U, bd)
    return out, p1, p2


def case_add():
    e, t0, t1, pid = pool_env()
    p1, p2 = [], []
    b0 = {l.to_str(): sub_bal(e, l, U) for l in e.ledgers}; bd = blocks_to_default(e, U)
    a0, a1 = 10 ** 9, 2 * 10 ** 9
    r = e.call(U, e.x, 'addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': -887220, 'upper': 887220, 'amount0': a0, 'amount1': a1,
                                                 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': [list(SUB)]}))
    out = {'case': 'add', 'reply': str(r)[:300]}
    if 'ok' not in r: p1.append(f'add: {str(r)[:200]}'); return out, p1, p2
    e.settle()
    sent = check(e, U, r['ok']['row'], 'unused deposit', p1, p2, 'add')
    before = {t0.to_str(): (b0[t0.to_str()], [a0], sent.get(t0.to_str(), 0)), t1.to_str(): (b0[t1.to_str()], [a1], sent.get(t1.to_str(), 0))}
    out['returned'] = sent
    finish(e, out, p2, before, U, bd)
    return out, p1, p2


def case_cancel():
    e, t0, t1, pid = pool_env()
    p1, p2 = [], []
    b0 = {l.to_str(): sub_bal(e, l, U) for l in e.ledgers}; bd = blocks_to_default(e, U)
    amt = 3 * 10 ** 11       # 3% of a side: past largeOrderBps, so it waits for its round
    r = swap_x(e, U, t0, amt, [pid], t1, deadline=3_600)
    out = {'case': 'cancel', 'order': str(r)[:300]}
    if 'ok' not in r or not r['ok']['stage'].startswith('in round'): p1.append(f'cancel: the order did not wait in a round: {str(r)[:200]}'); return out, p1, p2
    c = e.call(U, e.x, 'cancelOrder', (Nat, r['ok']['row']))
    out['cancel'] = str(c)[:300]
    if 'ok' not in c: p1.append(f'cancel refused: {c}'); return out, p1, p2
    e.settle()
    row = e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0]
    why = next((g['why'] for g in row['legs'] if g['why'] in RETURNS), 'refund')
    sent = check(e, U, r['ok']['row'], why, p1, p2, 'cancel')
    before = {l.to_str(): (b0[l.to_str()], [amt] if l == t0 else [], sent.get(l.to_str(), 0)) for l in e.ledgers}
    out['returned'] = sent
    finish(e, out, p2, before, U, bd)
    return out, p1, p2


def case_buy():
    e = LEnv([LP, U], graduationTarget=10 ** 10)
    q = e.quote
    lr = e.launch(LP, 'Refund from', 'RF', FEE)
    assert 'ok' in lr, lr
    lid = lr['ok']['id']
    for _ in range(100):
        e.p.advance_time(2 * 10 ** 9); e.run(3)
        if e.view(lid)['stage'] in ('opening round', 'live'): break
    e.p.advance_time(70 * 10 ** 9); e.run(4); e.settle()
    fund_sub(e, U, [q])
    p1, p2 = [], []
    e.launch_ledgers[e.view(lid)['ledger'][0]] = FEE   # blockcheck.py reads the launch's ledger too
    b0 = sub_bal(e, q, U); bd = blocks_to_default(e, U)
    amt = 5 * 10 ** 10       # five times the graduation target: the curve sells out and the rest comes back
    r = e.call(U, e.x, 'launchBuy', (BuyArgs, {'launch': lid, 'amountIn': amt, 'minOut': 0, 'deadlineSec': [], 'to': [acct(U, list(SUB))], 'fromSubaccount': [list(SUB)]}))
    out = {'case': 'buy', 'reply': str(r)[:300]}
    if 'ok' not in r: p1.append(f'buy: {str(r)[:200]}'); return out, p1, p2
    e.settle()
    sent = check(e, U, r['ok']['row'], 'unused input', p1, p2, 'buy')
    out['returned'] = sent
    before = {q.to_str(): (b0, [amt], sent.get(q.to_str(), 0))}
    for tok, v in sent.items():
        if tok != q.to_str(): before[tok] = (0, [], v)
    finish(e, out, p2, before, U, bd)
    return out, p1, p2


CASES = {'swap': case_swap, 'partial': case_partial, 'mid': case_mid, 'add': case_add, 'cancel': case_cancel, 'buy': case_buy}

if __name__ == '__main__':
    run_dir = sys.argv[1]; names = sys.argv[2].split(',') if len(sys.argv) > 2 else list(CASES)
    os.makedirs(run_dir, exist_ok=True)
    t = time.time(); bad = 0; rec = []
    for n in names:
        try: out, p1, p2 = CASES[n]()
        except Exception as ex:
            import traceback; traceback.print_exc(); out, p1, p2 = {'case': n}, [f'exception: {ex!r}'[:300]], []
        out['proof1'], out['proof2'] = p1, p2; rec.append(out)
        ok = not p1 and not p2; bad += 0 if ok else 1
        print(('PASS ' if ok else 'FAIL ') + json.dumps(out, default=str)[:1500], flush=True)
    json.dump(rec, open(os.path.join(run_dir, 'refund_from.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: refunds to the pull account, {len(names)} cases; failing {bad}  ({time.time() - t:.0f}s)')
