"""docs/TESTS.md, cancel exits: a cancel at the clear.
  python3 test/py/cancel_at_clear.py <run_dir>            the exchange wasm is XC_WASM
  C1 an order in an open round, cancelled by its owner: the reply leaves it in the round; nothing comes back before
     the clear; at the clear it takes its fill, and its output and its returned rest equal the second implementation's
     on a snapshot of the pool taken just before (roundref, arrival allocation, prorated floor)
  C2 an order in the waiting lane, cancelled: it comes back whole at once, before the clear
  C3 an order in an open round while trading is paused, cancelled: it comes back whole at once
  Books equal the ledgers at the end."""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault('GATE6_CARRY', '1')
from xc import *
import roundref as RR
from v3pool import PoolSim

E8 = 10 ** 8


def legs(row, why): return sum(l['amount'] for l in row['legs'] if l['why'] == why)


def c5(out):
    """C5, on the ML-10 plant build: a round past dueAt + roundSec, its clear failing, so the cancel is
    immediate and whole"""
    lp, a = who(710), who(711)
    e = Env(2, [lp, a]); t0, t1 = e.ledgers
    e.open_pool(lp, 500, 2 ** 96, -887270, 887270, 10000 * E8, 10000 * E8)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.set_settings(largeOrderBps=10)
    rs = e.q(e.x, 'getSettings')['roundSec']
    r = e.swap(a, t0, 300 * E8, [pid], t1); rid = r['ok']['row']
    due = e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt']
    for _ in range(3):
        e.p.set_time(max(e.now(), due + (rs + 2) * 10 ** 9)); e.run(3)
    still = e.q(e.x, 'getRow', (Nat, rid))[0]['stage']
    e.call(a, e.x, 'cancelOrder', (Nat, rid)); e.settle(hold=True)
    row = e.q(e.x, 'getRow', (Nat, rid))[0]
    res = {'C5': {'stage before the cancel': still, 'stage': row['stage'], 'refund': legs(row, 'refund')}}
    fails = []
    if not still.startswith('in round'): fails.append(f'C5: the round did not stay due (stage {still}); the plant did not hold it')
    if not row['stage'].startswith('refused') or legs(row, 'refund') != 300 * E8: fails.append(f'C5: not back whole at once on a round past due: {res["C5"]}')
    json.dump({'cases': res, 'fails': fails}, open(os.path.join(out, 'cancel_at_clear.json'), 'w'), indent=1, default=str)
    print(res, flush=True)
    print(f'RESULT {"PASS" if not fails else "FAIL"}: cancel at the clear, C5 (a round past due); fails {fails}', flush=True)


def main():
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    if os.environ.get('CAC_ONLY') == 'C5': return c5(out)
    lp, a, b, c = who(700), who(701), who(702), who(703)
    e = Env(2, [lp, a, b, c])
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10000 * E8, 10000 * E8)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.set_settings(largeOrderBps=10)
    cap = e.q(e.x, 'getSettings')['tickCap']
    res, fails = {}, []
    # C1 and C2 in one round
    ra = e.swap(a, t0, 300 * E8, [pid], t1)
    if not ra.get('ok', {}).get('stage', '').startswith('in round'): fails.append(f'C1: the large order did not join a round: {ra}')
    rid_a = ra['ok']['row']
    rb = e.swap(b, t0, 2 * E8, [pid], t1)
    rid_b = rb['ok']['row']
    waiting = e.q(e.x, 'getNextRound', (Nat, pid))['waiting']
    if rid_b not in waiting: fails.append(f'C2: the small order is not in the waiting lane: {rb}, waiting {waiting}')
    b_before = e.bal(t0, b)
    cb = e.call(b, e.x, 'cancelOrder', (Nat, rid_b)); e.settle(hold=True)
    row_b = e.q(e.x, 'getRow', (Nat, rid_b))[0]
    res['C2'] = {'reply': str(cb)[:160], 'stage': row_b['stage'], 'refund': legs(row_b, 'refund'), 'back': e.bal(t0, b) - b_before}
    if not row_b['stage'].startswith('refused') or legs(row_b, 'refund') != 2 * E8:
        fails.append(f'C2: not back whole at once: {res["C2"]}')
    a_before = e.bal(t0, a)
    ca = e.call(a, e.x, 'cancelOrder', (Nat, rid_a))
    row_a = e.q(e.x, 'getRow', (Nat, rid_a))[0]
    res['C1 reply'] = {'reply_stage': ca.get('ok', {}).get('stage'), 'result': row_a['result'][:80]}
    if not row_a['stage'].startswith('in round'): fails.append(f'C1: the cancel took the order out of its round at once: {row_a["stage"]}')
    e.settle(hold=True)
    if e.bal(t0, a) != a_before: fails.append('C1: input came back before the clear')
    sim = PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))
    sol, removed = RR.clear(sim, [{'id': rid_a, 'z': True, 'gross': 300 * E8, 'floor': 0, 'amount': 300 * E8}], cap, prorate=True)
    fl = next(f for f in sol['fills'] if f['id'] == rid_a) if sol else None
    e.cancel_through_clear(a, rid_a, already=True)
    row_a = e.q(e.x, 'getRow', (Nat, rid_a))[0]
    res['C1'] = {'stage': row_a['stage'], 'result': row_a['result'][:120], 'out': legs(row_a, 'swap output'), 'rest': legs(row_a, 'unfilled part'),
                 'second implementation': {'out': fl and fl['out'], 'refund': fl and fl['refund'], 'removed': removed}}
    if fl is None or legs(row_a, 'swap output') != fl['out'] or legs(row_a, 'unfilled part') != fl['refund'] or fl['out'] <= 0:
        fails.append(f'C1: the clear\'s fill and rest differ from the second implementation: {res["C1"]}')
    if not row_a['stage'].startswith('done') and not row_a['stage'].startswith('committed'): fails.append(f'C1: stage after the clear {row_a["stage"]}')
    # C3: paused
    rc = e.swap(c, t0, 300 * E8, [pid], t1)
    rid_c = rc['ok']['row']
    if e.doors(): e.call(GOV, e.x, 'dao_pause', (Bool, True))
    else: e.call(GOV, e.x, 'setPaused', (Bool, True))
    cc = e.call(c, e.x, 'cancelOrder', (Nat, rid_c)); e.settle(hold=True)
    row_c = e.q(e.x, 'getRow', (Nat, rid_c))[0]
    res['C3'] = {'paused': e.q(e.x, 'isPaused'), 'stage': row_c['stage'], 'refund': legs(row_c, 'refund')}
    if not res['C3']['paused'] or not row_c['stage'].startswith('refused') or legs(row_c, 'refund') != 300 * E8:
        fails.append(f'C3: not back whole at once while paused: {res["C3"]}')
    if e.doors(): e.call(GOV, e.x, 'dao_pause', (Bool, False))
    else: e.call(GOV, e.x, 'setPaused', (Bool, False))
    e.settle(hold=False)
    # C4: the order's pool is stopped by its breaker: the cancel is immediate, whole
    BreakerArg = Rec({'ledger': Prin, 'on': Bool, 'reason': Text, 'pool': Opt(Nat), 'launch': Opt(Nat)})
    rd4 = e.swap(c, t0, 300 * E8, [pid], t1); rid4 = rd4['ok']['row']
    e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': t0.to_str(), 'on': True, 'reason': 'C4', 'pool': [pid], 'launch': []}))
    e.call(c, e.x, 'cancelOrder', (Nat, rid4)); e.settle(hold=True)
    row4 = e.q(e.x, 'getRow', (Nat, rid4))[0]
    res['C4'] = {'stage': row4['stage'], 'refund': legs(row4, 'refund')}
    if not row4['stage'].startswith('refused') or legs(row4, 'refund') != 300 * E8: fails.append(f'C4: not back whole at once on a stopped pool: {res["C4"]}')
    e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': t0.to_str(), 'on': False, 'reason': '', 'pool': [pid], 'launch': []}))
    e.settle(hold=False)
    # C6: a round a moment past due (less than roundSec): the cancel waits for a clear and takes it
    rd6 = e.swap(c, t0, 300 * E8, [pid], t1); rid6 = rd6['ok']['row']
    due6 = e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt']
    e.p.set_time(due6 + 10 ** 9)
    c6 = e.call(c, e.x, 'cancelOrder', (Nat, rid6))
    st6 = c6.get('ok', {}).get('stage', '')
    e.cancel_through_clear(c, rid6, already=True)
    row6 = e.q(e.x, 'getRow', (Nat, rid6))[0]
    res['C6'] = {'reply_stage': st6, 'stage': row6['stage'], 'result': row6['result'][:100], 'out': legs(row6, 'swap output'), 'rest': legs(row6, 'unfilled part')}
    if not st6.startswith('in round') or legs(row6, 'swap output') <= 0: fails.append(f'C6: a moment past due, the cancel did not wait for a clear: {res["C6"]}')
    e.settle(hold=False)
    res['books'] = e.books_ok()
    if not e.books_ok(): fails.append('books differ from the ledgers')
    json.dump({'cases': res, 'fails': fails}, open(os.path.join(out, 'cancel_at_clear.json'), 'w'), indent=1, default=str)
    for k, v in res.items(): print(k, v, flush=True)
    print(f'RESULT {"PASS" if not fails else "FAIL"}: cancel at the clear, C1 to C4 and C6; fails {fails}', flush=True)


if __name__ == '__main__':
    main()
