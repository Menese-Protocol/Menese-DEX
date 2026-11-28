"""B1, a cancel rebuilds the round's marks (docs/TESTS.md, B1-1 to B1-3).

  python3 test/py/cancel_marks.py <run_dir>          the exchange wasm is XC_WASM, as for every harness
cases:
  one    a large order, then its cancel; then a small swap the same way (B1-1)
  left   two large orders the same way, then one cancel; then a small swap the same way (B1-2)
  both   a large order each way, both cancelled; then a small swap each way (B1-3)
A small swap moves the price well inside instantCapBps from the round's opening price, so with no marked way it
trades at once (stage "committed" or "done" in its reply, its output paid before any time passes). Time is held for
every case: no round clears while it runs."""
import json, os, sys, time
from xc import *
import blockcheck as BC

Q96 = 2 ** 96
LP, U1, U2, W, V = who(1101), who(1102), who(1103), who(1104), who(1105)
LARGE = 3 * 10 ** 10      # about 3% of a side of the pool: the price moves past largeOrderBps (100 bps)
SMALL = 10 ** 6           # 0.0001% of a side: far inside instantCapBps (100 bps)


def setup():
    e = Env(2, [LP, U1, U2, W, V])
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    e.settle()
    p = e.q(e.x, 'listPools')[0]
    t0 = next(l for l in e.ledgers if l.to_str() == p['token0'].to_str())
    t1 = next(l for l in e.ledgers if l.to_str() == p['token1'].to_str())
    return e, t0, t1, p['id']


def order(e, u, tin, tout, pid, amt):
    r = e.swap(u, tin, amt, [pid], tout, deadline=3_600)
    return r


def stage_of(r):
    return r['ok']['stage'] if isinstance(r, dict) and 'ok' in r else str(r)[:160]


def small(e, tin, tout, pid):
    b0 = e.bal(tout, V)
    r = order(e, V, tin, tout, pid, SMALL)
    return {'stage': stage_of(r), 'out_paid': e.bal(tout, V) - b0, 'row': r['ok']['row'] if 'ok' in r else None}


def instant(s): return s['stage'] in ('committed', 'done') and s['out_paid'] > 0


def nxt(e, pid):
    v = e.q(e.x, 'getNextRound', (Nat, pid))
    return {'way0': v['way0'], 'way1': v['way1'], 'n0': v['n0'], 'n1': v['n1'], 'waiting': list(v['waiting'])}


def cancel(e, u, r):
    return e.call(u, e.x, 'cancelOrder', (Nat, r['ok']['row']))


def finish(e, out, p2):
    e.p.advance_time(3_700 * 10 ** 9); e.run(4); e.settle(200)
    found, _ = BC.reconcile(e); p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    w = e.q(e.x, 'openWork')
    if pl_open(w)[0]: p2.append(f'open pulls at the end: {w}')
    out['end_openWork'] = w


def case_one():
    e, t0, t1, pid = setup()
    p1, p2 = [], []
    a = order(e, U1, t0, t1, pid, LARGE)
    marked = nxt(e, pid)
    c = cancel(e, U1, a)
    after = nxt(e, pid)
    s = small(e, t0, t1, pid)
    out = {'case': 'one', 'large': stage_of(a), 'marked': marked, 'cancel': stage_of(c), 'after_cancel': after, 'small': s}
    if not stage_of(a).startswith('in round'): p1.append(f'the large order did not join a round: {stage_of(a)}')
    if not marked['way0']: p1.append(f'the large order did not mark its way: {marked}')
    if not instant(s): p1.append(f'small swap after the cancel: {s}, not traded at once')
    if after['way0'] or after['way1'] or after['n0'] or after['n1']: p2.append(f'round after the cancel: {after}, not empty and unmarked')
    finish(e, out, p2)
    return out, p1, p2


def case_left():
    e, t0, t1, pid = setup()
    p1, p2 = [], []
    a = order(e, U1, t0, t1, pid, LARGE)
    b = order(e, U2, t0, t1, pid, LARGE)
    c = cancel(e, U1, a)
    after = nxt(e, pid)
    s = small(e, t0, t1, pid)
    out = {'case': 'left', 'large': [stage_of(a), stage_of(b)], 'cancel': stage_of(c), 'after_cancel': after, 'small': s}
    if not after['way0']: p1.append(f'with one order left its way is not marked: {after}')
    if instant(s): p1.append(f'small swap the marked way traded at once: {s}')
    if s['row'] is not None and s['row'] not in after['waiting'] and s['row'] not in nxt(e, pid)['waiting']:
        p2.append(f'small swap row {s["row"]} not waiting for the round after: {nxt(e, pid)}')
    if after['n0'] == 0: p2.append(f'flow lost the order left: {after}')
    finish(e, out, p2)
    return out, p1, p2


def case_both():
    e, t0, t1, pid = setup()
    p1, p2 = [], []
    a = order(e, U1, t0, t1, pid, LARGE)
    b = order(e, W, t1, t0, pid, 2 * LARGE)
    marked = nxt(e, pid)
    ca, cb = cancel(e, U1, a), cancel(e, W, b)
    after = nxt(e, pid)
    s0 = small(e, t0, t1, pid); s1 = small(e, t1, t0, pid)
    out = {'case': 'both', 'marked': marked, 'cancels': [stage_of(ca), stage_of(cb)], 'after_cancel': after, 'small': [s0, s1]}
    if not (marked['way0'] and marked['way1']): p1.append(f'both ways not marked before the cancels: {marked}')
    if not instant(s0) or not instant(s1): p1.append(f'small swaps after both cancels: {s0}, {s1}')
    if after['way0'] or after['way1']: p2.append(f'ways marked after both cancels: {after}')
    finish(e, out, p2)
    return out, p1, p2


def case_one_clear():
    """B1-1 under P: a cancel at the clear leaves the way marked; a small same-way swap waits; the large order takes
    the clear (its rest back), and the small swap trades in the round after"""
    e, t0, t1, pid = setup()
    p1, p2 = [], []
    a = order(e, U1, t0, t1, pid, LARGE)
    c = cancel(e, U1, a)
    after = nxt(e, pid)
    s = small(e, t0, t1, pid)
    if not after['way0']: p1.append(f'the way was unmarked at a cancel that waits for its clear: {after}')
    if instant(s): p1.append(f'a small same-way swap traded at once while the cancelled order still waits for its clear: {s}')
    e.step_until_out_of_rounds([a['ok']['row']])
    ra = e.q(e.x, 'getRow', (Nat, a['ok']['row']))[0]
    if ra['stage'].startswith('in round') or not any(l['why'] == 'swap output' for l in ra['legs']): p1.append(f'the large order did not take its clear: {ra["stage"]} {ra["result"][:80]}')
    if s['row'] is not None:
        e.step_until_out_of_rounds([s['row']])
        rs = e.q(e.x, 'getRow', (Nat, s['row']))[0]
        if rs['stage'].startswith('in round') or not any(l['why'] == 'swap output' for l in rs['legs']): p1.append(f'the small swap did not trade in the round after: {rs["stage"]}')
    out = {'case': 'one_clear', 'cancel': stage_of(c), 'after_cancel': after, 'small': s, 'large_after': ra['result'][:120]}
    finish(e, out, p2)
    return out, p1, p2


def case_one_paused():
    """B1-1 with an immediate cancel (paused, then resumed): the marks are rebuilt at once and a small same-way swap
    trades at once"""
    e, t0, t1, pid = setup()
    p1, p2 = [], []
    a = order(e, U1, t0, t1, pid, LARGE)
    if e.doors(): e.call(GOV, e.x, 'dao_pause', (Bool, True))
    else: e.call(GOV, e.x, 'setPaused', (Bool, True))
    c = cancel(e, U1, a)
    if e.doors(): e.call(GOV, e.x, 'dao_pause', (Bool, False))
    else: e.call(GOV, e.x, 'setPaused', (Bool, False))
    after = nxt(e, pid)
    s = small(e, t0, t1, pid)
    out = {'case': 'one_paused', 'cancel': stage_of(c), 'after_cancel': after, 'small': s}
    if not stage_of(c).startswith('refused'): p1.append(f'the cancel while paused was not immediate: {stage_of(c)}')
    if after['way0'] or after['way1'] or after['n0'] or after['n1']: p1.append(f'round after the immediate cancel: {after}, not empty and unmarked')
    if not instant(s): p1.append(f'small swap after the immediate cancel: {s}, not traded at once')
    finish(e, out, p2)
    return out, p1, p2


def case_both_clear():
    """B1-3 under P: both orders cancelled at their clear: both ways stay marked until it; small swaps either way wait"""
    e, t0, t1, pid = setup()
    p1, p2 = [], []
    a = order(e, U1, t0, t1, pid, LARGE)
    b = order(e, W, t1, t0, pid, 2 * LARGE)
    ca, cb = cancel(e, U1, a), cancel(e, W, b)
    after = nxt(e, pid)
    s0 = small(e, t0, t1, pid); s1 = small(e, t1, t0, pid)
    if not (after['way0'] and after['way1']): p1.append(f'ways unmarked at cancels that wait for their clear: {after}')
    if instant(s0) or instant(s1): p1.append(f'a small swap traded at once while both cancelled orders wait: {s0}, {s1}')
    e.step_until_out_of_rounds([a['ok']['row'], b['ok']['row']] + [x['row'] for x in (s0, s1) if x['row'] is not None])
    out = {'case': 'both_clear', 'cancels': [stage_of(ca), stage_of(cb)], 'after_cancel': after, 'small': [s0, s1]}
    finish(e, out, p2)
    return out, p1, p2


# B1 under cancel exits (one and both read before P, kept as information)
CASES = {'one_clear': case_one_clear, 'one_paused': case_one_paused, 'left': case_left, 'both_clear': case_both_clear}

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
    json.dump(rec, open(os.path.join(run_dir, 'cancel_marks.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: cancel marks, {len(names)} cases; failing {bad}  ({time.time() - t:.0f}s)')
