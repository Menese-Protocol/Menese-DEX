"""Gate 4, proof 1: the regression tests R1 to R10 on the exchange (docs/TESTS.md).

  python3 test/py/regress.py <run_dir>
"""
import os, re, sys, json, time
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import v3ref as R

E = 10 ** 8
results = {}
R4_ROUNDS = 60     # clears R4 follows: covers ceil(defaultDeadlineSec / roundSec) + 2 = 42 at the defaults


def pstr(p): return p.to_str() if hasattr(p, "to_str") else str(p)


def check(name, ok, info):
    results[name] = {'pass': bool(ok), 'info': info}
    print(('PASS ' if ok else 'FAIL ') + name, info, flush=True)


def holdings(e, u):
    return [e.bal(l, u) for l in e.ledgers]


def gains(before, after):
    return [a - b for a, b in zip(after, before)]


def stage(rcpt):
    return rcpt['ok']['stage'] if 'ok' in rcpt else 'err: ' + rcpt['err']


def base_pool(e, lp):
    """A pool with a full-range position and several ranges around the price (shape of the old suite)."""
    r = e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 900 * E, 900 * E); pid = e.q(e.x, 'listPools')[0]['id']
    for lo, hi, a in ((-9000, -5400, 2500), (-7500, -6900, 800), (-7140, -7020, 600), (-6000, -4800, 700), (5400, 9000, 2500), (6900, 7500, 800), (-600, 600, 1000)):
        e.add(lp, pid, lo, hi, a * E, a * E)
    return pid


def r1():
    lp, trader, att, pauper = who(20), who(21), who(22), who(23)
    e = Env(2, [lp, trader, att])
    e.instant_lane()
    pid = base_pool(e, lp)
    t0, t1 = e.ledgers
    for k in range(10):
        e.swap(trader, t0 if k % 2 else t1, 37 * E, [pid], t1 if k % 2 else t0)
    h0 = e.state_hash()
    outs = []
    for z in (True, False):
        r = e.swap(pauper, t0 if z else t1, 10 ** 24, [pid], t1 if z else t0)
        outs.append(stage(r) if 'ok' in r else r['err'][:60])
    e.settle()
    same = e.state_hash() == h0
    # the attack: a range just above the price, an unpaid swap that would cross all of it, then withdraw
    before = holdings(e, att)
    tick = e.pool(pid)['tick']; lo = (tick // 60 + 2) * 60
    m = e.add(att, pid, lo, lo + 60, 1000 * E, 0); posid = pos_id(m['ok'])
    e.swap(pauper, t1, 10 ** 24, [pid], t0)
    e.remove(att, posid); e.settle()
    g = gains(before, holdings(e, att))
    check('R1 refused unpaid swap writes nothing', same and all(x <= 0 for x in g) and e.books_ok(),
          f'state unchanged={same}; replies {outs}; attacker gain token0 {g[0]} token1 {g[1]} (units); books={e.books_ok()}')


def r2(z):
    lp, x, y = who(30), who(31), who(32)
    e = Env(2, [lp, x, y])
    e.instant_lane()
    pid = base_pool(e, lp)
    t0, t1 = e.ledgers
    tin, tout = (t0, t1) if z else (t1, t0)
    e.swap(y, tin, E, [pid], tout)
    price = e.pool(pid)['sqrtPriceX96']
    lim = price * (10 ** 6 - 1) // 10 ** 6 if z else price * (10 ** 6 + 1) // 10 ** 6 + 1
    bx = holdings(e, x)
    # X's payment is held at the ledger for 20 rounds; Y's swap moves the price past X's limit meanwhile
    # X's payment is held at the ledger until Y's swap has moved the price past X's limit
    e.call(GOV, tin, 'setGate', (Text, 'x'), (Bool, False))
    e.call(GOV, tin, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'hold': 'x'}]))
    mx = e.submit(x, e.x, 'swap', (SwapArgs, e.swap_args(x, tin, 50 * E, [pid], tout, 0, lim)))
    e.run(3)
    ry = e.swap(y, tin, 50 * E, [pid], tout)
    held = e.status(mx) is None
    e.call(GOV, tin, 'setGate', (Text, 'x'), (Bool, True))
    rx = None
    for _ in range(200):
        e.run(1); rx = e.status(mx)
        if rx: break
    e.settle()
    nx = holdings(e, x)
    g = gains(bx, nx)
    fee = 10_000
    gi = g[0] if z else g[1]; go = g[1] if z else g[0]
    refused = 'ok' in rx and rx['ok']['stage'].startswith('refused')
    moved = 'ok' in ry and ry['ok']['stage'] == 'done'
    ok = held and moved and refused and go == 0 and -2 * fee <= gi <= 0 and e.books_ok()
    check(f'R2 price limit checked at commit ({"selling" if z else "buying"})', ok,
          f'held while the other swap ran={held}; other swap done={moved}; limited swap: {rx["ok"]["stage"] if "ok" in rx else rx}; change in token in {gi}, token out {go}; books={e.books_ok()}')


def r3(z):
    lp, tr = who(40), who(41)
    e = Env(2, [lp, tr])
    e.instant_lane()
    r = e.open_pool(lp, 3000, 2 ** 96, -6000, 6000, 10000 * E, 10000 * E); pid = e.q(e.x, 'listPools')[0]['id']
    lw = e.position(pos_id(r['ok']))['liquidity']
    e.add(lp, pid, -600, 600, 1000 * E, 1000 * E)
    t0, t1 = e.ledgers
    r = e.swap(tr, t0 if z else t1, 3000 * E, [pid], t1 if z else t0)
    if 'ok' in r and r['ok']['stage'].startswith('in round'):
        e.settle(); r = {'ok': e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0]}
    p = e.pool(pid)
    crossed = p['tick'] < -600 if z else p['tick'] >= 600
    ok = crossed and p['liquidity'] == lw and stage(r) == 'done' and e.books_ok()
    check(f'R3 crossing one initialized tick keeps liquidity ({"selling" if z else "buying"})', ok,
          f'tick now {p["tick"]}, crossed={crossed}; liquidity {p["liquidity"]} expected {lw}; request {stage(r)}')


def r4(full=False):
    """carry. Each clear before the rest comes back is checked against the second implementation
    (test/py/rounds.py check_round on a snapshot taken before it), which fills the order to the band and carries the
    rest. The rest comes back whole once the deadline passes (at the first clear past it), or once a round can fill
    none of it: a return before the deadline is accepted only when the second implementation, on that clear's
    snapshot, removes the order or fills it below max(minShare, 1). (a) one position over ticks -600 to 600;
    (b, full) one full-range position, where only the deadline may return it. The loop follows at most R4_ROUNDS
    clears."""
    import roundref as RR
    import rounds as RD
    from v3pool import PoolSim
    RD.CARRY = True
    lp, tr = who(50), who(51)
    e = Env(2, [lp, tr])
    lo, hi = (-887220, 887220) if full else (-600, 600)
    e.open_pool(lp, 3000, 2 ** 96, lo, hi, 100 * E, 100 * E); pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    st = e.q(e.x, 'getSettings')
    cap, dl, rsec = st['tickCap'], st['defaultDeadlineSec'], st['roundSec']
    res1 = e.pool(pid)['reserve1']
    found, clears = [], []
    c0 = e.p.get_cycles_balance(e.x)
    t_call = e.now()
    r = e.swap(tr, t0, 50000 * E, [pid], t1)
    c1 = e.p.get_cycles_balance(e.x)
    deadline = t_call + dl * 10 ** 9
    in_round = 'ok' in r and r['ok']['stage'].startswith('in round')
    if not in_round: found.append(f'did not join its round: {str(r)[:200]}')
    rid = r['ok']['row'] if 'ok' in r else None
    cur = {'id': rid, 'z': t0.bytes < t1.bytes, 'gross': 50000 * E, 'floor': 0, 'user': tr}
    returned, past_seen, why_back = False, False, None
    for k in range(R4_ROUNDS if in_round else 0):
        rd = e.q(e.x, 'getRound', (Nat, pid))
        if not rd: found.append(f'clear {k + 1}: no round open while {cur["gross"]} is carried'); break
        due = rd[0]['dueAt']
        sim = PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))
        ca = e.p.get_cycles_balance(e.x)
        e.p.set_time(max(e.now(), due + 10 ** 9)); at = e.now()
        for _ in range(60):
            e.run(1)
            nr = e.q(e.x, 'getRound', (Nat, pid))
            if not nr or nr[0]['dueAt'] != due: break
        e.settle(hold=True)
        cost = ca - e.p.get_cycles_balance(e.x)
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        left = RD.carry_left(e, rid)
        clears.append({'at_s': (at - t_call) / 1e9, 'cost': cost, 'left': left, 'stage': row['stage']})
        if 'the rest returned' in row['result'] or row['stage'] == 'done':
            returned = True
            if at < deadline - 10 ** 9:
                # before the deadline: only a floor miss on this clear's snapshot may return it, and never in (b)
                ords = [{x: cur[x] for x in ('id', 'z', 'gross', 'floor', 'amount') if x in cur}]
                sol0, removed0 = RR.clear(sim, ords, cap, prorate=True)
                f0 = next((f for f in sol0['fills'] if f['id'] == rid), None) if sol0 else None
                miss = rid in removed0 or f0 is None or f0['out'] < max(RR.floor_of(ords[0], f0, True), 1)
                why_back = f'floor miss at clear {k + 1}, {(deadline - at) / 1e9:.1f} s before the deadline' if miss else None
                if full or not miss:
                    found.append(f'clear {k + 1}: an early return with no floor miss, {(deadline - at) / 1e9:.1f} s before its deadline '
                                 f'(second implementation: {"removed" if rid in removed0 else f0}): {row["result"][:160]}')
            elif at > deadline + 10 ** 9:
                why_back = f'deadline, at clear {k + 1}, {(at - deadline) / 1e9:.1f} s after it'
                if past_seen: found.append(f'clear {k + 1}: a late return: an earlier clear was past the deadline and the rest stayed carried')
            else: why_back = f'clear {k + 1}, within 1 s of the deadline'
            if RD.last_leg(row, 'unfilled part') != cur['gross'] or left: found.append(f'clear {k + 1}: rest {RD.last_leg(row, "unfilled part")} returned and {left} left; {cur["gross"]} was carried')
            break
        if at > deadline + 10 ** 9:
            if not past_seen: found.append(f'clear {k + 1}: a late return: {(at - deadline) / 1e9:.1f} s past its deadline and still {row["stage"]}')
            past_seen = True
        a1, a2, removed, sol = RD.check_round(e, pid, sim, [cur], cap, e.pool(pid))
        found += [f'clear {k + 1}: {x}' for x in a1 + a2]
        if sol is None or rid in removed: found.append(f'clear {k + 1}: the second implementation does not fill it'); break
        fl = next(f for f in sol['fills'] if f['id'] == rid)
        if fl['refund'] != left: found.append(f'clear {k + 1}: carried {left}, second implementation {fl["refund"]}')
        cur = {**cur, 'gross': left, 'amount': cur.get('amount', cur['gross'])}
    if in_round and not returned: found.append(f'the rest had not come back after {len(clears)} clears')
    e.settle(hold=False)
    w = e.q(e.x, 'openWork')
    open_after = {'work': w, 'round': e.q(e.x, 'getRound', (Nat, pid)), 'carry': e.q(e.x, 'getCarry', (Nat, rid)) if rid is not None else [],
                  'waiting': e.q(e.x, 'getNextRound', (Nat, pid))['waiting']}
    c2 = e.p.get_cycles_balance(e.x)
    for _ in range(100): e.run(1)
    c3 = e.p.get_cycles_balance(e.x)
    row = e.q(e.x, 'getRow', (Nat, rid))[0] if rid is not None else {'legs': [], 'stage': '?'}
    out = sum(l['amount'] for l in row['legs'] if l['why'] == 'swap output')
    clear_max = max((c['cost'] for c in clears), default=0)
    ok = (not found and out <= res1 and w['pulls'] == 0 and w['legs'] == 0 and not open_after['round'] and not open_after['carry']
          and not open_after['waiting'] and (c0 - c1) < 2 * 10 ** 9 and clear_max < 2 * 10 ** 9 and (c2 - c3) < 10 ** 8 and e.books_ok())
    check(('R4 (b) swap larger than a full-range pool: filled to the band each round, the rest back whole at the first clear after its deadline' if full else
           'R4 (a) swap larger than the pool: filled to the band each round, the rest back whole at its deadline or at a floor miss'), ok,
          f'request {row["stage"]}; returned by {why_back}; {len(clears)} clears over {clears[-1]["at_s"] if clears else 0:.0f} s (deadline {dl} s, rounds {rsec} s); '
          f'fills {[c["left"] for c in clears][:6]}... left after each; findings {found[:6]}; out {out} <= reserve {res1}; open after {open_after}; '
          f'call cost {(c0 - c1) / 1e9:.3f} B cycles; largest clear {clear_max / 1e9:.3f} B; next 100 rounds {(c2 - c3) / 1e9:.4f} B')


def r5(at_commit):
    lp, hon, att, mover = who(60), who(61), who(62), who(63)
    e = Env(2, [lp, hon, att, mover])
    e.instant_lane()
    e.open_pool(lp, 3000, 2 ** 96, -60000, 60000, 100000 * E, 100000 * E); pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    for _ in range(20):
        e.swap(hon, t0, 2000 * E, [pid], t1); e.swap(hon, t1, 2000 * E, [pid], t0)
    before = holdings(e, att)
    cur = e.pool(pid)['tick']; lo = (cur // 60 + 1) * 60 + 60; hi = lo + 60 * 50
    m = e.add(att, pid, lo, hi, 400000 * E, 0); posid = pos_id(m['ok'])
    if not at_commit:
        r = e.swap(att, t1, 3000 * E, [pid], t0, min_out=10 ** 18)          # refused before any payment
        how = r.get('err', stage(r))[:50]
    else:
        q = e.q(e.x, 'quote', (Prin, t1.to_str()), (Nat, 3000 * E), (Vec(Nat), [pid]), (Opt(Nat), []))['ok']['out']
        # the attacker's payment is held; meanwhile a small paid swap in the same direction moves the price a
        # little (not into the range), so at commit the attacker's output is below its minimum: refused
        e.call(GOV, t1, 'setGate', (Text, 'a'), (Bool, False))
        e.call(GOV, t1, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'hold': 'a'}]))
        ma = e.submit(att, e.x, 'swap', (SwapArgs, e.swap_args(att, t1, 3000 * E, [pid], t0, q)))
        e.run(3)
        e.swap(mover, t1, 20 * E, [pid], t0)
        below = e.pool(pid)['tick'] < lo
        e.call(GOV, t1, 'setGate', (Text, 'a'), (Bool, True))
        ra = None
        for _ in range(200):
            e.run(1); ra = e.status(ma)
            if ra: break
        how = stage(ra) if below else 'mover reached the range'
    pos = e.position(posid)
    e.remove(att, posid); e.settle()
    g = gains(before, holdings(e, att))
    fees = (pos['owed0'], pos['owed1'])
    how = re.sub(r'^E_[A-Z0-9_]+: ', '', how)   # refusal texts carry their code from src/Refuse.mo
    ok = all(x <= 0 for x in g) and how.startswith(('refused', 'output below')) and e.books_ok() and all(a for _, a in e.q(e.x, 'audits'))
    check(f'R5 refunded swap gives no fees ({"refused at commit" if at_commit else "refused before payment"})', ok,
          f'swap: {how}; attacker gain token0 {g[0]} token1 {g[1]}; fees owed to the range before withdrawal {fees}')


def r6():
    """A swap in a pool with no liquidity is refused and writes nothing (found by gate 4 run2 proof 2)."""
    lp, tr = who(70), who(71)
    e = Env(2, [lp, tr])
    r = e.open_pool(lp, 3000, 2 ** 96, -600, 600, 100 * E, 100 * E); pid = e.q(e.x, 'listPools')[0]['id']
    e.remove(lp, pos_id(r['ok'])); e.settle()
    t0, t1 = e.ledgers
    h0 = e.state_hash(); p0 = e.pool(pid)['sqrtPriceX96']; b0 = holdings(e, tr)
    outs = []
    for z in (True, False):
        r = e.swap(tr, t0 if z else t1, 10 * E, [pid], t1 if z else t0)
        outs.append(r.get('err', stage(r))[:50])
    e.settle()
    g = gains(b0, holdings(e, tr))
    same = e.state_hash() == h0 and e.pool(pid)['sqrtPriceX96'] == p0
    check('R6 swap with nothing to fill writes nothing', same and all(x <= 0 for x in g) and e.books_ok(),
          f'state and price unchanged={same}; replies {outs}; trader change {g}')


def r7():
    """A payout whose block the ledger stops returning is never sent twice (gate 4 R7)."""
    import blockcheck as BC
    lp, tr = who(72), who(73)
    e = Env(2, [lp, tr])
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 1000 * E, 1000 * E); pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'applyThenReject': None}] * 400))
    r = e.swap(tr, t0, 2 * E, [pid], t1)   # small: a 10-token swap on this pool is a large order (a round)
    legs = [g for g in r['ok']['legs'] if g['why'] == 'swap output']
    if not legs:
        return check('R7 payout never sent twice when blocks are not returned', False, f'no output leg: {r}')
    lid = legs[0]['id']
    memo = b'MX' + bytes([0x4C]) + lid.to_bytes(8, 'big')
    count = lambda: sum(1 for b in BC.parse(e, t1) if b['memo'] == memo)
    e.call(GOV, t1, 'setHideBelow', (Nat, 10 ** 9))
    states = set()
    for _ in range(50):
        e.p.advance_time(30 * 60 * 10 ** 9); e.run(2)
        g = [x for x in e.q(e.x, 'myClaims', (Prin, tr.to_str()))] + e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0]['legs']
        states.add([x for x in g if x['id'] == lid][0]['state'].split(' ')[0])
    during = count()
    unpaid = not any(st.startswith('paid') or st.startswith('claim') for st in states)
    e.call(GOV, t1, 'setHideBelow', (Nat, 0))
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))
    e.settle(120)
    leg = [x for x in e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0]['legs'] if x['id'] == lid][0]
    blocks = [b for b in BC.parse(e, t1) if b['memo'] == memo]
    found, _ = BC.reconcile(e)
    ok = (during == 1 and unpaid and leg['state'].startswith('paid') and len(blocks) == 1
          and leg['state'] == f'paid {blocks[0]["i"]}' and not found and e.books_ok())
    check('R7 payout never sent twice when blocks are not returned', ok,
          f'memo blocks during the window {during}; states seen {sorted(states)}; final {leg["state"]}; blocks {[b["i"] for b in blocks]}; findings {found[:3]}')


def r8():
    """A payout the ledger applies and answers "insufficient funds", then refuses on every repeat, is paid once (gate 4 R8)."""
    import blockcheck as BC
    lp, tr = who(74), who(75)
    e = Env(2, [lp, tr])
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 1000 * E, 1000 * E); pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'applyThenFalseErr': None}] + [{'errGeneric': None}] * 399))
    r = e.swap(tr, t0, 2 * E, [pid], t1)   # small, so it trades at once
    lid = [g for g in r['ok']['legs'] if g['why'] == 'swap output'][0]['id']
    memo = b'MX' + bytes([0x4C]) + lid.to_bytes(8, 'big')
    count = lambda: sum(1 for b in BC.parse(e, t1) if b['memo'] == memo)
    most = 0
    for _ in range(40):
        e.p.advance_time(5 * 60 * 10 ** 9); e.run(2); most = max(most, count())
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))
    e.settle(120)
    most = max(most, count())
    leg = [x for x in e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0]['legs'] if x['id'] == lid][0]
    blocks = [b for b in BC.parse(e, t1) if b['memo'] == memo]
    found, _ = BC.reconcile(e)
    ok = most == 1 and len(blocks) == 1 and leg['state'] == f'paid {blocks[0]["i"]}' and not found and e.books_ok()
    check('R8 payout applied then refused is paid once', ok,
          f'most memo blocks {most}; final {leg["state"]}; blocks {[b["i"] for b in blocks]}; findings {found[:3]}')


def r10():
    """Fees below the ledger fee stay in the position; a collection takes only the tokens above it (gate 4 R10)."""
    import blockcheck as BC
    lp, tr, u, twin = who(78), who(79), who(80), who(81)
    e = Env(2, [lp, tr, u, twin])
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 1000 * E, 1000 * E); pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    pu = pos_id(e.add(u, pid, -887220, 887220, 10 * E, 10 * E)['ok']); pt = pos_id(e.add(twin, pid, -887220, 887220, 10 * E, 10 * E)['ok'])
    notes, ok = [], True
    if e.position(pu)['liquidity'] != e.position(pt)['liquidity']: return check('R10 fees below the ledger fee stay in the position', False, 'twin liquidity differs')
    got = {t0.to_str(): 0, t1.to_str(): 0}
    def collect_u():
        r = e.collect(u, pu); e.settle()
        for g in (r.get('ok') or {}).get('legs', []):
            got[pstr(g['token'])] += g['amount']
        return r
    # 1: both tokens below the fee
    e.swap(tr, t0, E, [pid], t1); e.swap(tr, t1, E, [pid], t0); e.settle()
    h0 = e.state_hash(); v0 = e.position(pu)
    r = e.collect(u, pu)   # compared at once, as the other refusals are, before timers run
    same = lambda x, y: {k: pstr(v) for k, v in x.items()} == {k: pstr(v) for k, v in y.items()}
    if 'err' not in r or e.state_hash() != h0 or not same(e.position(pu), v0): ok = False; notes.append(f'step 1: {str(r)[:120]}, hash same {e.state_hash() == h0}')
    e.settle()
    # 2: token0 above the fee, token1 below: exactly the earned token0 is paid, the earned token1 stays owed
    for _ in range(5): e.swap(tr, t0, E, [pid], t1)
    e.settle()
    v = e.position(pu); E0, E1 = v['earned0'], v['earned1']
    if not (E0 > 10_000 >= E1 > 0): ok = False; notes.append(f'step 2 set-up: earned {E0}, {E1}')
    r = collect_u()
    legs = (r.get('ok') or {}).get('legs', [])
    if len(legs) != 1 or pstr(legs[0]['token']) != t0.to_str() or legs[0]['amount'] != E0: ok = False; notes.append(f'step 2 legs {legs}, earned0 {E0}')
    v = e.position(pu)
    if v['owed1'] != E1 or v['earned1'] != E1 or v['owed0'] != 0: ok = False; notes.append(f'step 2 left {v}, earned1 was {E1}')
    # 3: token1 above the fee too: exactly the earned token1 is paid
    for _ in range(5): e.swap(tr, t1, E, [pid], t0)
    e.settle()
    E1b = e.position(pu)['earned1']
    r = collect_u()
    legs3 = (r.get('ok') or {}).get('legs', [])
    if len(legs3) != 1 or pstr(legs3[0]['token']) != t1.to_str() or legs3[0]['amount'] != E1b: ok = False; notes.append(f'step 3 legs {legs3}, earned1 {E1b}')
    # against a twin position that collects once: never more; less only by the v3 rounding down at each of
    # the twin's fewer updates (one unit per extra update per token)
    rt = e.collect(twin, pt); e.settle()
    tw = {t0.to_str(): 0, t1.to_str(): 0}
    for g in rt['ok']['legs']: tw[pstr(g['token'])] += g['amount']
    for tk in (t0.to_str(), t1.to_str()):
        if not (0 <= tw[tk] - got[tk] <= 2): ok = False; notes.append(f'against the twin {tk[:5]}: {got[tk]} vs {tw[tk]}')
    found, by_memo = BC.reconcile(e)
    for rid in range(1, e.q(e.x, 'rowCount')):
        v = e.q(e.x, 'getRow', (Nat, rid))
        for g in (v[0]['legs'] if v else []):
            if g['why'] == 'fees' and (not g['state'].startswith('paid') or len(by_memo.get((pstr(g['token']), 0x4C, g['id']), [])) != 1):
                ok = False; notes.append(f'fee payout {g["id"]} {g["state"]}')
    ok = ok and not found and e.books_ok()
    check('R10 fees below the ledger fee stay in the position', ok, f'{notes[:4]}; collected {got}; twin {tw}; findings {found[:2]}')


def r9():
    """A pull the ledger applies and answers "insufficient funds", then refuses on every repeat, is credited (gate 4 R9)."""
    import blockcheck as BC
    lp, tr = who(76), who(77)
    e = Env(2, [lp, tr])
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 1000 * E, 1000 * E); pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    b0 = [e.bal(l, tr) for l in e.ledgers]
    e.call(GOV, t0, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'applyThenFalseErr': None}] + [{'errGeneric': None}] * 399))
    r = e.swap(tr, t0, 2 * E, [pid], t1, deadline=86_400)   # small, and a deadline past the 200 minutes of faults
    rid = r['ok']['row'] if 'ok' in r else None
    for _ in range(40):
        e.p.advance_time(5 * 60 * 10 ** 9); e.run(2)
    e.call(GOV, t0, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), []))
    e.settle(120)
    row = e.q(e.x, 'getRow', (Nat, rid))[0] if rid is not None else None
    pulls = e.q(e.x, 'getPulls', (Nat, rid)) if rid is not None else []
    memo_blocks = [b for b in BC.parse(e, t0) if pulls and b['memo'] == b'MX' + bytes([0x50]) + pulls[0]['id'].to_bytes(8, 'big')]
    b1 = [e.bal(l, tr) for l in e.ledgers]
    found, _ = BC.reconcile(e)
    taken = b0[0] - b1[0]; got = b1[1] - b0[1]
    ok = (row is not None and len(memo_blocks) == 1 and pulls[0]['state'].startswith('credited') and row['stage'] == 'done'
          and got > 0 and not found and e.books_ok())
    check('R9 pull applied then refused is credited', ok,
          f'pull {pulls[0]["state"] if pulls else None}; row {row["stage"] if row else r}; pull blocks {len(memo_blocks)}; taken {taken}; got {got}; findings {found[:3]}')


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    for f in (r1, lambda: r2(True), lambda: r2(False), lambda: r3(True), lambda: r3(False), lambda: r4(False), lambda: r4(True), lambda: r5(False), lambda: r5(True), r6, r7, r8, r9, r10):
        try: f()
        except Exception as ex:
            import traceback; traceback.print_exc()
            check(getattr(f, '__name__', 'test'), False, f'exception {type(ex).__name__}: {str(ex)[:300]}')
    n = sum(v['pass'] for v in results.values())
    print(f'RESULT {n} of {len(results)}  ({time.time() - t:.0f}s)')
    json.dump(results, open(os.path.join(run_dir, 'regress.json'), 'w'), indent=1)
