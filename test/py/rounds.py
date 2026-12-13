"""Gate 6: batch rounds. Proof 1 from the exchange and the ledgers; proof 2: the second implementation
of the clearing rule (roundref.py) on a snapshot of the pool taken just before the clear.

  python3 test/py/rounds.py <run_dir> [rounds=40] [seed=20261126]
"""
import os, sys, json, random, re, time
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
from v3pool import PoolSim, extreme
import roundref as RR

E = 10 ** 8
Q192 = 1 << 192


def move_bps(a, b):
    """the exchange's price move in basis points between two sqrt prices (price = sqrt^2), integer, floor"""
    pa, pb = a * a, b * b
    return 10_000 if pa == 0 else abs(pb - pa) * 10_000 // pa


def legs_of(row, why): return sum(l['amount'] for l in row['legs'] if l['why'] == why)


# carry: a round's unfilled part waits for the pool's next round instead of coming back
CARRY = os.environ.get('GATE6_CARRY') == '1'


def last_leg(row, why):
    xs = [l['amount'] for l in row['legs'] if l['why'] == why]
    return xs[-1] if xs else 0


def carry_left(e, rid):
    c = e.q(e.x, 'getCarry', (Nat, rid))
    return c[0]['left'] if c else 0


def held_of(e, rid):
    """the output held for a carried order and not paid yet (getCarry's held; 0 on a build without it)"""
    c = e.q(e.x, 'getCarry', (Nat, rid))
    return c[0].get('held', 0) if c else 0


def round_out(row):
    """the output of the round the row was last in, as its result line names it ("round rate a/b, out x")"""
    m = re.search(r'round rate \d+/\d+, out (\d+)', row['result'])
    return int(m.group(1)) if m else None


_CARRY_OUT = {}   # (row id, rounds) -> getCarry's out after that many rounds, read by out_back


def out_back(e, row, rid):
    """this round's output and what came back or waits: under carry, the output the row's result line names for this
    round (carry: a carried order's output is held, with no leg until it ends) and what is left in the book"""
    if not CARRY: return legs_of(row, 'swap output'), legs_of(row, 'unfilled part')
    got = round_out(row)
    if got is None:
        # a row that still carries: its line names its next round, and its output is held, with no leg: this round's output is getCarry's out after this round less its out the round before
        c = e.q(e.x, 'getCarry', (Nat, rid))
        if c:
            c = c[0]; k = c['rounds']
            _CARRY_OUT[(rid, k)] = c['out']
            prev = 0 if k == 1 else _CARRY_OUT.get((rid, k - 1))
            if prev is None: raise RuntimeError(f'row {rid}: read after round {k}, round {k - 1} never read')
            got = c['out'] - prev
        else:
            got = last_leg(row, 'swap output')
    return got, carry_left(e, rid) + legs_of(row, 'unfilled part')


def release(e, user, rids):
    """carry: cancels the given orders where they still wait in a round, so what is left of them comes back to the
    user before a value is read from balances. Returns the rows cancelled."""
    done = []
    if not CARRY: return done
    pairs = [(user, rid) for rid in rids if rid is not None and carry_left(e, rid)]
    if pairs:
        # design P: each takes its round's clear first, and its rest comes back right after
        replies = e.cancel_many_through_clear(pairs)
        done = [rid for rid, r in replies.items() if 'ok' in r]
    if done: e.settle()
    return done


def cancel_round_orders(e, pid, orders, cap):
    """Cancel exits (docs/TESTS.md): cancels the orders of pid's open round (dicts with id, user, z, gross,
    floor[, amount]; they must be every order of that round). Each takes the round's clear and its rest comes back
    right after it. The clear is predicted by the second implementation on a snapshot of the pool taken first; each
    returned rest and the output leg are compared with it exactly. Returns (findings, {row: prediction})."""
    p1, pred = [], {}
    rd = e.q(e.x, 'getRound', (Nat, pid))
    ids = sorted(rd[0]['orders']) if rd else []
    if ids != sorted(o['id'] for o in orders):
        p1.append(f'cancel at the clear: the round holds {ids}, the harness cancels {sorted(o["id"] for o in orders)}')
    held0 = {o['id']: held_of(e, o['id']) for o in orders}
    sim = PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))
    sol, removed = RR.clear(sim, [{k: o[k] for k in ('id', 'z', 'gross', 'floor', 'amount') if k in o} for o in orders], cap, prorate=CARRY)
    replies = e.cancel_many_through_clear([(o['user'], o['id']) for o in orders])
    for o in orders:
        rid = o['id']
        if 'ok' not in replies[rid]: p1.append(f'cancel {rid} refused: {replies[rid]}'); continue
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        outs = [l['amount'] for l in row['legs'] if l['why'] == 'swap output']
        if sol is None or rid in removed:
            pred[rid] = {'removed': True, 'held_before': held0[rid], 'out': 0}
            back = last_leg(row, 'unfilled part') if 'amount' in o else legs_of(row, 'refund')
            if back != o['gross']: p1.append(f'cancel {rid}: removed at its clear, {back} came back, {o["gross"]} was left')
        else:
            fl = next(f for f in sol['fills'] if f['id'] == rid)
            pred[rid] = {'out': fl['out'], 'refund': fl['refund'], 'held_before': held0[rid]}
            if fl['refund'] > 0 and last_leg(row, 'unfilled part') != fl['refund']:
                p1.append(f'cancel {rid}: rest {last_leg(row, "unfilled part")} returned at the clear, the second implementation {fl["refund"]}')
            if len(outs) > 1 or sum(outs) != held0[rid] + fl['out']:
                p1.append(f'cancel {rid}: swap output legs {outs}, held {held0[rid]} + the clear\'s {fl["out"]}')
        if carry_left(e, rid): p1.append(f'cancel {rid}: still carried after its clear')
    return p1, pred


FEE = 3000


class Ways:
    """The second implementation of option B's lane rule (from the design, not the code): an open round's
    net flow per side after the pool fee, and every way it has had since it opened."""
    def __init__(self, open_sqrt):
        self.open = open_sqrt; self.n0 = self.n1 = 0; self.way0 = self.way1 = False

    def add(self, z, gross, sign=1):
        net = gross - min((gross * FEE + 999_999) // 1_000_000, gross)
        if z: self.n0 += sign * net
        else: self.n1 += sign * net
        if self.n0 + self.n1 > 0:
            if self.n0 * self.open * self.open >= self.n1 * Q192: self.way0 = True
            else: self.way1 = True

    def has(self, z): return self.way0 if z else self.way1


def large_rule(e):
    """the running build's large-order rule: ('share', roundEntryBps), an output of at least that share of the first
    pool's reserve of the coin taken out; or, on a build before it, ('move', largeOrderBps), a price move past it"""
    if e.built_with('getRoundSettings'): return ('share', e.q(e.x, 'getRoundSettings')['current']['roundEntryBps'])
    return ('move', e.q(e.x, 'getSettings')['largeOrderBps'])


def predict(e, pid, ways, z, amt, large, cap_bps, cap):
    """the lane the design gives this order now: 'round', 'wait' or 'instant' (and the predicted price)"""
    pv = e.pool(pid)
    cur = PoolSim.from_exchange(pv, e.q(e.x, 'poolTicks', (Nat, pid)))
    q = cur.swap(z, amt, extreme(z), cap)
    if q is None: return None, cur, None
    kind, v = large
    if kind == 'move' and move_bps(cur.sqrtP, q['sqrtP']) > v: return 'round', cur, q
    held = pv['reserve1'] if z else pv['reserve0']
    if kind == 'share' and held > 0 and q['out'] * 10_000 >= held * v: return 'round', cur, q
    if ways is not None:
        if ways.has(z): return 'wait', cur, q
        if move_bps(ways.open, q['sqrtP']) > cap_bps: return 'round', cur, q
    return 'instant', cur, q


def check_round(e, pid, sim, orders, cap, pool_after):
    """both proofs for one cleared round: `sim` is the pool snapshot just before it cleared, `pool_after` the
    exchange's pool just after"""
    p1, p2 = [], []
    rows = {o['id']: e.q(e.x, 'getRow', (Nat, o['id']))[0] for o in orders}
    rates = set()
    for o in orders:
        n_out = sum(1 for l in rows[o['id']]['legs'] if l['why'] == 'swap output')
        if CARRY and n_out > 1: p1.append(f'order {o["id"]}: {n_out} swap output legs; a carried order is paid once')
    for o in orders:
        row = rows[o['id']]
        if row['stage'].startswith('refused'):
            if legs_of(row, 'refund') != o['gross']: p1.append(f'order {o["id"]} refused without its whole input back')
            if 'amount' in o: p1.append(f'order {o["id"]}: refused after earlier fills')
            continue
        if CARRY and 'the rest returned' in row['result'] and not o.get('cancel_at_clear'):
            # an order with earlier fills that left this round: what was left of it came back whole
            if 'amount' not in o: p1.append(f'order {o["id"]}: rest returned on an order with no earlier fill')
            elif last_leg(row, 'unfilled part') != o['gross']: p1.append(f'order {o["id"]}: rest {last_leg(row, "unfilled part")} returned, {o["gross"]} was left')
            continue
        if CARRY and row['stage'].startswith('in round') and carry_left(e, o['id']) > 0:
            # a fill whose rest carries on: its row waits again and its text names the next round, not this round's
            # rate; its output this round is its last output leg, and its rest is what getCarry holds (out_back).
            # Proof 2 below compares both with the second implementation exactly.
            got, back = out_back(e, row, o['id'])
            queued = got == 0 and back == o['gross']            # design P: it waits whole, in its place
            if not queued and got < max(RR.floor_of(o, {'refund': back}, CARRY), 1): p1.append(f'order {o["id"]} filled below its minimum')
            continue
        m = re.search(r'round rate (\d+)/(\d+)', row['result'])
        # design P: an order cancelled at this clear ends with its carry's line, not the round's; its fill and rest are
        # still checked below and against the second implementation
        if not m and not o.get('cancel_at_clear'): p1.append(f'order {o["id"]}: {row["stage"]} {row["result"]}'); continue
        if m: rates.add((int(m.group(1)), int(m.group(2))))
        got, back = out_back(e, row, o['id'])
        fl_own = {'refund': back}
        queued = CARRY and got == 0 and back == o['gross']      # design P: the band went to earlier orders; it waits whole
        if not queued and got < max(RR.floor_of(o, fl_own, CARRY), 1): p1.append(f'order {o["id"]} filled below its minimum')
    if len(rates) > 1: p1.append(f'{len(rates)} different rates in one round')
    before = (sim.r0, sim.r1)
    sol, removed = RR.clear(sim, [{k: o[k] for k in ('id', 'z', 'gross', 'floor', 'amount') if k in o} for o in orders], cap, prorate=CARRY)
    for o in orders:
        row = rows[o['id']]
        if o['id'] in removed:
            left_ok = row['stage'].startswith('refused') or (CARRY and 'amount' in o and 'the rest returned' in row['result'])
            if not left_ok: p2.append(f'order {o["id"]}: second implementation removes it, exchange {row["stage"]}')
            continue
        if sol is None: p2.append('second implementation clears nothing'); break
        fl = next(f for f in sol['fills'] if f['id'] == o['id'])
        got, back = out_back(e, row, o['id'])
        if (got, back) != (fl['out'], fl['refund']): p2.append(f'order {o["id"]}: exchange out {got} back {back}, second implementation out {fl["out"]} back {fl["refund"]}')
    p = pool_after
    if sol is not None:
        if (sol['rNum'], sol['rDen']) not in rates and rates: p2.append(f'rate {rates} vs {sol["rNum"]}/{sol["rDen"]}')
        zin = sol['zeroIn']
        r0, r1 = before
        x, f = sol['x'], sol['f']
        if zin: r0 += x + sol['feeA'] + sol['dustA']; r1 += sol['feeB'] + sol['dustB'] - f
        else: r1 += x + sol['feeA'] + sol['dustA']; r0 += sol['feeB'] + sol['dustB'] - f
        sp_after = sol['leg']['sqrtP'] if sol['leg'] else sim.sqrtP
        if (p['reserve0'], p['reserve1'], p['sqrtPriceX96']) != (r0, r1, sp_after):
            p2.append(f'pool after: exchange {(p["reserve0"], p["reserve1"], p["sqrtPriceX96"])}, second implementation {(r0, r1, sp_after)}')
        # both tokens balance exactly inside the round
        if sum(fl['used'] for fl in sol['fills'] if fl['sideA']) != x + sum(fl['out'] for fl in sol['fills'] if not fl['sideA']) + sol['dustA']:
            p2.append('token A does not balance')
        if f + sum(fl['used'] for fl in sol['fills'] if not fl['sideA']) != sum(fl['out'] for fl in sol['fills'] if fl['sideA']) + sol['dustB']:
            p2.append('token B does not balance')
    return p1, p2, removed, sol


def clear_and_check(e, pid, orders, waiting, cap):
    """clears the open round, checks the next round formed from the waiting orders, clears that, and checks
    both rounds with both proofs"""
    p1, p2 = [], []
    sim = PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))
    e.p.advance_time(16 * 10 ** 9); e.run(4)
    after1 = e.pool(pid)
    rd = e.q(e.x, 'getRound', (Nat, pid))
    removed2, sol2 = set(), None
    if waiting:
        if not rd: p1.append('the waiting orders did not open the next round'); waiting = []
        else:
            r2 = rd[0]
            if r2['orders'] != [o['id'] for o in waiting]: p1.append(f'next round orders {r2["orders"]} != waiting {[o["id"] for o in waiting]}')
            if r2['openSqrt'] != after1['sqrtPriceX96']: p1.append('next round did not open at the cleared price')
        sim2 = PoolSim.from_exchange(after1, e.q(e.x, 'poolTicks', (Nat, pid)))
    elif rd: p1.append(f'a round is open after the clear with nothing waiting: {rd}')
    e.settle()
    a1, a2, removed, sol = check_round(e, pid, sim, orders, cap, after1)
    p1 += a1; p2 += a2
    if waiting:
        b1, b2, removed2, sol2 = check_round(e, pid, sim2, waiting, cap, e.pool(pid))
        p1 += [f'next round: {x}' for x in b1]; p2 += [f'next round: {x}' for x in b2]
    if not e.books_ok(): p1.append('books differ from ledger balances')
    if not all(a for _, a in e.q(e.x, 'audits')): p1.append('pool audit failed')
    w = e.q(e.x, 'openWork')
    if w['pulls'] or w['legs']: p1.append(f'open work {w}')
    if e.q(e.x, 'getRound', (Nat, pid)): p1.append('a round is still open')
    return p1, p2, removed, sol, removed2, sol2


def clear_and_check_carry(e, pid, orders, waiting, cap, rounds_max=3):
    """carry: clears up to rounds_max rounds, checking each with both proofs. The second
    implementation predicts each round's orders: the orders it filled in part carry on with their refund as input
    (their floor prorated to the order's whole input), joined by the waiting orders, in id order, at most
    maxOrdersPerRound; the rest wait. After the last round every order still in the book is cancelled: what is left of
    it comes back whole (an order with earlier fills ends committed with an 'unfilled part' leg, one with none ends
    refused with a 'refund' leg). Same return shape as clear_and_check."""
    p1, p2 = [], []
    m_max = e.q(e.x, 'getSettings')['maxOrdersPerRound']
    cur, queue = list(orders), sorted(waiting, key=lambda o: o['id'])
    removed_all, first_sol = set(), None
    for k in range(rounds_max):
        sim = PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))
        e.p.advance_time(16 * 10 ** 9); e.run(4)
        after = e.pool(pid)
        rd = e.q(e.x, 'getRound', (Nat, pid))
        e.settle()
        a1, a2, removed, sol = check_round(e, pid, sim, cur, cap, after)
        p1 += [f'round {k + 1}: {x}' for x in a1]; p2 += [f'round {k + 1}: {x}' for x in a2]
        removed_all |= set(removed)
        if k == 0: first_sol = sol
        carried = []
        if sol is not None:
            for o in cur:
                if o['id'] in removed: continue
                fl = next(f for f in sol['fills'] if f['id'] == o['id'])
                if fl['refund'] > 0 and not o.get('cancel_at_clear'): carried.append({**o, 'gross': fl['refund'], 'amount': o.get('amount', o['gross'])})
        nxt = sorted(carried + queue, key=lambda o: o['id'])
        cur, queue = nxt[:m_max], nxt[m_max:]
        if not cur:
            if rd: p1.append(f'round {k + 1}: a round is open with nothing carried or waiting: {rd}')
            break
        if not rd: p1.append(f'round {k + 1}: no next round for {len(cur)} orders'); break
        if rd[0]['orders'] != [o['id'] for o in cur]: p1.append(f'round {k + 2} orders {rd[0]["orders"]} != predicted {[o["id"] for o in cur]}')
        if rd[0]['openSqrt'] != after['sqrtPriceX96']: p1.append(f'round {k + 2} did not open at the cleared price')
    # design P: the open round's orders take its clear first (cancel_round_orders, exact against the second
    # implementation); the waiting lane's come back at once, as before
    if cur:
        a1, _ = cancel_round_orders(e, pid, cur, cap)
        p1 += a1
    for o in queue:
        r = e.call(o['user'], e.x, 'cancelOrder', (Nat, o['id']))
        if 'ok' not in r: p1.append(f'cancel {o["id"]} refused: {r}'); continue
        row = e.q(e.x, 'getRow', (Nat, o['id']))[0]
        if 'amount' in o:
            if row['stage'].startswith('refused') or last_leg(row, 'unfilled part') != o['gross']:
                p1.append(f'cancel {o["id"]}: stage {row["stage"]}, rest {last_leg(row, "unfilled part")}, {o["gross"]} was left')
        elif not row['stage'].startswith('refused') or legs_of(row, 'refund') != o['gross']:
            p1.append(f'cancel {o["id"]}: stage {row["stage"]}, refund {legs_of(row, "refund")}, input {o["gross"]}')
        if carry_left(e, o['id']): p1.append(f'cancel {o["id"]}: still carried')
    e.settle(hold=False)    # nothing is left to carry on: an open round with no orders may reach its due time
    if not e.books_ok(): p1.append('books differ from ledger balances')
    if not all(a for _, a in e.q(e.x, 'audits')): p1.append('pool audit failed')
    w = e.q(e.x, 'openWork')
    if w['pulls'] or w['legs']: p1.append(f'open work {w}')
    if e.q(e.x, 'getRound', (Nat, pid)): p1.append('a round is still open')
    if e.q(e.x, 'getNextRound', (Nat, pid))['waiting']: p1.append('orders still waiting')
    return p1, p2, removed_all, first_sol, set(), None


def one_round(seed):
    rng = random.Random(seed)
    lp = who(400)
    traders = [who(410 + i) for i in range(30)]
    e = Env(2, [lp] + traders)
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10000 * E, 10000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    for _ in range(rng.randint(0, 6)):
        c = rng.randint(-30, 30) * 60; w = rng.randint(1, 20) * 60
        e.add(lp, pid, c - w, c + w, rng.randint(100, 3000) * E, rng.randint(100, 3000) * E)
    e.large_orders(10, 10)
    n = rng.randint(2, 30)
    sp0 = e.pool(pid)['sqrtPriceX96']
    orders, waiting = [], []
    instant = 0
    ways = None
    st_ = e.q(e.x, 'getSettings'); large, cap_bps, cap = large_rule(e), st_['instantCapBps'], st_['tickCap']
    for i in range(n):
        u = traders[i]
        z = rng.random() < (0.5 if rng.random() < 0.7 else 0.85)
        amt = rng.randint(20, 3000) * E
        spot = amt * sp0 * sp0 // Q192 if z else amt * Q192 // (sp0 * sp0)
        mo = 0 if rng.random() < 0.5 else spot * rng.randint(90, 101) // 100
        # the second implementation decides the lane first (option B, from the design); the exchange must agree
        want, cur, q = predict(e, pid, ways, z, amt, large, cap_bps, cap)
        if want is None: return {'seed': seed, 'proof1': [f'order {i}: the second implementation cannot quote it'], 'proof2': ['not run']}
        r = e.swap(u, t0 if z else t1, amt, [pid], t1 if z else t0, min_out=mo)
        st = r.get('ok', {}).get('stage', str(r))
        if want in ('round', 'wait') and not st.startswith('in round'):
            return {'seed': seed, 'proof1': [f'order {i} should {"join" if want == "round" else "wait for"} the round but: {st}'], 'proof2': ['not run']}
        if want == 'instant':
            if st != 'done': return {'seed': seed, 'proof1': [f'order {i} is small but did not trade at once: {st}'], 'proof2': ['not run']}
            instant += 1
            continue
        o = {'id': r['ok']['row'], 'z': z, 'gross': amt, 'floor': mo, 'user': u}
        if want == 'wait': waiting.append(o); continue
        if ways is None:
            ways = Ways(cur.sqrtP)
            rd = e.q(e.x, 'getRound', (Nat, pid))
            if not rd or rd[0]['openSqrt'] != cur.sqrtP: return {'seed': seed, 'proof1': [f'round opening price {rd} != pool price {cur.sqrtP}'], 'proof2': ['not run']}
        ways.add(z, amt)
        orders.append(o)
    if not orders: return {'seed': seed, 'orders': n, 'instant': instant, 'proof1': ['no order was large'], 'proof2': ['not run']}
    p1, p2, removed, sol, removed2, sol2 = (clear_and_check_carry if CARRY else clear_and_check)(e, pid, orders, waiting, cap)
    return {'seed': seed, 'orders': n, 'instant': instant, 'waiting': len(waiting), 'removed': len(removed) + len(removed2),
            'scaled': bool(sol and sol['scaled']), 'proof1': p1, 'proof2': p2}


def sandwich(seed):
    """Many small instant swaps push the price ahead of a round, then sell back after it."""
    rng = random.Random(seed)
    lp, att = who(450), who(451)
    victims = [who(460 + i) for i in range(10)]
    e = Env(2, [lp, att] + victims)
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10000 * E, 10000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    b0 = [e.bal(l, att) for l in e.ledgers]
    vol = 0
    for v in victims:                                   # victims buy token1 with token0 in the round
        a = rng.randint(200, 600) * E; vol += a
        e.swap(v, t0, a, [pid], t1)
    sp_open = e.q(e.x, 'getRound', (Nat, pid))[0]['openSqrt']
    joined = instant = 0
    bought = 0
    att_rows = []
    for _ in range(60):                                 # attacker front-runs in small instant swaps, same direction
        r = e.swap(att, t0, 5 * E, [pid], t1)
        st = r.get('ok', {}).get('stage', '')
        if st.startswith('in round'): joined += 1; att_rows.append(r['ok']['row'])
        elif st == 'done': instant += 1
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    got1 = e.bal(t1, att) - b0[1]
    waited = 0
    while got1 <= 0 and waited < 3:                     # an order held for the next round: sell back once it is paid
        e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle(); waited += 1
        got1 = e.bal(t1, att) - b0[1]
    release(e, att, att_rows)                          # under carry: what is left of the attacker's orders comes back first
    got1 = e.bal(t1, att) - b0[1]
    sell = e.swap(att, t1, got1, [pid], t0) if got1 > 0 else {}     # sell back after the round
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    release(e, att, [sell.get('ok', {}).get('row')])
    b1 = [e.bal(l, att) for l in e.ledgers]
    g0, g1 = b1[0] - b0[0], b1[1] - b0[1]
    value = g0 + g1 * Q192 // (sp_open * sp_open)       # in token0 at the round's opening price
    capv = vol * 100 // 10_000
    p1 = []
    if value > capv: p1.append(f'attacker gained {value} > 1% of the round volume {capv}')
    if joined == 0: p1.append('no instant swap was sent to the round by the cap')
    if not e.books_ok(): p1.append('books differ')
    return {'seed': seed, 'case': 'sandwich', 'attacker_value': value, 'cap_1pct_of_volume': capv, 'instant': instant, 'sent_to_round': joined,
            'proof1': p1, 'proof2': []}


def round_of_victims(seed, n_extra_users=0, pool_e=10000, large_bps=None):
    rng = random.Random(seed)
    lp, att = who(450), who(451)
    victims = [who(460 + i) for i in range(10)]
    extra = [who(480 + i) for i in range(n_extra_users)]
    e = Env(2, [lp, att] + victims + extra)
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, pool_e * E, pool_e * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    if large_bps is not None: e.large_orders(large_bps, large_bps)   # supplementary: every victim large
    vol = 0
    vorders = []
    for v in victims:                                   # victims buy token1 with token0 in the round
        a = rng.randint(200, 600) * E; vol += a
        r = e.swap(v, t0, a, [pid], t1)
        vorders.append({'id': r['ok']['row'], 'z': True, 'gross': a, 'floor': 0, 'user': v})
    e.vorders = vorders
    return rng, e, pid, lp, att, extra, vol


def other_way(seed):
    """While a round is open, small swaps against its way trade at once inside the instant cap; the first one
    predicted past the cap joins the open round."""
    rng, e, pid, lp, att, _, vol = round_of_victims(seed)
    t0, t1 = e.ledgers
    st_ = e.q(e.x, 'getSettings'); large, cap_bps, cap = large_rule(e), st_['instantCapBps'], st_['tickCap']
    rd = e.q(e.x, 'getRound', (Nat, pid))[0]
    ways = Ways(rd['openSqrt']); ways.way0 = True      # the victims' side is the round's way
    p1 = []
    lanes = []
    for i in range(60):
        amt = rng.randint(2, 12) * E
        want, cur, q = predict(e, pid, ways, False, amt, large, cap_bps, cap)
        r = e.swap(att, t1, amt, [pid], t0)
        st = r.get('ok', {}).get('stage', str(r))
        lanes.append(want)
        if want == 'instant':
            if st != 'done': p1.append(f'swap {i}: predicted instant, got {st}'); break
            if move_bps(rd['openSqrt'], e.pool(pid)['sqrtPriceX96']) > cap_bps: p1.append(f'swap {i}: price left the instant cap'); break
        else:
            if not st.startswith('in round'): p1.append(f'swap {i}: predicted {want}, got {st}')
            break
    if lanes.count('instant') == 0: p1.append('no swap against the way traded at once')
    if lanes[-1] == 'instant': p1.append('no swap reached the cap')
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    if not e.books_ok(): p1.append('books differ')
    w = e.q(e.x, 'openWork')
    if w['pulls'] or w['legs']: p1.append(f'open work {w}')
    return {'seed': seed, 'case': 'other way', 'instant': lanes.count('instant'), 'last': lanes[-1], 'proof1': p1, 'proof2': []}


def flip(seed):
    """A large order against the round's way flips its net flow and is then cancelled: no small swap trades at
    once while that round is open, in either direction."""
    rng, e, pid, lp, att, extra, vol = round_of_victims(seed, 3)
    t0, t1 = e.ledgers
    p1 = []
    big = (vol + rng.randint(1000, 3000) * E)
    r = e.swap(att, t1, big, [pid], t0)
    if not r.get('ok', {}).get('stage', '').startswith('in round'): return {'seed': seed, 'case': 'flip', 'proof1': [f'the flipping order did not join: {r}'], 'proof2': []}
    flip_row = r['ok']['row']
    nr = e.q(e.x, 'getNextRound', (Nat, pid))
    if not (nr['way0'] and nr['way1']): p1.append(f'after the flip the round has not had both ways: {nr}')
    small = []
    users = {}
    for u, tin, tout in ((extra[0], t0, t1), (extra[1], t1, t0)):
        r = e.swap(u, tin, 3 * E, [pid], tout)
        st = r.get('ok', {}).get('stage', str(r))
        if not st.startswith('in round'): p1.append(f'small swap traded at once after the flip: {st}')
        else: small.append(r['ok']['row']); users[r['ok']['row']] = u
    c = e.call(att, e.x, 'cancelOrder', (Nat, flip_row))
    if 'ok' not in c: p1.append(f'cancel refused: {c}')
    r = e.swap(extra[2], t0, 3 * E, [pid], t1)
    st = r.get('ok', {}).get('stage', str(r))
    if not st.startswith('in round'): p1.append(f'small swap the original way traded at once after the cancel: {st}')
    else: small.append(r['ok']['row']); users[r['ok']['row']] = extra[2]
    waiting = e.q(e.x, 'getNextRound', (Nat, pid))['waiting']
    if waiting != small: p1.append(f'waiting {waiting} != the small swaps in arrival order {small}')
    zs = {small[0]: True, small[1]: False, small[2]: True} if len(small) == 3 else {}
    wait_orders = [{'id': rid, 'z': zs.get(rid, True), 'gross': 3 * E, 'floor': 0, 'user': users.get(rid)} for rid in small]
    cap = e.q(e.x, 'getSettings')['tickCap']
    # design P: the flipping order's cancel takes effect at the clear, so it is one of the round's orders there
    flip_o = [{'id': flip_row, 'z': False, 'gross': big, 'floor': 0, 'user': att, 'cancel_at_clear': True}] if CARRY else []
    a1, a2, removed, sol, removed2, sol2 = (clear_and_check_carry if CARRY else clear_and_check)(e, pid, e.vorders + flip_o, wait_orders, cap)
    p1 += a1
    for rid in small:
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        if CARRY and row['result'].startswith('filled in') and 'the rest returned' in row['result']: continue   # filled in part, then cancelled
        if not re.search(r'round rate (\d+)/(\d+)', row['result']) and not row['stage'].startswith('refused'):
            p1.append(f'small swap {rid}: {row["stage"]} {row["result"]}')
    return {'seed': seed, 'case': 'flip', 'small': len(small), 'proof1': p1, 'proof2': a2}


def dense_round_of_victims(seed):
    """Uneven liquidity in the band (docs/TESTS.md, gate 6, uneven liquidity): a thin full range of 1,000 a side, and a
    dense range [-120, -60] whose far edge is half a tick from the price, so in the victims' direction (token0 in,
    price down) the dense part ends at once and the thin part runs to the band's edge. Ten victims of 15 to 30, each
    large (largeOrderBps 10)."""
    import v3ref
    rng = random.Random(seed)
    lp, att = who(450), who(451)
    victims = [who(460 + i) for i in range(10)]
    e = Env(2, [lp, att] + victims)
    t0, t1 = e.ledgers
    sp = (v3ref.getSqrtRatioAtTick(-120) + v3ref.getSqrtRatioAtTick(-119)) // 2
    e.open_pool(lp, 3000, sp, -887220, 887220, 1000 * E, 1000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.add(lp, pid, -120, -60, 1200 * E, 10 * E)
    e.settle()
    e.large_orders(10, 10)
    vol = 0
    vorders = []
    for v in victims:
        a = rng.randint(15, 30) * E; vol += a
        r = e.swap(v, t0, a, [pid], t1)
        vorders.append({'id': r['ok']['row'], 'z': True, 'gross': a, 'floor': 0, 'user': v})
    e.vorders = vorders
    return rng, e, pid, lp, att, [], vol


def large_sandwich_dense(seed):
    """The large-order case on uneven liquidity (dense_round_of_victims). The same pass line: no gain."""
    r = large_sandwich(seed, setup=dense_round_of_victims, size=(15, 30))
    r['case'] = 'large sandwich, uneven liquidity'
    return r


def limit_partial(seed):
    """A price limit under the band (docs/TESTS.md, 1-7). Ten large victims fill a round past the band, so side A is
    filled in part. Two of them carry a price limit: 'loose' at 2 % below the opening price, which a fill inside the
    band meets; 'tight' at 0.2 % below, which a fill inside the band at fee 0.3 % cannot meet.
    Pass: loose fills, with a 'swap output' leg of at least its used input at the limit price and an 'unfilled part'
    leg; tight leaves the round whole ('minimum not met in the round', its whole input refunded); books equal."""
    import math
    rng = random.Random(seed)
    lp = who(450)
    victims = [who(460 + i) for i in range(10)]
    e = Env(2, [lp] + victims)
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10000 * E, 10000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.large_orders(10, 10)
    sp = e.pool(pid)['sqrtPriceX96']
    lim = {'loose': math.isqrt(sp * sp * 98 // 100), 'tight': math.isqrt(sp * sp * 998 // 1000)}
    rows = {}
    for i, v in enumerate(victims):
        a = rng.randint(200, 600) * E
        kind = 'loose' if i == 3 else 'tight' if i == 6 else None
        r = e.swap(v, t0, a, [pid], t1, limit=lim[kind] if kind else None)
        st = r.get('ok', {}).get('stage', str(r))
        rows[i] = (kind, r.get('ok', {}).get('row'), a, st)
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    p1, p2 = [], []
    rep = {}
    for i, (kind, rid, a, st) in rows.items():
        if not kind: continue
        if not st.startswith('in round'): p1.append(f'{kind}: did not join the round ({st})'); continue
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        out, back, refund = legs_of(row, 'swap output'), legs_of(row, 'unfilled part'), legs_of(row, 'refund')
        # carry (the 1c-7 line): loose's unfilled part is its carried rest, read with getCarry, and its output so far
        # includes what is held for it
        if CARRY: back += carry_left(e, rid); out += held_of(e, rid)
        rep[kind] = {'in': a, 'out': out, 'unfilled': back, 'refund': refund, 'stage': row['stage'], 'result': row['result'][:120]}
        if kind == 'loose':
            used = a - back
            floor = used * lim['loose'] ** 2 // Q192
            if out == 0 or back == 0: p1.append(f'loose: expected a partial fill, got out {out} unfilled {back} ({row["result"][:80]})')
            if out < floor: p2.append(f'loose: out {out} below its used input at the limit price {floor}')
        else:
            if out != 0 or refund != a or 'minimum not met' not in str(row['stage']): p1.append(f'tight: expected to leave whole, got out {out} refund {refund} stage {row["stage"]}')
            if back != 0: p2.append(f'tight: an unfilled-part leg {back} on an order that left')
    if not e.books_ok(): p2.append('books differ')
    return {'seed': seed, 'case': 'limit under the band', 'orders': rep, 'proof1': p1, 'proof2': p2}


def large_sandwich(seed, setup=None, size=(200, 600)):
    """The attacker joins the open round with one large order the same way and sells back after the clear.
    Pass line (ruled 2026-11-26: no gain accepted): the attacker gains nothing."""
    pool_e = int(os.environ.get('LARGE_POOL_E', '10000'))   # gate 6: 10,000 (a supplementary measurement may set more)
    lb = os.environ.get('LARGE_BPS')
    if setup: rng, e, pid, lp, att, _, vol = setup(seed)
    else: rng, e, pid, lp, att, _, vol = round_of_victims(seed, pool_e=pool_e, large_bps=int(lb) if lb else None)
    t0, t1 = e.ledgers
    b0 = [e.bal(l, att) for l in e.ledgers]
    sp_open = e.q(e.x, 'getRound', (Nat, pid))[0]['openSqrt']
    # what the victims' round gives them with no attacker in it: this tree's roundref on the pool as it is now
    cap = e.q(e.x, 'getSettings')['tickCap']
    sol0, _ = RR.clear(PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid))),
                       [{k: o[k] for k in ('id', 'z', 'gross', 'floor')} for o in e.vorders], cap)
    alone = sum(f['out'] for f in sol0['fills']) if sol0 else None
    a = rng.randint(*size) * E
    r = e.swap(att, t0, a, [pid], t1)
    att_row = r.get('ok', {}).get('row')
    joined = r.get('ok', {}).get('stage', '').startswith('in round')
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    got1 = e.bal(t1, att) - b0[1]
    waited = 0
    while got1 <= 0 and not filled(e, att_row) and waited < 3:   # A2: a fill, not a payout                     # an order held for the next round: sell back once it is paid
        e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle(); waited += 1
        got1 = e.bal(t1, att) - b0[1]
    release(e, att, [att_row])                         # under carry: what is left of the attacker's order comes back first
    got1 = e.bal(t1, att) - b0[1]
    sell = e.swap(att, t1, got1, [pid], t0) if got1 > 0 else {}
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    release(e, att, [sell.get('ok', {}).get('row')])
    b1 = [e.bal(l, att) for l in e.ledgers]
    value = (b1[0] - b0[0]) + (b1[1] - b0[1]) * Q192 // (sp_open * sp_open)
    p1 = []
    if not joined: p1.append('the large order did not join the round')
    if not e.books_ok(): p1.append('books differ')
    w = e.q(e.x, 'openWork')
    if w['pulls'] or w['legs']: p1.append(f'open work {w}')
    # pass line (ruled 2026-11-26: no gain accepted): the attacker's value at the opening price is at most 0
    p2 = [] if value <= 0 else [f'attacker gained {value} at the opening price ({value / (vol + a):.4%} of the round volume)']
    # what the victims got, for comparing designs: output, input used, input returned
    vout = vused = vback = 0
    for o in e.vorders:
        row = e.q(e.x, 'getRow', (Nat, o['id']))[0]
        vout += legs_of(row, 'swap output') + (held_of(e, o['id']) if CARRY else 0); vback += legs_of(row, 'unfilled part') + legs_of(row, 'refund') + (carry_left(e, o['id']) if CARRY else 0)
    vused = sum(o['gross'] for o in e.vorders) - vback
    return {'seed': seed, 'case': 'large sandwich', 'attacker_value': value, 'round_volume': vol + a,
            'gain_share_of_volume': round(value / (vol + a), 6), 'rounds_waited': waited, 'victims_in': sum(o['gross'] for o in e.vorders), 'victims_used': vused,
            'victims_out': vout, 'victims_returned': vback, 'victims_out_without_attacker': alone, 'pool_e': pool_e, 'large_bps': lb, 'proof1': p1, 'proof2': p2}


def filled(e, rid):
    """A2: the order has filled (getCarry out > 0) or its row has left its round"""
    if rid is None: return True
    c = e.q(e.x, 'getCarry', (Nat, rid))
    if c and c[0]['out'] > 0: return True
    return not e.q(e.x, 'getRow', (Nat, rid))[0]['stage'].startswith('in round')


def row_stage_of(e, rid):
    r = e.q(e.x, 'getRow', (Nat, rid))
    return r[0]['stage'] if r else ''


def victims_totals(e):
    vout = vback = 0
    for o in e.vorders:
        row = e.q(e.x, 'getRow', (Nat, o['id']))[0]
        vout += legs_of(row, 'swap output') + held_of(e, o['id'])
        c = e.q(e.x, 'getCarry', (Nat, o['id']))
        # a row still in a round with no carry has not been through a clear: its whole input is still in escrow
        unused = (c[0]['left'] if c else (o['gross'] if row['stage'].startswith('in round') else 0))
        vback += legs_of(row, 'unfilled part') + legs_of(row, 'refund') + unused
    return vout, sum(o['gross'] for o in e.vorders) - vback


def ride_once(seed, n, pool_e, attack):
    """the attacker arrives after the victims, rides n clears (its cancel is sent before the n-th and takes effect at
    it), then sells back once; attack False runs the same clears with no attacker order"""
    rng, e, pid, lp, att, _, vol = round_of_victims(seed, pool_e=pool_e)
    t0, t1 = e.ledgers
    b0 = [e.bal(l, att) for l in e.ledgers]
    sp_open = e.q(e.x, 'getRound', (Nat, pid))[0]['openSqrt']
    r0 = (e.pool(pid)['reserve0'], e.pool(pid)['reserve1'])
    a = rng.randint(200, 600) * E
    att_row = None
    if attack:
        r = e.swap(att, t0, a, [pid], t1)
        att_row = r.get('ok', {}).get('row')
        if not r.get('ok', {}).get('stage', '').startswith('in round'): return None, f'the order did not join: {r}'
    for _ in range(n - 1):
        e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    if attack and row_stage_of(e, att_row).startswith('in round'): e.cancel_through_clear(att, att_row)   # still in its round (no carry yet at N = 1)
    else:
        e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    got1 = e.bal(t1, att) - b0[1]
    sell = e.swap(att, t1, got1, [pid], t0) if attack and got1 > 0 else {}
    srow = sell.get('ok', {}).get('row')
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    if srow is not None and row_stage_of(e, srow).startswith('in round'): e.cancel_through_clear(att, srow)
    b1 = [e.bal(l, att) for l in e.ledgers]
    value = (b1[0] - b0[0]) + (b1[1] - b0[1]) * Q192 // (sp_open * sp_open)
    vout, vused = victims_totals(e)
    v_value = vout * Q192 // (sp_open * sp_open) - vused
    return {'value': value, 'victims_value': v_value, 'victims_out': vout, 'victims_used': vused, 'books': e.books_ok(),
            'pool_side': -(value + v_value)}, None


def large_sandwich_ride(seed, n, pool_e=10000):
    """A1 line 1: pass when the attacker's value at the opening price is at most 0; the victims' and the pool side's
    change against the same clears with no attacker is reported"""
    p1 = []
    w, err = ride_once(seed, n, pool_e, True)
    if err: return {'seed': seed, 'case': 'ride', 'n': n, 'pool_e': pool_e, 'proof1': [err], 'proof2': []}
    base, err2 = ride_once(seed, n, pool_e, False)
    if not w['books']: p1.append('books differ')
    p2 = [] if w['value'] <= 0 else [f'attacker gained {w["value"]} at the opening price, riding {n} clears']
    return {'seed': seed, 'case': 'ride', 'n': n, 'pool_e': pool_e, 'attacker_value': w['value'],
            'victims_change': w['victims_value'] - base['victims_value'] if base else None,
            'pool_side_change': w['pool_side'] - base['pool_side'] if base else None,
            'victims_used': w['victims_used'], 'victims_used_without': base and base['victims_used'], 'proof1': p1, 'proof2': p2}


def front(seed, pool_e=10000):
    """A1 line 2: the attacker's large order arrives before the victims (same way) and is cancelled before the first
    clear. Checked: it fills in that round (design P's cancel at the clear). Reported: its value at the opening price."""
    rng = random.Random(seed)
    lp, att = who(450), who(451)
    victims = [who(460 + i) for i in range(10)]
    e = Env(2, [lp, att] + victims)
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, pool_e * E, pool_e * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    b0 = [e.bal(l, att) for l in e.ledgers]
    a = rng.randint(200, 600) * E
    r = e.swap(att, t0, a, [pid], t1)
    p1 = []
    if not r.get('ok', {}).get('stage', '').startswith('in round'):
        return {'seed': seed, 'case': 'front', 'proof1': [f'the early order did not open a round: {r}'], 'proof2': []}
    att_row = r['ok']['row']
    sp_open = e.q(e.x, 'getRound', (Nat, pid))[0]['openSqrt']
    for v in victims:
        e.swap(v, t0, rng.randint(200, 600) * E, [pid], t1)
    e.call(att, e.x, 'cancelOrder', (Nat, att_row))
    e.cancel_through_clear(att, att_row, already=True)
    row = e.q(e.x, 'getRow', (Nat, att_row))[0]
    out_first = legs_of(row, 'swap output')
    if out_first <= 0: p1.append(f'the early order took no fill in its round: {row["stage"]} {row["result"][:100]}')
    got1 = e.bal(t1, att) - b0[1]
    sell = e.swap(att, t1, got1, [pid], t0) if got1 > 0 else {}
    srow = sell.get('ok', {}).get('row')
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
    if srow is not None and row_stage_of(e, srow).startswith('in round'): e.cancel_through_clear(att, srow)
    b1 = [e.bal(l, att) for l in e.ledgers]
    value = (b1[0] - b0[0]) + (b1[1] - b0[1]) * Q192 // (sp_open * sp_open)
    if not e.books_ok(): p1.append('books differ')
    return {'seed': seed, 'case': 'front', 'early_order_out': out_first, 'attacker_value (information)': value, 'proof1': p1, 'proof2': []}


def limit_turns(seed):
    """1c-7 under design P: ten large victims, 'loose' (limit 2 % under the opening price) and 'tight'
    (0.2 % under) among them. Clears are stepped until both have ended, at most 60. At each clear, each one's fill
    (getCarry out and left, before and after) must meet its limit price on the input it used. An order whose turn
    comes past its limit comes back whole ("minimum not met"), and tight never fills below its limit. Books equal."""
    import math
    rng = random.Random(seed)
    lp = who(450)
    victims = [who(460 + i) for i in range(10)]
    e = Env(2, [lp] + victims)
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10000 * E, 10000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.large_orders(10, 10)
    sp = e.pool(pid)['sqrtPriceX96']
    lim = {'loose': math.isqrt(sp * sp * 98 // 100), 'tight': math.isqrt(sp * sp * 998 // 1000)}
    rows = {}
    for i, v in enumerate(victims):
        a = rng.randint(200, 600) * E
        kind = 'loose' if i == 3 else 'tight' if i == 6 else None
        r = e.swap(v, t0, a, [pid], t1, limit=lim[kind] if kind else None)
        if kind: rows[kind] = (r.get('ok', {}).get('row'), a, r.get('ok', {}).get('stage', str(r)))
    p1, p2, fills = [], [], {'loose': [], 'tight': []}
    prev = {k: (0, rows[k][1]) for k in rows}          # (out so far, input left) before each clear
    for _ in range(60):
        e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()
        for k, (rid, a, st) in rows.items():
            c = e.q(e.x, 'getCarry', (Nat, rid))
            row = e.q(e.x, 'getRow', (Nat, rid))[0]
            if c: now_ = (c[0]['out'], c[0]['left'])
            else:   # ended: its output and what came back are on its legs
                now_ = (legs_of(row, 'swap output'), legs_of(row, 'unfilled part') + legs_of(row, 'refund'))
            dout, dused = now_[0] - prev[k][0], prev[k][1] - now_[1]
            if dused > 0:
                fills[k].append((dout, dused))
                # the fill's input includes its share of the pool fee; the limit is checked on what the order paid in
                if dout < dused * lim[k] ** 2 // Q192: p1.append(f'{k}: a fill of {dout} for {dused} is under its limit')
            prev[k] = now_
        if all(not e.q(e.x, 'getRow', (Nat, rows[k][0]))[0]['stage'].startswith('in round') for k in rows): break
    rep = {}
    for k, (rid, a, st) in rows.items():
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        rep[k] = {'in': a, 'fills': fills[k], 'stage': row['stage'], 'result': row['result'][:120],
                  'out': legs_of(row, 'swap output'), 'back': legs_of(row, 'unfilled part') + legs_of(row, 'refund')}
        if row['stage'].startswith('in round'): p1.append(f'{k}: still in a round after 60 clears')
        elif not fills[k] and rep[k]['back'] != a: p1.append(f'{k}: ended with no fill and {rep[k]["back"]} back of {a}')
    if not e.books_ok(): p2.append('books differ')
    return {'seed': seed, 'case': 'limit, design P', 'orders': rep, 'proof1': p1, 'proof2': p2}

if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 20261126
    t = time.time(); rep = []
    plan = [one_round] * n + [sandwich] * 5 + ([other_way] * 5 + [flip] * 5 + [large_sandwich] * 5 if os.environ.get('GATE6_B', '1') == '1' else [])
    if os.environ.get('GATE6_ONLY') == 'large': plan = [large_sandwich] * 5     # supplementary: the large-order case alone
    if os.environ.get('GATE6_ONLY') == 'dense': plan = [large_sandwich_dense] * 5   # supplementary: uneven liquidity
    if os.environ.get('GATE6_ONLY') == 'limit': plan = [limit_turns] * 5   # 1c-7 under cancel exits
    if os.environ.get('GATE6_ONLY') == 'ride':     # A1 line 1: N = 1 to 6, pools 10,000 and 100,000
        plan = [(lambda s, n=n, pe=pe: large_sandwich_ride(s, n, pe)) for pe in (10000, 100000) for n in range(1, 7) for _ in range(5)]
    if os.environ.get('GATE6_ONLY') == 'front': plan = [front] * 5   # A1 line 2
    for i, f in enumerate(plan):
        try: r = f(seed + (i % 5 if os.environ.get('GATE6_ONLY') == 'ride' else i))
        except Exception as ex:
            import traceback; traceback.print_exc()
            r = {'seed': seed + i, 'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': ['not run']}
        rep.append(r)
        print(('PASS ' if not r['proof1'] and not r['proof2'] else 'FAIL '), {k: v for k, v in r.items() if k not in ('proof1', 'proof2')}, (r['proof1'] + r['proof2'])[:4], flush=True)
    bad = sum(1 for r in rep if r['proof1'] or r['proof2'])
    if os.environ.get('GATE6_ONLY') == 'large': print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: the large-order case alone, 5 seeds; failing {bad}  ({time.time() - t:.0f}s)')
    elif os.environ.get('GATE6_ONLY') == 'ride': print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: ride, 5 seeds x N 1-6 x pools 10,000 and 100,000; failing {bad}  ({time.time() - t:.0f}s)')
    elif os.environ.get('GATE6_ONLY') == 'front': print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: front, 5 seeds (the early order fills in its round; value information); failing {bad}  ({time.time() - t:.0f}s)')
    elif os.environ.get('GATE6_ONLY') == 'limit': print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: a price limit under the band, 5 seeds; failing {bad}  ({time.time() - t:.0f}s)')
    elif os.environ.get('GATE6_ONLY') == 'dense': print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: the large-order case on uneven liquidity, 5 seeds; failing {bad}  ({time.time() - t:.0f}s)')
    else: print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: {n} rounds, 5 sandwiches, {len(plan) - n - 5} option B cases; failing {bad}  ({time.time() - t:.0f}s)')
    json.dump({'pass': bad == 0, 'cases': rep}, open(os.path.join(run_dir, 'rounds.json'), 'w'), indent=1, default=str)
