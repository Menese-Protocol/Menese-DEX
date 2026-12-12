"""A1, one clear per message (docs/TESTS.md, A1-2 and A1-3).

  python3 test/py/clears.py <run_dir> [cases]      the exchange wasm is XC_WASM, as for every harness
Setup: 7 tokens, POOLS pools across their pairs and fee levels, each with ORDERS large orders (3% of a side, so each
order waits in its pool's round). Time is held while the orders go in, then set past the last due time. From then on
the replica advances one round at a time (no time passes, so only the first timer tick starts a pass), and the
exchange is read between rounds.
cases:
  guard    two clearRounds calls are submitted by governance in the round the timer's pass starts (A1-2; clearRounds
           is a maintenance door: governance's, or anyone's while the exchange is behind)
  breaker  once the pass has cleared some rounds and before it reaches the last due pool A, the DAO stops A (A1-3,
           the still-due re-check)
  cancel   A holds a single order. Once the pass has started and before it reaches A, that order is cancelled and a
           new large order on A opens A's next round (A1-3)
A case whose interleaving was not reached (the pass ended before the action took effect) fails as "not reached"."""
import json, os, sys, time
from xc import *
from load11 import open_pair
import blockcheck as BC

Q96 = 2 ** 96
POOLS = int(os.environ.get('CLEARS_POOLS', '45'))
ORDERS = int(os.environ.get('CLEARS_ORDERS', '60'))
LP = who(1601)
TR = [who(1602 + i) for i in range(20)]
BreakerArg = Rec({'ledger': Prin, 'on': Bool, 'reason': Text, 'pool': Opt(Nat), 'launch': Opt(Nat)})


def setup(single_last=False):
    e = Env(7, [LP] + TR)
    pairs = [(a, b) for i, a in enumerate(e.ledgers) for b in e.ledgers[i + 1:]]
    made = 0
    for fee, w in ((3000, 887220), (500, 887270), (10000, 887200)):
        for a, b in pairs:
            if made >= POOLS: break
            r = open_pair(e, LP, a, b, fee, -w, w, 10 ** 12, 10 ** 12)
            assert 'ok' in r, r
            made += 1
    e.settle()
    pools = sorted(e.q(e.x, 'listPools'), key=lambda p: p['id'])
    led = {l.to_str(): l for l in e.ledgers}
    placed = {}
    for i, p in enumerate(pools):
        n = 1 if (single_last and i == len(pools) - 1) else ORDERS
        t0, t1 = led[pstr(p['token0'])], led[pstr(p['token1'])]
        rows = []
        for k in range(n):
            r = e.swap(TR[k % len(TR)], t0 if k % 2 == 0 else t1, 3 * 10 ** 10, [p['id']], t1 if k % 2 == 0 else t0, deadline=3_600)
            assert 'ok' in r and r['ok']['stage'].startswith('in round'), (p['id'], k, str(r)[:200])
            rows.append((TR[k % len(TR)], r['ok']['row']))
        placed[p['id']] = rows
    due = {pid: e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt'] for pid in placed}
    last = max(due, key=lambda pid: (due[pid], pid))
    return e, pools, placed, due, last, led


def go(e, due):
    e.p.set_time(max(due.values()) + 10 ** 9)


def meters(e):
    m = e.q(e.x, 'meters')
    return {k: m[k] for k in ('clears', 'clearSkips', 'passesMax', 'clearMax')}


def open_rounds(e, pids): return {pid for pid in pids if e.q(e.x, 'getRound', (Nat, pid))}


def still_due(e, pid, due):
    """the round that was due on pid is still open: with carry a cleared round's rest past the
    band carries into a subsequent round on the pool, which is not the round that was due"""
    rd = e.q(e.x, 'getRound', (Nat, pid))
    return bool(rd) and rd[0]['dueAt'] == due[pid]


def drain(e, pids, limit=400):
    """rounds until no due round is left and the meters stop moving"""
    prev, k = None, 0
    while k < limit:
        e.run(1); k += 1
        m = meters(e)
        if m == prev and not [p for p in pids if e.q(e.x, 'getRound', (Nat, p)) and e.q(e.x, 'getRound', (Nat, p))[0]['dueAt'] <= e.now()
                                 and not any(x == p for x, _ in e.q(e.x, 'stopped')['pools'])]:
            return k
        prev = m
    return k


def end_checks(e, p2):
    e.p.advance_time(3_700 * 10 ** 9); e.run(6); e.settle(200)
    found, _ = BC.reconcile(e); p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')


def case_guard():
    e, pools, placed, due, last, led = setup()
    pids = list(placed)
    p1, p2 = [], []
    go(e, due)
    msgs = [e.submit(GOV, e.x, 'clearRounds'), e.submit(GOV, e.x, 'clearRounds')]
    k = drain(e, pids)
    m = meters(e)
    out = {'case': 'guard', 'pools': len(pids), 'orders': ORDERS, 'rounds_run': k, 'meters': m, 'replies': [str(e.status(x))[:80] for x in msgs]}
    if m['passesMax'] != 1: p1.append(f'{m["passesMax"]} passes ran at once')
    if m['clearSkips'] != 0: p1.append(f'{m["clearSkips"]} clears found their round already gone or not due (a second pass)')
    if m['clears'] != len(pids): p2.append(f'{m["clears"]} clears for {len(pids)} due rounds')
    left = open_rounds(e, pids)
    if left: p2.append(f'rounds still open after the pass: {sorted(left)[:10]}')
    end_checks(e, p2)
    return out, p1, p2


def case_breaker():
    e, pools, placed, due, last, led = setup()
    pids = list(placed)
    p1, p2 = [], []
    rec = next(p for p in pools if p['id'] == last)
    go(e, due)
    reached, k, msg = False, 0, None
    while k < 200:
        e.run(1); k += 1
        m = meters(e)
        if m['clears'] >= 1 and still_due(e, last, due):
            msg = e.submit(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': pstr(rec['token0']), 'on': True, 'reason': 'clears test', 'pool': [last], 'launch': []}))
            e.run(1); k += 1
            reached = still_due(e, last, due) and meters(e)['clears'] < len(pids)
            break
        if m['clears'] >= len(pids): break
    k += drain(e, pids)
    m = meters(e)
    st = dict(e.q(e.x, 'stopped')['pools'])
    out = {'case': 'breaker', 'pool_A': last, 'rounds_run': k, 'meters': m, 'reached': reached, 'breaker_reply': str(e.status(msg))[:120] if msg else None,
           'stopped': {str(x): v[:60] for x, v in st.items()}}
    if not reached: p1.append('not reached: the breaker did not land while the pass was before pool A')
    else:
        if not still_due(e, last, due): p1.append(f'pool A ({last}) was stopped while its round was due, and its round was cleared anyway')
        if last not in st: p2.append(f'pool A is not listed as stopped: {st}')
        others = {p for p in pids if p != last and still_due(e, p, due)}
        if others: p2.append(f'other rounds left open: {sorted(others)[:10]}')
        # the stopped pool's orders can be cancelled, each returning its input
        for u, rid in placed[last][:5]:
            c = e.call(u, e.x, 'cancelOrder', (Nat, rid))
            if 'ok' not in c: p2.append(f'cancel of row {rid} on the stopped pool: {str(c)[:120]}')
        # a stopped pool takes no new order and is not routed
        t0, t1 = led[pstr(rec['token0'])], led[pstr(rec['token1'])]
        r = e.swap(TR[-1], t0, 10 ** 6, [last], t1)
        out['swap_on_stopped'] = str(r)[:120]
        if 'err' not in r or 'pool stopped' not in r['err']: p2.append(f'a swap on the stopped pool: {str(r)[:120]}')
        br = e.q(e.x, 'bestRoute', (Prin, t0.to_str()), (Nat, 10 ** 6), (Prin, t1.to_str()))
        if br and last in list(br[0]['route']): p2.append(f'bestRoute uses the stopped pool: {br}')
        # the DAO clears the breaker; the round, still due, clears in the next pass
        e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': pstr(rec['token0']), 'on': False, 'reason': '', 'pool': [last], 'launch': []}))
        e.p.advance_time(10 ** 9); e.run(1); k += drain(e, pids)
        rdA = e.q(e.x, 'getRound', (Nat, last))
        out['after_clear'] = {'stopped': e.q(e.x, 'stopped')['pools'], 'round_A_due': still_due(e, last, due), 'round_A_now': rdA[0]['dueAt'] if rdA else None,
                              'due_A': due[last], 'meters': meters(e)}
        if still_due(e, last, due): p2.append('pool A\'s round did not clear after its breaker was cleared')
    end_checks(e, p2)
    return out, p1, p2


def case_cancel():
    e, pools, placed, due, last, led = setup(single_last=True)
    pids = list(placed)
    p1, p2 = [], []
    rec = next(p for p in pools if p['id'] == last)
    t0, t1 = led[pstr(rec['token0'])], led[pstr(rec['token1'])]
    (u, rid), = placed[last]
    go(e, due)
    reached, k, new, joined = False, 0, None, None
    cmsg = nmsg = None
    while k < 200:
        e.run(1); k += 1
        if cmsg is None and meters(e)['clears'] >= 1 and last in open_rounds(e, [last]):
            cmsg = e.submit(u, e.x, 'cancelOrder', (Nat, rid))
            nmsg = e.submit(TR[-1], e.x, 'swap', (SwapArgs, e.swap_args(TR[-1], t0, 3 * 10 ** 10, [last], t1, deadline=3_600)))
            continue
        if nmsg is not None and new is None:
            st = e.status(nmsg)
            if st is not None:
                new = st
                rd = e.q(e.x, 'getRound', (Nat, last))
                reached = meters(e)['clears'] < len(pids)
                joined = {'round': rd[0] if rd else None, 'due_now': bool(rd) and rd[0]['dueAt'] <= e.now()}
                break
        if meters(e)['clears'] >= len(pids): break
    k += drain(e, pids)
    m = meters(e)
    rd = e.q(e.x, 'getRound', (Nat, last))
    nrow = new['ok']['row'] if isinstance(new, dict) and 'ok' in new else None
    nview = e.q(e.x, 'getRow', (Nat, nrow))[0] if nrow is not None else None
    out = {'case': 'cancel', 'pool_A': last, 'rounds_run': k, 'meters': m, 'reached': reached, 'cancel': str(e.status(cmsg))[:160] if cmsg else None,
           'new_order': str(new)[:200], 'joined': joined, 'round_A_at_end': rd[0] if rd else None, 'new_order_stage': nview['stage'] if nview else None}
    if not reached: p1.append('not reached: the new order\'s reply came after the pass had cleared every round')
    else:
        # the cancelled order's round stays in place, empty and due, so the new order joins that due round; a round
        # that was not yet due when the new order joined must still be open
        if joined and joined['round'] and not joined['due_now'] and (not rd or nrow not in list(rd[0]['orders'])):
            p1.append(f'pool A\'s round was cleared before it was due: joined {joined}, new order {nview["stage"] if nview else None}')
        if joined and joined['due_now'] and nview and nview['stage'].startswith('in round') and rd and rd[0]['dueAt'] <= e.now():
            p2.append(f'pool A\'s due round with the new order was not cleared: {rd}')
        others = open_rounds(e, [p for p in pids if p != last])
        if others: p2.append(f'other rounds left open: {sorted(others)[:10]}')
    end_checks(e, p2)
    return out, p1, p2


CASES = {'guard': case_guard, 'breaker': case_breaker, 'cancel': case_cancel}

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
        json.dump(rec, open(os.path.join(run_dir, 'clears.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: one clear per message, {len(names)} cases; failing {bad}  ({time.time() - t:.0f}s)')
