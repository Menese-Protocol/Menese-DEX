"""The exit rule: every exit commits whatever the pause, breaker or listing state, and
its payouts are delivered unless the token is held by one of the two named delivery holds (neither is set here).

Eight exits (exit10.py's seven: cancel an order in a round, remove all, remove part, collect fees, take a claim, merge
claims, sell back to a launch curve; and cancel a standing order), each in the 16 states of: the exchange paused, the pool's breaker on, the token
t1's breaker on, t1 delisted. Each state runs twice: as set up, and after an upgrade to the same module before the
state is applied. Proof 1 from the exchange (each exit accepted with a committed row and its legs; every leg paid or
merged at the end; books equal the ledgers), proof 2 from the ledgers (one block per paid leg).
  python3 test/py/a43_exits.py <run_dir> [states...]     a state is four digits, e.g. 1010 (pause, pool, token, delist)"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
import exit10 as X10
from exit10 import setup, exit_legs, EXITS, LEG_MEMO, E, Fail
from gate_g import *
import standingx as SX

EXITS8 = EXITS + ['standing cancel']

STATES = [(p, b, t, d) for p in (0, 1) for b in (0, 1) for t in (0, 1) for d in (0, 1)]
BreakerArg = Rec({'ledger': Prin, 'on': Bool, 'reason': Text, 'pool': Opt(Nat), 'launch': Opt(Nat)})


def apply_state(e, c, state, p1):
    paused, pool_brk, tok_brk, delisted = state
    t0, t1, t2 = e.ledgers
    if paused:
        e.call(GOV, e.x, 'dao_pause', (Bool, True))
        if not e.q(e.x, 'isPaused'): p1.append('not paused after dao_pause')
    if pool_brk:
        e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': t0.to_str(), 'on': True, 'reason': 'exit rule test', 'pool': [c['pid']], 'launch': []}))
    if tok_brk:
        e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': t1.to_str(), 'on': True, 'reason': 'exit rule test', 'pool': [], 'launch': []}))
        if not [x for x in e.q(e.x, 'listTokens') if x['ledger'].to_str() == t1.to_str() and x['breaker']]: p1.append('t1 breaker not on')
    if delisted:
        try: e.list_token(t1, delist=True)
        except Exception as ex: p1.append(f'delist refused: {str(ex)[:120]}')
    # the state really refuses new business: a swap into the pool is refused under any of the four
    if any(state):
        r = e.swap(c['users'][7], t0, E, [c['pid']], t1)
        if 'err' not in r and not str(r.get('ok', {}).get('stage', '')).startswith('refused'):
            p1.append(f'a swap was taken in state {state}: {str(r)[:160]}')


def run_state(state, upgraded):
    tag = f'pause={state[0]} pool-breaker={state[1]} token-breaker={state[2]} delisted={state[3]} upgraded={int(upgraded)}'
    p1, p2 = [], []
    e, c = setup(tag)
    lp, uFull, uPart, uCol, uOrd, uClaim, uSell, tr, creator, up = c['users']
    t0, t1, t2 = e.ledgers
    # a standing limit order far above the price (it never fires here), placed before the state is applied
    pz = e.pool(c['pid'])
    tok0 = [l for l in e.ledgers if l.to_str() == pstr(pz['token0'])][0]
    so = SX.place(e, tr, c['pid'], tok0, 10 * E, SX.kind_limit(pz['sqrtPriceX96'] * 4), keep=True)
    e.settle()
    if 'ok' not in so: p1.append(f'standing order not placed: {str(so)[:160]}')
    if upgraded: e.stop_upgrade_start()
    apply_state(e, c, state, p1)
    reqs = {
        'remove all': (uFull, 'removeLiquidity', [(Nat, c['pos'][uFull.to_str()]), (Opt(Nat), []), (Opt(Account), [])]),
        'remove part': (uPart, 'removeLiquidity', [(Nat, c['pos'][uPart.to_str()]), (Opt(Nat), [e.position(c['pos'][uPart.to_str()])['liquidity'] // 2]), (Opt(Account), [])]),
        'collect': (uCol, 'collectFees', [(Nat, c['pos'][uCol.to_str()]), (Opt(Account), [])]),
        'cancel order': (uOrd, 'cancelOrder', [(Nat, c['order'])]),
        'take claim': (uClaim, 'takeClaim', [(Nat, c['claims'][0]['id']), (Opt(Account), [])]),
        'merge claims': (uClaim, 'mergeClaims', [(Prin, t1.to_str()), (Opt(Account), [])]),
        'standing cancel': (tr, 'cancelStanding', [(Nat, so['ok']['id'] if 'ok' in so else 0)]),
        'sell on the curve': (uSell, 'launchSell', [(X10.SellArgs, {'launch': c['lid'], 'amount': c['held'], 'minOut': 0, 'deadlineSec': [], 'to': [], 'fromSubaccount': []})]),
    }
    committed, rows = 0, {}
    for name in EXITS8:
        u, m, args = reqs[name]
        msg = e.submit(u, e.x, m, *args)
        st = None
        for _ in range(200):
            e.p.advance_time(2 * 10 ** 9); e.run(2)
            st = e.status(msg)
            if st is not None: break
        if not isinstance(st, dict) or 'reject' in st or 'ok' not in st:
            p1.append(f'{name}: refused: {str(st)[:200]}'); continue
        ok = st['ok']
        if name == 'cancel order' and ok.get('stage', '').startswith('in round'): e.step_until_out_of_rounds([c['order']])
        if name == 'standing cancel' and not ok.get('rows'): p1.append(f'standing cancel: no row in the reply: {str(ok)[:400]}'); continue
        rows[name] = ('row', c['order']) if name == 'cancel order' else ('row', ok['rows'][-1]) if name == 'standing cancel' \
            else [g['id'] for g in ok['legs']] if 'legs' in ok else [ok['id']]
        if not exit_legs(e, rows[name]): p1.append(f'{name}: no payout written'); continue
        committed += 1
    # delivery: no named hold is set, so every leg ends paid (or merged into one that is)
    for _ in range(150):
        e.p.advance_time(6 * 10 ** 9); e.run(3)
        if all(g['state'].startswith(('paid', 'merged')) for rid in rows.values() for g in exit_legs(e, rid)): break
    for name, rid in rows.items():
        for g in exit_legs(e, rid):
            if not g['state'].startswith(('paid', 'merged')): p1.append(f'{name}: leg {g["id"]} not delivered: {g["state"]}')
    if e.position(c['pos'][uFull.to_str()]) is not None: p1.append('remove all left the position')
    if not e.books_ok(): p1.append(f'books differ {e.books_check()}')
    found, by_memo = BC.reconcile(e)
    p2 += [f'blockcheck: {x}' for x in found]
    for name, rid in rows.items():
        for g in exit_legs(e, rid):
            if g['state'].startswith('paid'):
                n = len(by_memo.get((pstr(g['token']), LEG_MEMO, g['id']), []))
                if n != 1: p2.append(f'{name}: leg {g["id"]} has {n} blocks with its memo')
    return {'state': tag, 'committed': committed, 'proof1': p1, 'proof2': p2}


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    pick = [tuple(int(ch) for ch in a) for a in sys.argv[2:]] or STATES
    t = time.time(); out = []
    for state in pick:
        for upgraded in (False, True):
            try: r = run_state(state, upgraded)
            except Exception as ex:
                import traceback; traceback.print_exc()
                r = {'state': f'{state} upgraded={int(upgraded)}', 'committed': 0, 'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': ['not run']}
            out.append(r)
            print(f"{r['state']}: committed {r['committed']}/{len(EXITS8)}, proof1 {len(r['proof1'])}, proof2 {len(r['proof2'])}", flush=True)
            for f in (r['proof1'] + r['proof2'])[:6]: print('   ', f, flush=True)
    total = sum(r['committed'] for r in out); want = len(EXITS8) * len(out)
    f1 = sum(len(r['proof1']) for r in out); f2 = sum(len(r['proof2']) for r in out)
    ok = total == want and f1 == 0 and f2 == 0
    print(f'RESULT {"PASS" if ok else "FAIL"}: {total} of {want} exits committed in {len(out)} runs; proof1 findings {f1}; proof2 findings {f2}  ({time.time() - t:.0f}s)')
    json.dump({'pass': ok, 'runs': out}, open(os.path.join(run_dir, 'a43_exits.json'), 'w'), indent=1, default=str)
