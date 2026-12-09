"""Gate 9: upgrade at every journal stage, mid-round, with settings pending.

Each stage: a fresh exchange, a request frozen at that stage (a ledger call held at a gate), then
stop (in-flight bounded waits time out), upgrade keeping memory, start, open the gate. After that the
test only advances time: the timers must finish everything (no manual sweep or clear).

  python3 test/py/upgrade.py <run_dir>
"""
import os, sys, json, time
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import blockcheck as BC

E = 10 ** 8
NOTES_SETTINGS = []   # rounds the settings stage waited after the quiet check (information)


def setup():
    lp, u = who(200), who(201)
    e = Env(2, [lp, u])
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 20000 * E, 20000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    return e, lp, u, pid


def hold(e, ledger, method, modes):
    e.call(GOV, ledger, 'setGate', (Text, 'g'), (Bool, False))
    e.call(GOV, ledger, 'setFaults', (Text, method), (Vec(Mode), modes))


def release(e):
    for l in e.ledgers: e.call(GOV, l, 'setGate', (Text, 'g'), (Bool, True))


def wait_quiet(e, pid, rounds=200):
    for _ in range(rounds):
        e.p.advance_time(3 * 10 ** 9); e.run(2)
        w = e.q(e.x, 'openWork')
        if w['pulls'] == 0 and w['legs'] == 0 and e.q(e.x, 'getRound', (Nat, pid)) == []: return True
    return False


def finish(e, pid, name, asks, extra=None):
    quiet = wait_quiet(e, pid)
    p1 = []
    if not quiet: p1.append(f'work still open after the upgrade: {e.q(e.x, "openWork")}')
    if not e.books_ok(): p1.append(f'books differ from ledger balances {e.books_check()}')
    if not all(a for _, a in e.q(e.x, 'audits')): p1.append('pool audit failed')
    p2, by_memo = BC.reconcile(e)
    outs = []
    for u, tin, tout, want in asks:
        o = BC.outcome(e, u, tin, tout, by_memo)
        outs.append(o)
        if o != want: p2.append(f'{u.to_str()[:8]} ended with "{o}", expected "{want}"')
    if extra: p1 += extra()
    return {'stage': name, 'outcomes': outs, 'proof1': p1, 'proof2': p2}


def stage_swap(name, ledger_ix, method, modes, want='output'):
    e, lp, u, pid = setup()
    t0, t1 = e.ledgers
    hold(e, e.ledgers[ledger_ix], method, modes)
    m = e.submit(u, e.x, 'swap', (SwapArgs, e.swap_args(u, t0, 20 * E, [pid], t1)))
    e.run(6)
    frozen = e.status(m) is None
    k = e.stop_upgrade_start()
    release(e)
    r = finish(e, pid, name, [(u, t0, t1, want)])
    r['frozen_before_upgrade'] = frozen; r['rounds_to_stop'] = k
    if not frozen: r['proof1'].append('the request was not frozen at the stage when the upgrade ran')
    return r


def stage_claim():
    e, lp, u, pid = setup()
    t0, t1 = e.ledgers
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'errGeneric': None}] * 60))
    r = e.swap(u, t0, 20 * E, [pid], t1)
    for _ in range(40): e.p.advance_time(6 * 10 ** 9); e.run(2)
    claims = e.q(e.x, 'myClaims', (Prin, u.to_str()))
    is_claim = any(c['state'].startswith('claim') for c in claims)
    e.stop_upgrade_start()
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))
    c = [x for x in e.q(e.x, 'myClaims', (Prin, u.to_str())) if x['state'].startswith('claim')]
    took = e.call(u, e.x, 'takeClaim', (Nat, c[0]['id']), (Opt(Account), [])) if c else None
    res = finish(e, pid, 'payout is a claim', [(u, t0, t1, 'output')])
    res['claim_before_upgrade'] = is_claim; res['take'] = str(took)[:120]
    if not is_claim: res['proof1'].append('no claim formed before the upgrade')
    return res


def stage_round():
    e, lp, u, pid = setup()
    t0, t1 = e.ledgers
    r = e.swap(u, t0, 900 * E, [pid], t1)
    inround = 'ok' in r and r['ok']['stage'].startswith('in round')
    e.stop_upgrade_start()
    res = finish(e, pid, 'mid-round (large order waiting)', [(u, t0, t1, 'output')])
    res['in_round_before_upgrade'] = inround
    if not inround: res['proof1'].append(f'order was not in a round: {r}')
    return res


def stage_add_half():
    e, lp, u, pid = setup()
    t0, t1 = e.ledgers
    hold(e, t1, 'icrc2_transfer_from', [{'hold': 'g'}])
    m = e.submit(u, e.x, 'addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': -600, 'upper': 600, 'amount0': 50 * E, 'amount1': 50 * E,
                                                    'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
    e.run(6)
    frozen = e.status(m) is None
    e.stop_upgrade_start()
    release(e)
    res = finish(e, pid, 'add liquidity, second payment in flight', [])
    pos = [p for p in range(1, e.q(e.x, 'rowCount')) if (e.position(p) or {}).get('owner', None) is not None and e.position(p)['owner'].to_str() == u.to_str()]
    res['positions'] = len(pos); res['frozen_before_upgrade'] = frozen
    if len(pos) != 1: res['proof1'].append(f'expected one position for the person, found {len(pos)}')
    return res


def stage_remove():
    e, lp, u, pid = setup()
    t0, t1 = e.ledgers
    r = e.add(u, pid, -600, 600, 50 * E, 50 * E); pid_pos = pos_id(r['ok'])
    hold(e, t0, 'icrc1_transfer', [{'applyThenHold': 'g'}])
    m = e.submit(u, e.x, 'removeLiquidity', (Nat, pid_pos), (Opt(Nat), []), (Opt(Account), []))
    e.run(6)
    frozen = e.status(m) is None
    e.stop_upgrade_start()
    release(e)
    res = finish(e, pid, 'remove liquidity, payout applied, reply held', [])
    res['frozen_before_upgrade'] = frozen
    if e.position(pid_pos): res['proof1'].append('position still there after removal')
    return res


def stage_settings():
    e, lp, u, pid = setup()
    cur = e.q(e.x, 'getSettings')
    cur = {k: (list(v) if isinstance(v, (list, tuple)) else v) for k, v in cur.items()}
    ps = lambda p: p.to_str() if hasattr(p, 'to_str') else p
    for k in ('hubs', 'launchController', 'feeSplitter'):
        if k in cur: cur[k] = [ps(x) for x in cur[k]]
    if 'launchQuote' in cur: cur['launchQuote'] = ps(cur['launchQuote'])
    cur['roundSec'] = 30
    # the record of whichever build answers (steps B to G): every field is Nat except these
    special = {'feeTiers': Vec(Nat), 'hubs': Vec(Prin), 'launchQuote': Prin, 'launchController': Opt(Prin), 'feeSplitter': Opt(Prin)}
    T = Rec({k: special.get(k, Nat) for k in cur})
    assert e.doors(), 'this harness drives modules governed through the dao_* doors'
    at = e.schedule_settings(roundSec=30)
    e.stop_upgrade_start()
    e.p.set_time(at + 10 ** 9)
    def extra():
        # After an upgrade to a different module (the steady twin of a migrating build, XC_UPGRADE_WASM) PocketIC
        # answers the canister's first messages 3 rounds more slowly than after an upgrade to the same module (measured:
        # an explicit activateSettings is answered at tick 4, not 1; every tick takes milliseconds). So the stage
        # gives the canister up to 10 rounds, without moving the clock, before it reads the setting, and records them.
        k = 0
        while e.q(e.x, 'getSettings')['roundSec'] != 30 and k < 10:
            e.run(1); k += 1
        NOTES_SETTINGS.append(k)
        s = e.q(e.x, 'getSettings')
        return [] if s['roundSec'] == 30 else [f'pending setting not active after the delay (roundSec {s["roundSec"]}, {k} more rounds)']
    return finish(e, pid, 'settings pending', [], extra)


def stage_round_waiting():
    """option B: a large order in the open round and a small swap the same way waiting for the next round,
    across one upgrade; both finish after start, each at its own round's rate"""
    lp, u, u2 = who(200), who(201), who(202)
    e = Env(2, [lp, u, u2])
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 20000 * E, 20000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    r = e.swap(u, t0, 900 * E, [pid], t1)
    r2 = e.swap(u2, t0, 2 * E, [pid], t1)
    nr = e.q(e.x, 'getNextRound', (Nat, pid))
    frozen = 'ok' in r and r['ok']['stage'].startswith('in round') and 'ok' in r2 and nr['waiting'] == [r2['ok']['row']]
    e.stop_upgrade_start()
    res = finish(e, pid, 'open round and the round after it, both holding orders', [(u, t0, t1, 'output'), (u2, t0, t1, 'output')])
    res['frozen_before_upgrade'] = frozen
    if not frozen: res['proof1'].append(f'not frozen as intended: {r} {r2} {nr}')
    return res


def stage_round_from_previous():
    """an open round left by the previous build (which kept no round flow) is upgraded into this one: the
    flow is rebuilt from the round's orders, so a small swap the same way waits, and both finish"""
    prev = os.environ.get('XC_PREV_WASM', os.path.join(ROOT, '.build', 'exchange-prev.wasm'))
    lp, u, u2 = who(200), who(201), who(202)
    e = Env(2, [lp, u, u2], exchange_wasm=prev)
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 20000 * E, 20000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    r = e.swap(u, t0, 900 * E, [pid], t1)
    e.stop_upgrade_start(wasm=os.environ.get('XC_WASM'))
    r2 = e.swap(u2, t0, 2 * E, [pid], t1)
    waited = 'ok' in r2 and r2['ok']['stage'].startswith('in round')
    res = finish(e, pid, 'open round from the previous build, then a small swap its way', [(u, t0, t1, 'output'), (u2, t0, t1, 'output')])
    res['previous_build'] = os.path.basename(prev)
    res['small_swap_waited'] = waited
    if not ('ok' in r and r['ok']['stage'].startswith('in round')): res['proof1'].append(f'large order not in a round: {r}')
    if not waited: res['proof1'].append(f'small swap the round\'s way did not wait after the upgrade: {r2}')
    return res


def stage_during_pass():
    """A1-4: an upgrade while a clear pass is under way. A pass whose clears all fit one replica round cannot
    be stopped between them, so the pass here is long: DURING_POOLS pools (default 30) across 7 tokens, each with a
    full round (maxOrdersPerRound large orders, alternating ways, 3% of a side each), all due in the same second. The
    replica advances one round at a time until the pass has cleared at least one round and not all of them, then the
    exchange is stopped, upgraded and started. A self-call the stopping canister rejects leaves its round due and trips
    nothing; the rounds left clear in the passes after start."""
    lp = who(200); us = [who(210 + i) for i in range(20)]
    e = Env(7, [lp] + us)
    from load11 import open_pair
    n = int(os.environ.get('DURING_POOLS', '30'))
    pairs = [(a, b) for i, a in enumerate(e.ledgers) for b in e.ledgers[i + 1:]]
    made = 0
    for fee, w in ((3000, 887220), (500, 887270), (10000, 887200)):
        for a, b in pairs:
            if made >= n: break
            r = open_pair(e, lp, a, b, fee, -w, w, 10 ** 12, 10 ** 12); assert 'ok' in r, r
            made += 1
    e.settle()
    pools = sorted(e.q(e.x, 'listPools'), key=lambda p: p['id'])
    led = {l.to_str(): l for l in e.ledgers}
    per = e.q(e.x, 'getSettings')['maxOrdersPerRound']
    rows, inround = [], True
    for p in pools:
        a, b = led[pstr(p['token0'])], led[pstr(p['token1'])]
        for k in range(per):
            u = us[k % len(us)]; tin, tout = (a, b) if k % 2 == 0 else (b, a)
            r = e.swap(u, tin, 3 * 10 ** 10, [p['id']], tout, deadline=3_600)
            inround = inround and 'ok' in r and r['ok']['stage'].startswith('in round')
            if 'ok' in r: rows.append(r['ok']['row'])
    pids = [p['id'] for p in pools]
    due = max(e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt'] for pid in pids)
    c0 = e.q(e.x, 'meters')['clears']
    e.p.set_time(due + 10 ** 9)
    at_stop = None
    for _ in range(200):
        e.run(1)
        c = e.q(e.x, 'meters')['clears'] - c0
        if 1 <= c < len(pids): at_stop = c; break
        if c >= len(pids): break
    e.stop_upgrade_start()
    stopped_after = e.q(e.x, 'stopped')
    left = []
    for _ in range(200):
        e.p.advance_time(3 * 10 ** 9); e.run(2)
        w = e.q(e.x, 'openWork')
        left = [pid for pid in pids if e.q(e.x, 'getRound', (Nat, pid))]
        if w['pulls'] == 0 and w['legs'] == 0 and not left: break
    p1 = []
    if not inround: p1.append('not every order was in a round before the pass')
    if at_stop is None: p1.append('not reached: the pass had cleared no round or every round when the stop began')
    if stopped_after['pools'] or stopped_after['openings']: p1.append(f'the upgrade tripped a breaker: {stopped_after}')
    if left: p1.append(f'rounds still open after the upgrade: {left}')
    if not e.books_ok(): p1.append(f'books differ from ledger balances {e.books_check()}')
    if not all(a for _, a in e.q(e.x, 'audits')): p1.append('pool audit failed')
    p2, by_memo = BC.reconcile(e)
    # every order ends traded: its row is done with a paid swap output
    stages = {}
    for rid in rows:
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        ok = row['stage'] == 'done' and any(g['why'] == 'swap output' and g['state'].startswith('paid') for g in row['legs'])
        stages[row['stage'] if ok else 'not traded: ' + row['stage']] = stages.get(row['stage'] if ok else 'not traded: ' + row['stage'], 0) + 1
    bad = {k: v for k, v in stages.items() if k.startswith('not traded')}
    if bad: p2.append(f'orders not traded: {bad}')
    return {'stage': 'upgrade during a clear pass', 'cleared_before_stop': at_stop, 'pools': len(pids), 'orders': len(rows), 'stages': stages,
            'proof1': p1, 'proof2': p2}


def has_isolated_clears():
    w = os.environ.get('XC_WASM') or os.path.join(ROOT, '.build/exchange.wasm')
    return b'clearOne' in open(w, 'rb').read()


STAGES = [
    lambda: stage_swap('pull sent, held before the ledger applies it', 0, 'icrc2_transfer_from', [{'hold': 'g'}]),
    lambda: stage_swap('pull applied, reply held', 0, 'icrc2_transfer_from', [{'applyThenHold': 'g'}]),
    lambda: stage_swap('block check in flight', 0, 'icrc3_get_blocks', [{'hold': 'g'}]),
    lambda: stage_swap('committed, payout held before the ledger applies it', 1, 'icrc1_transfer', [{'hold': 'g'}]),
    lambda: stage_swap('payout applied, reply held', 1, 'icrc1_transfer', [{'applyThenHold': 'g'}]),
    stage_claim, stage_round, stage_add_half, stage_remove, stage_settings,
] + ([stage_round_waiting, stage_round_from_previous] if os.environ.get('GATE9_B', '1') == '1' else []) + ([stage_during_pass] if has_isolated_clears() else [])

if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time(); rep = []
    for f in STAGES:
        try: r = f()
        except Exception as ex:
            import traceback; traceback.print_exc()
            r = {'stage': '?', 'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': ['not run']}
        rep.append(r)
        print(('PASS ' if not r['proof1'] and not r['proof2'] else 'FAIL ') + r['stage'], {k: v for k, v in r.items() if k not in ('stage',)}, flush=True)
    n = sum(1 for r in rep if not r['proof1'] and not r['proof2'])
    print(f'RESULT {n} of {len(rep)} stages  ({time.time() - t:.0f}s)')
    json.dump({'pass': n == len(rep), 'stages': rep, 'settings stage: rounds waited after the quiet check': NOTES_SETTINGS}, open(os.path.join(run_dir, 'upgrade.json'), 'w'), indent=1, default=str)
