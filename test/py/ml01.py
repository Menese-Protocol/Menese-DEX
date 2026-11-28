"""ML-01, many due rounds at once (docs/TESTS.md, ML-01).

  python3 test/py/ml01.py <run_dir>      the exchange wasm is XC_WASM, as for every harness
1. c: the instructions to clear one full round. It is measured as gate 11 measures it (test/py/load11.py
   `isolated`): one pool, `maxOrdersPerRound` large orders, read from cycles at the calibrated price. The clearing
   meter's peak is reported beside it.
2. P = ceil(44 x 10^9 / c) pools across up to 13 tokens (at most 234 pools). If P > 234, maxOrdersPerRound is set to
   its bound of 1,000 by the DAO path, c is measured again, and P is recomputed. If P still exceeds 234, the result
   is "not reachable within the bounds", reported with c and P, and the test passes.
3. Every pool gets a full round, all opened in one held second, so all are due within the same second.
4. Ticks: one second of time, then one replica round (gate 11's step). The round of each pool is read after every
   tick.
Proof 1: every round is cleared within ceil(2 x P x c / B) + 2 ticks of being due, B = 2 x 10^9 (one canister's
instructions in one replica round); the tick loop runs that bound + 20 ticks. The clearing meter's peak (each clear's
own message) is at most 20 x 10^9, nothing traps and no round is tripped.
Proof 2: the books equal the ledgers. For a seeded sample of 20 rounds, every order's output equals roundref.py's
for its round, on a snapshot of the pool taken before the clear (test/py/rounds.py check_round)."""
import json, math, os, random, sys, time
os.environ.setdefault('GATE6_CARRY', '1')     # the exchange carries the rest of a large order
from xc import *
from load11 import open_pair, calibrate, isolated
from v3pool import PoolSim
import rounds as RD

Q96 = 2 ** 96
LP = who(1701)
TR = [who(1702 + i) for i in range(20)]
FEES = ((3000, 887220), (500, 887270), (10000, 887200))
SIDE = 10 ** 12
ORDER = 3 * 10 ** 10        # 3% of a side: past largeOrderBps, so each order joins its pool's round
BOUND = 20 * 10 ** 9         # the largest clear message
B_ROUND = 2 * 10 ** 9        # one canister's instructions in one replica round
MSG = 44 * 10 ** 9


def fill_round(e, pid, t0, t1, n):
    rows = []
    for k in range(n):
        z = k % 2 == 0
        u = TR[k % len(TR)]
        r = e.swap(u, t0 if z else t1, ORDER, [pid], t1 if z else t0, deadline=3_600)
        if not ('ok' in r and r['ok']['stage'].startswith('in round')): raise AssertionError(f'order {k} on pool {pid}: {str(r)[:200]}')
        rows.append({'id': r['ok']['row'], 'z': (t0.bytes < t1.bytes) == z, 'gross': ORDER, 'floor': 0, 'user': u})
    return rows


def measure(e, pid, t0, t1, n, price):
    fill_round(e, pid, t0, t1, n)
    due = e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt']
    instr, heavy, idle = isolated(e, due, lambda: e.q(e.x, 'getRound', (Nat, pid)) == [], price)
    e.settle()
    return instr, e.q(e.x, 'meters')['lastClear']


def main():
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    e = Env(13, [LP] + TR)
    led = sorted(e.ledgers, key=lambda c: c.bytes)
    pairs = [(a, b) for i, a in enumerate(led) for b in led[i + 1:]]
    slots = [(a, b, fee, w) for fee, w in FEES for a, b in pairs]     # 234
    price, _ = calibrate(e); e.p.set_anonymous_sender()
    per = e.q(e.x, 'getSettings')['maxOrdersPerRound']
    a, b, fee, w = slots[0]
    r = open_pair(e, LP, a, b, fee, -w, w, SIDE, SIDE); assert 'ok' in r, r
    e.settle()
    pools = {}
    pid0 = [p['id'] for p in e.q(e.x, 'listPools')][0]
    pools[pid0] = (a, b)
    c, meter = measure(e, pid0, a, b, per, price)
    info = {'price': price, 'measures': [{'maxOrdersPerRound': per, 'c': c, 'meter_lastClear': meter}]}
    P = math.ceil(MSG / c) if c else None
    if P is None or P > len(slots):
        e.set_settings(maxOrdersPerRound=1000); per = 1000
        c, meter = measure(e, pid0, a, b, per, price)
        info['measures'].append({'maxOrdersPerRound': per, 'c': c, 'meter_lastClear': meter})
        P = math.ceil(MSG / c) if c else None
    info.update({'P': P, 'c': c, 'slots': len(slots)})
    p1, p2 = [], []
    if not c: p1.append(f'c was not measured: {info["measures"]}')
    elif P > len(slots):
        info['result'] = f'not reachable within the bounds: c = {c:.4e} instructions, P = {P} > {len(slots)} pools'
        print('  ' + info['result'], flush=True)
    else:
        for a, b, fee, w in slots[1:P]:
            r = open_pair(e, LP, a, b, fee, -w, w, SIDE, SIDE); assert 'ok' in r, r
        e.settle()
        for p in e.q(e.x, 'listPools'):
            if p['id'] not in pools: pools[p['id']] = tuple(sorted((next(l for l in led if l.to_str() == pstr(p['token0'])), next(l for l in led if l.to_str() == pstr(p['token1']))), key=lambda x: x.bytes))
        print(f'  c {c:.4e}, P {P}: {len(pools)} pools open ({time.time() - t:.0f}s)', flush=True)
        t_open = e.now()
        orders = {}
        for i, (pid, (a, b)) in enumerate(sorted(pools.items())):
            orders[pid] = fill_round(e, pid, a, b, per)
            if i % 20 == 19: print(f'  {i + 1} rounds filled ({time.time() - t:.0f}s)', flush=True)
        due = {pid: e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt'] for pid in pools}
        spread = max(due.values()) - min(due.values())
        info.update({'rounds': len(due), 'orders_per_round': per, 'due_spread_ns': spread, 'fill_time_ns': e.now() - t_open})
        if spread >= 10 ** 9: p1.append(f'the rounds are not due within one second: spread {spread} ns')
        cap = e.q(e.x, 'getSettings')['tickCap']
        sample = random.Random(20261127).sample(sorted(pools), min(20, len(pools)))
        snaps = {pid: PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid))) for pid in sample}
        bound = math.ceil(2 * P * c / B_ROUND) + 2
        e.p.set_time(max(due.values()))
        gone, tick = {}, 0
        while len(gone) < len(pools) and tick < bound + 20:
            e.p.advance_time(10 ** 9); e.run(1); tick += 1
            for pid in pools:
                if pid not in gone and not e.q(e.x, 'getRound', (Nat, pid)): gone[pid] = tick
        m = e.q(e.x, 'meters')
        info.update({'bound_ticks': bound, 'ticks_run': tick, 'cleared': len(gone), 'last_clear_tick': max(gone.values()) if gone else None,
                     'clears_by_tick': {k: sum(1 for v in gone.values() if v == k) for k in sorted(set(gone.values()))},
                     'meters': {k: m[k] for k in m}, 'stopped': e.q(e.x, 'stopped')})
        late = {pid: k for pid, k in gone.items() if k > bound}
        if len(gone) < len(pools): p1.append(f'{len(pools) - len(gone)} of {len(pools)} rounds not cleared after {tick} ticks')
        if late: p1.append(f'{len(late)} rounds cleared after the bound of {bound} ticks: {sorted(late.items())[:5]}')
        if m['clearMax'] > BOUND: p1.append(f'a clear message used {m["clearMax"]} instructions, above 2 x 10^10')
        stp = info['stopped']
        if stp['pools'] or stp['openings']: p1.append(f'a clear trapped or a round was tripped: {stp}')
        # the books are read only with nothing open (docs/TESTS.md): a payout applied whose reply is
        # not yet recorded moves the ledger before the books
        settled = e.settle(600)
        if not settled: p2.append(f'work still open after 600 settle rounds: {e.q(e.x, "openWork")}')
        elif not e.books_ok(): p2.append(f'books differ {e.books_check()}')
        for pid in sample:
            q1, q2, *_ = RD.check_round(e, pid, snaps[pid], orders[pid], cap, e.pool(pid))   # (proof 1, proof 2, removed, solution)
            p2 += [f'pool {pid}: {x}' for x in q1 + q2]
    info['proof1'], info['proof2'] = p1, p2[:50]
    json.dump(info, open(os.path.join(run_dir, 'ml01.json'), 'w'), indent=1, default=str)
    for x in p1: print('FAIL proof 1:', x)
    for x in p2[:20]: print('FAIL proof 2:', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: ML-01, c {c}, P {P}; proof 1 {len(p1)} findings, proof 2 {len(p2)}  ({time.time() - t:.0f}s)')


if __name__ == '__main__':
    main()
