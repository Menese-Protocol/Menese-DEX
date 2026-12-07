"""Gate 10: exit (pass line in docs/TESTS.md).

Seven exits, each in the seven combinations of: the exchange paused, one ledger stuck (every call times out,
then it answers again), a pool's other token delisted. Proof 1 from the exchange, proof 2 from the ledgers.
  python3 test/py/exit10.py <run_dir>"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from gate_g import *

E = 10 ** 8
COMBOS = [(p, s, d) for p in (0, 1) for s in (0, 1) for d in (0, 1) if p or s or d]
# the cancel goes first: with a ledger stuck, each exit before it can wait out the call timeouts, and a
# round that clears first leaves no order to cancel
EXITS = ['cancel order', 'remove all', 'remove part', 'collect', 'take claim', 'merge claims', 'sell on the curve']
LEG_MEMO = 0x4C


class Fail(Exception): pass


def setup(tag):
    users = [who(700 + i) for i in range(10)]
    e = GEnv(users, ntokens=3)
    lp, uFull, uPart, uCol, uOrd, uClaim, uSell, tr, creator, up = users
    t0, t1, t2 = e.ledgers
    st, r = raw(e, GOV, 'dao_settings', didc_enc('(Change)', '(record { roundSec = opt 300; claimAutoRetries = opt 0 })'))
    if st != 'ok': raise Fail(f'settings: {r}')
    e.activate()
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10_000 * E, 10_000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    pos = {}
    for u, lo, hi in ((uFull, -6000, 6000), (uPart, -1200, 1200), (uCol, -600, 600)):
        r = e.add(u, pid, lo, hi, 100 * E, 100 * E)
        if 'ok' not in r: raise Fail(f'add {r}')
        pos[u.to_str()] = pos_id(r['ok'])
    for _ in range(6):
        e.swap(tr, t0, 20 * E, [pid], t1); e.swap(tr, t1, 20 * E, [pid], t0)
    e.settle()
    # three claims in t1 for uClaim: its payouts refused for good, no automatic retries
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'errGeneric': None}] * 30))
    for _ in range(3): e.swap(uClaim, t0, 2 * E, [pid], t1)
    e.settle_time(40)
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))
    claims = [g for g in e.q(e.x, 'myClaims', (Prin, uClaim.to_str())) if g['state'].startswith('claim')]
    if len(claims) != 3: raise Fail(f'{tag}: claims made {[g["state"] for g in e.q(e.x, "myClaims", (Prin, uClaim.to_str()))]}')
    # a launch, live after its opening round, with uSell holding tokens from the curve
    launch_module(e, up)
    lr = e.launch(creator, 'Exit token', 'EXIT', 10_000)
    if 'ok' not in lr: raise Fail(f'launch {lr}')
    lid = lr['ok']['id']
    led = e.built(lid)['ledger'][0]
    e.launch_ledgers[led] = 10_000
    b = e.buy(uSell, lid, 5 * E)
    if 'ok' not in b: raise Fail(f'buy {b}')
    e.p.advance_time((G7.OPEN_SEC + 5) * 10 ** 9); e.settle_time(20)
    # the approval is paid from the approver's balance of that token, so it is made once uSell holds some
    # (G-run5: made before the buy, it was refused and the sale's pull failed for allowance 0)
    ap = e.approve(uSell, led)
    if 'Ok' not in ap and 'ok' not in ap: raise Fail(f'approve on the launch ledger: {ap}')
    # what can be sold: the ledger also takes its fee from the seller on the exchange's transfer_from, so one
    # fee stays behind (and is used by that transfer, leaving nothing)
    held = e.bal(led, uSell) - 10_000
    if held <= 0 or e.view(lid)['stage'] != 'live': raise Fail(f'launch not live: {e.view(lid)["stage"]}, held {held}')
    # a large order in t1 waiting in its round
    ro = e.swap(uOrd, t1, 800 * E, [pid], t0)
    if not ro.get('ok', {}).get('stage', '').startswith('in round'): raise Fail(f'large order: {ro}')
    return e, dict(users=users, pid=pid, pos=pos, claims=claims, lid=lid, led=led, held=held, order=ro['ok']['row'])


def leg_index(e):
    """every payout by id, read from every row"""
    out = {}
    for i in range(1, e.q(e.x, 'rowCount')):
        v = e.q(e.x, 'getRow', (Nat, i))
        if v:
            for g in v[0]['legs']: out[g['id']] = g
    return out


def exit_legs(e, got):
    """the payouts an exit made: a receipt's legs, the one payout a claim call returns, or a row's legs"""
    if isinstance(got, tuple):
        v = e.q(e.x, 'getRow', (Nat, got[1]))
        return v[0]['legs'] if v else []
    idx = leg_index(e)
    return [idx[i] for i in got if i in idx]


def run_combo(combo):
    paused, stuck, delisted = combo
    tag = f'paused={paused} stuck={stuck} delisted={delisted}'
    p1, p2 = [], []
    e, c = setup(tag)
    lp, uFull, uPart, uCol, uOrd, uClaim, uSell, tr, creator, up = c['users']
    t0, t1, t2 = e.ledgers
    if paused:
        try:
            if e.doors(): e.call(GOV, e.x, 'dao_pause', (Bool, True))
            elif 'ok' not in e.call(GOV, e.x, 'setPaused', (Bool, True)): p1.append('pause refused')
            if not e.q(e.x, 'isPaused'): p1.append('not paused after the pause')
        except Exception as ex: p1.append(f'pause refused: {str(ex)[:120]}')
    if delisted:
        try: e.list_token(t1, delist=True)
        except Exception as ex: p1.append(f'delist refused: {str(ex)[:120]}')
    if stuck: e.call(GOV, t1, 'setStuck', (Bool, True))
    if paused:
        r = e.swap(tr, t0, E, [c['pid']], t1)
        if 'err' not in r: p1.append(f'a swap went through while paused: {r}')
    reqs = {
        'remove all': (uFull, 'removeLiquidity', [(Nat, c['pos'][uFull.to_str()]), (Opt(Nat), []), (Opt(Account), [])]),
        'remove part': (uPart, 'removeLiquidity', [(Nat, c['pos'][uPart.to_str()]), (Opt(Nat), [e.position(c['pos'][uPart.to_str()])['liquidity'] // 2]), (Opt(Account), [])]),
        'collect': (uCol, 'collectFees', [(Nat, c['pos'][uCol.to_str()]), (Opt(Account), [])]),
        'cancel order': (uOrd, 'cancelOrder', [(Nat, c['order'])]),
        'take claim': (uClaim, 'takeClaim', [(Nat, c['claims'][0]['id']), (Opt(Account), [])]),
        'merge claims': (uClaim, 'mergeClaims', [(Prin, t1.to_str()), (Opt(Account), [])]),
        'sell on the curve': (uSell, 'launchSell', [(SellArgs, {'launch': c['lid'], 'amount': c['held'], 'minOut': 0, 'deadlineSec': [], 'to': [], 'fromSubaccount': []})]),
    }
    before = {u.to_str(): (e.bal(t0, u), e.bal(t1, u)) for u in c['users']}
    replies, rows = {}, {}
    for name in EXITS:
        u, m, args = reqs[name]
        msg = e.submit(u, e.x, m, *args)
        for _ in range(200):
            e.p.advance_time(2 * 10 ** 9); e.run(2)
            st = e.status(msg)
            if st is not None: break
        replies[name] = st
        if not isinstance(st, dict) or 'reject' in st or 'ok' not in st:
            p1.append(f'{name}: not accepted: {str(st)[:200]}'); continue
        ok = st['ok']
        # design P: a cancel in an open round takes effect at its clear, so the clock is moved to it
        if name == 'cancel order' and ok.get('stage', '').startswith('in round'): e.step_until_out_of_rounds([c['order']])
        rows[name] = ('row', c['order']) if name == 'cancel order' else [g['id'] for g in ok['legs']] if 'legs' in ok else [ok['id']]
        if not exit_legs(e, rows[name]): p1.append(f'{name}: no payout made')
        if not e.books_ok(): p1.append(f'{name}: books differ {e.books_check()}')
    # while stuck: the t1 parts are owed and listed; the t0 parts are paid
    e.settle_time(60)
    if not e.books_ok(): p1.append(f'books while stuck {e.books_check()}')
    for name, rid in rows.items():
        for g in exit_legs(e, rid):
            tok = pstr(g['token'])
            if tok == t1.to_str() and stuck:
                if g['state'].startswith('paid'): p1.append(f'{name}: paid in the stuck token')
                owner_list = [x['id'] for x in e.q(e.x, 'myClaims', (Prin, pstr(g['to']['owner'])))]
                if g['id'] not in owner_list: p1.append(f'{name}: owed part not in myClaims')
            elif not g['state'].startswith('paid') and not g['state'].startswith('merged'):
                p1.append(f'{name}: {tok[:5]} part not paid: {g["state"]}')
    if stuck:
        e.call(GOV, t1, 'setStuck', (Bool, False))
        for _ in range(150):
            e.p.advance_time(6 * 10 ** 9); e.run(3)
            if all(g['state'].startswith(('paid', 'merged')) for rid in rows.values() for g in exit_legs(e, rid)): break
    for name, rid in rows.items():
        for g in exit_legs(e, rid):
            if not g['state'].startswith(('paid', 'merged')): p1.append(f'{name}: not paid at the end: {g["state"]}')
    # each person got what the exit gave them
    gone = e.q(e.x, 'myClaims', (Prin, uClaim.to_str()))
    if any(not g['state'].startswith('paid') for g in gone): p1.append(f'claims left for the claimant: {[g["state"] for g in gone]}')
    # design P: the cancelled order may take a fill at its clear: what comes back on t1 is its returned part, and its
    # output on t0 is paid; each transfer pays the ledger fee
    orow = e.q(e.x, 'getRow', (Nat, c['order']))[0]
    oback = sum(g['amount'] for g in orow['legs'] if g['why'] in ('unfilled part', 'refund'))
    oout = sum(g['amount'] for g in orow['legs'] if g['why'] == 'swap output')
    if e.bal(t1, uOrd) - before[uOrd.to_str()][1] != (oback - 10_000 if oback else 0) or oback + oout == 0:
        p1.append(f'cancelled order: got back {e.bal(t1, uOrd) - before[uOrd.to_str()][1]} on t1, its returned legs {oback}')
    if e.bal(t0, uOrd) - before[uOrd.to_str()][0] != (oout - 10_000 if oout else 0):
        p1.append(f'cancelled order: got {e.bal(t0, uOrd) - before[uOrd.to_str()][0]} on t0, its output legs {oout}')
    if e.bal(c['led'], uSell) != 0 or e.bal(t0, uSell) <= before[uSell.to_str()][0]: p1.append('curve sale not settled')
    # a full removal collects everything, so the exchange deletes the position: it must be gone
    left = e.position(c['pos'][uFull.to_str()])
    if left is not None: p1.append(f'remove all left the position: {left}')
    if not e.books_ok(): p1.append(f'books at the end {e.books_check()}')
    if not all(a for _, a in e.q(e.x, 'audits')): p1.append('pool audit failed')
    # proof 2: the ledgers' blocks
    found, by_memo = BC.reconcile(e)
    p2 += [f'blockcheck: {x}' for x in found]
    for name, rid in rows.items():
        for g in exit_legs(e, rid):
            if g['state'].startswith('paid'):
                n = len(by_memo.get((pstr(g['token']), LEG_MEMO, g['id']), []))
                if n != 1: p2.append(f'{name}: payout {g["id"]} has {n} blocks with its memo')
    return {'combo': tag, 'proof1': p1, 'proof2': p2, 'replies': {k: str(v)[:160] for k, v in replies.items()}}


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time(); out = []
    for combo in COMBOS:
        try: r = run_combo(combo)
        except Exception as ex:
            import traceback; traceback.print_exc()
            r = {'combo': str(combo), 'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': ['not run']}
        out.append(r)
        print(f"{r['combo']}: proof1 {len(r['proof1'])} findings, proof2 {len(r['proof2'])} findings", flush=True)
        for f in (r['proof1'] + r['proof2'])[:8]: print('   ', f, flush=True)
    f1 = sum(len(r['proof1']) for r in out); f2 = sum(len(r['proof2']) for r in out)
    ok = f1 == 0 and f2 == 0
    print(f'RESULT {"PASS" if ok else "FAIL"}: {len(EXITS)} exits in {len(COMBOS)} situations; proof1 findings {f1}; proof2 findings {f2}  ({time.time() - t:.0f}s)')
    json.dump({'pass': ok, 'combos': out}, open(os.path.join(run_dir, 'exit10.json'), 'w'), indent=1, default=str)
