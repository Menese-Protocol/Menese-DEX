"""Gate 5 (tick cap) and the routing and smallest-position checks, each with a second proof.

  python3 test/py/gate5.py <run_dir>
"""
import os, sys, json, time, itertools
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
from v3pool import PoolSim, extreme
import roundref as RR

E = 10 ** 8
LIMIT = 5 * 10 ** 9  # instructions per message (one eighth of the 40 B limit)
results = {}


def check(name, ok, info):
    results[name] = {'pass': bool(ok), 'info': info}
    print(('PASS ' if ok else 'FAIL ') + name, info, flush=True)


def pack(e, pid, lps, lo_k, hi_k, spacing=10):
    """One narrow range per spacing step from lo_k to hi_k, spread over several owners."""
    n = 0
    for k in range(lo_k, hi_k):
        u = lps[n // 450]
        r = e.add(u, pid, k * spacing, (k + 1) * spacing, E, E)
        assert 'ok' in r and r['ok']['stage'] == 'done', r
        n += 1
    return n


def snapshot(e, pid):
    return PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))


def case_instant():
    lps = [who(300 + i) for i in range(2)]; tr = who(310)
    e = Env(2, lps + [tr])
    t0, t1 = e.ledgers
    e.open_pool(lps[0], 500, 2 ** 96, -887270, 887270, 100 * E, 100 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    n = pack(e, pid, lps, -300, 300)
    e.set_settings(tickCap=50); e.large_orders(9000, 1000)
    sim = snapshot(e, pid)
    amt = 400 * E
    want = sim.swap(True, amt, extreme(True), 50, 500)
    r = e.swap(tr, t0, amt, [pid], t1)
    m = e.q(e.x, 'meters')
    legs = r['ok']['legs'] if 'ok' in r else []
    out = sum(l['amount'] for l in legs if l['why'] == 'swap output')
    back = sum(l['amount'] for l in legs if l['why'] == 'unfilled part')
    p = e.pool(pid)
    p1 = r.get('ok', {}).get('stage') == 'done' and back > 0 and m['entry'] < LIMIT and m['commit'] < LIMIT and e.books_ok()
    p2 = want['capped'] and want['crossed'] == 50 and want['out'] == out and want['inp'] == amt - back and want['sqrtP'] == p['sqrtPriceX96'] and want['L'] == p['liquidity']
    check('gate 5 instant swap stops at the tick cap (50)', p1 and p2,
          f'{n} ranges; request {r.get("ok", {}).get("stage")}; out {out}, returned {back}; instructions entry {m["entry"] / 1e6:.0f} M, commit {m["commit"] / 1e6:.0f} M; '
          f'second proof: out {want["out"]}, used {want["inp"]}, crossed {want["crossed"]}, capped {want["capped"]}, price equal {want["sqrtP"] == p["sqrtPriceX96"]}')


def case_round():
    case_round_carry()


def case_round_carry():
    """Read clear by clear under carry, as R4 is"""
    import rounds as RD
    RD.CARRY = True
    lps = [who(320 + i) for i in range(4)]; tr = who(330)
    e = Env(2, lps + [tr])
    t0, t1 = e.ledgers
    e.open_pool(lps[0], 500, 2 ** 96, -887270, 887270, 100 * E, 100 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    n = pack(e, pid, lps, -700, 700)
    e.set_settings(tickCap=500)
    st = e.q(e.x, 'getSettings'); cap, dl = st['tickCap'], st['defaultDeadlineSec']
    spacing = 10; band_bps = 3 * 500 // 100
    cross_bound = min(cap, -(-band_bps // spacing) + 1)
    amt = 5000 * E
    t_call = e.now()
    r = e.swap(tr, t0, amt, [pid], t1)
    found = []
    inround = 'ok' in r and r['ok']['stage'].startswith('in round')
    if not inround: found.append(f'(a) did not join its round: {str(r)[:160]}')
    rid = r['ok']['row'] if 'ok' in r else None
    deadline = t_call + dl * 10 ** 9
    z = t0.bytes < t1.bytes
    cur = {'id': rid, 'z': z, 'gross': amt, 'floor': 0, 'user': tr}
    clears, band_ends, back, past_seen, max_cross, max_instr = 0, 0, None, False, 0, 0
    for k in range(60 if inround else 0):
        rd = e.q(e.x, 'getRound', (Nat, pid))
        if not rd: found.append(f'clear {k + 1}: no round open while {cur["gross"]} is carried'); break
        due = rd[0]['dueAt']
        sim = PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))
        e.p.set_time(max(e.now(), due + 10 ** 9)); at = e.now()
        for _ in range(60):
            e.run(1)
            nr = e.q(e.x, 'getRound', (Nat, pid))
            if not nr or nr[0]['dueAt'] != due: break
        e.settle(hold=True)
        clears += 1
        m = e.q(e.x, 'meters'); max_instr = max(max_instr, m['clear'])
        if m['clear'] >= LIMIT: found.append(f'(b) clear {k + 1}: {m["clear"]} instructions, limit {LIMIT}')
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        left = RD.carry_left(e, rid)
        if row['stage'] == 'done' or 'the rest returned' in row['result']:
            if at < deadline - 10 ** 9:
                ords = [{x: cur[x] for x in ('id', 'z', 'gross', 'floor', 'amount') if x in cur}]
                sol0, removed0 = RR.clear(sim, ords, cap, prorate=True)
                f0 = next((f for f in sol0['fills'] if f['id'] == rid), None) if sol0 else None
                miss = rid in removed0 or f0 is None or f0['out'] < max(RR.floor_of(ords[0], f0, True), 1)
                if not miss: found.append(f'(c) clear {k + 1}: an early return with no floor miss, {(deadline - at) / 1e9:.1f} s before its deadline')
            elif at > deadline + 10 ** 9 and past_seen:
                found.append(f'(c) clear {k + 1}: a late return; an earlier clear was past the deadline')
            if RD.last_leg(row, 'unfilled part') != cur['gross'] or left:
                found.append(f'(c) clear {k + 1}: rest {RD.last_leg(row, "unfilled part")} returned and {left} left; {cur["gross"]} was carried')
            back = {'clear': k + 1, 's from the deadline': (at - deadline) / 1e9, 'result': row['result'][:120]}
            break
        if at > deadline + 10 ** 9:
            if not past_seen: found.append(f'(c) clear {k + 1}: {(at - deadline) / 1e9:.1f} s past its deadline and still {row["stage"]}')
            past_seen = True
        a1, a2, removed, sol = RD.check_round(e, pid, sim, [cur], cap, e.pool(pid))
        found += [f'(b) clear {k + 1}: {x}' for x in a1 + a2]
        if sol is None or rid in removed: found.append(f'(b) clear {k + 1}: the second implementation does not fill it'); break
        fl = next(f for f in sol['fills'] if f['id'] == rid)
        if fl['refund'] != left: found.append(f'(b) clear {k + 1}: carried {left}, second implementation {fl["refund"]}')
        crossed = sol['leg']['crossed']; max_cross = max(max_cross, crossed)
        if crossed > cross_bound: found.append(f'(b) clear {k + 1}: {crossed} initialized ticks crossed, bound {cross_bound}')
        bi = RR.band_input(sim, z, cur['gross'], cap)
        if sol['x'] == bi and bi < cur['gross']: band_ends += 1
        cur = {**cur, 'gross': left, 'amount': cur.get('amount', cur['gross'])}
    if inround and back is None: found.append(f'(c) the rest had not come back after {clears} clears')
    e.settle(hold=False)
    ow = e.q(e.x, 'openWork')
    if not e.books_ok(): found.append('(d) books differ')
    if not all(a for _, a in e.q(e.x, 'audits')): found.append('(d) an audit is false')
    if ow.get('legs', 0) or ow.get('pulls', 0): found.append(f'(d) open work {ow}')
    if clears < 30: found.append(f'not vacuous: {clears} clears followed, at least 30 required')
    if band_ends < 1: found.append('not vacuous: no clear ended at the band with input left')
    check('gate 5 large order in a packed pool under carry: each round within the band and the cap, the rest back whole at its deadline',
          not found, f'{n} ranges; {clears} clears; most ticks crossed {max_cross} (bound {cross_bound}); {band_ends} clears ended at the band; '
          f'largest clear {max_instr / 1e6:.0f} M instructions; back: {back}; findings {found[:6]}')


def case_routing():
    lp, tr = who(340), who(341)
    e = Env(4, [lp, tr])
    T = e.ledgers
    def openp(a, b, fee, amt_a, amt_b):
        x, y = (a, b) if a.bytes < b.bytes else (b, a)
        ax, ay = (amt_a, amt_b) if a.bytes < b.bytes else (amt_b, amt_a)
        r = e.call(lp, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': x.to_str(), 'tokenB': y.to_str(), 'fee': fee, 'sqrtPriceX96': 2 ** 96}],
                                                        'lower': -887220 if fee == 3000 else -887200, 'upper': 887220 if fee == 3000 else 887200,
                                                        'amount0': ax, 'amount1': ay, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
        assert 'ok' in r, r
    openp(T[0], T[3], 3000, 20 * E, 20 * E)          # thin direct pool
    openp(T[0], T[1], 3000, 5000 * E, 5000 * E)
    openp(T[1], T[3], 3000, 5000 * E, 5000 * E)
    openp(T[0], T[2], 10000, 8000 * E, 8000 * E)
    openp(T[2], T[3], 3000, 3000 * E, 3000 * E)
    openp(T[1], T[2], 500, 9000 * E, 9000 * E)
    e.set_settings(hubs=[T[1].to_str(), T[2].to_str()]); e.large_orders(9000, 1000)
    amt = 30 * E
    best = e.q(e.x, 'bestRoute', (Prin, T[0].to_str()), (Nat, amt), (Prin, T[3].to_str()))
    # second proof: enumerate every path of at most 3 pools through the hubs from the pool list, quote each
    pools = e.q(e.x, 'listPools')
    hubs = [T[1].to_str(), T[2].to_str()]
    def between(a, b): return [p['id'] for p in pools if {p['token0'].to_str(), p['token1'].to_str()} == {a, b}]
    a, b = T[0].to_str(), T[3].to_str()
    paths = [[p] for p in between(a, b)]
    hs = [h for h in hubs if h not in (a, b)]
    paths += [[p1, p2] for h in hs for p1 in between(a, h) for p2 in between(h, b)]
    paths += [[p1, p2, p3] for h1, h2 in itertools.permutations(hs, 2) for p1 in between(a, h1) for p2 in between(h1, h2) for p3 in between(h2, b)]
    quotes = []
    for pth in paths:
        q = e.q(e.x, 'quote', (Prin, a), (Nat, amt), (Vec(Nat), pth), (Opt(Nat), []))
        if 'ok' in q: quotes.append((q['ok']['out'], -len(pth), pth))
    top = max(quotes)
    r = e.call(tr, e.x, 'swap', (SwapArgs, {'tokenIn': a, 'amountIn': amt, 'route': [], 'tokenOut': b, 'minOut': top[0], 'sqrtPriceLimitX96': [],
                                            'deadlineSec': [], 'to': [], 'fromSubaccount': []}))
    out = sum(l['amount'] for l in r.get('ok', {}).get('legs', []) if l['why'] == 'swap output')
    ok = best and list(best[0]['route']) == top[2] and best[0]['out'] == top[0] and out == top[0] and len(paths) == len(e.q(e.x, 'routeCandidates', (Prin, a), (Prin, b)))
    check('routing picks the best path of at most three pools through the hubs', ok,
          f'{len(paths)} paths; exchange chose {list(best[0]["route"]) if best else None} out {best[0]["out"] if best else None}; '
          f'second proof chose {top[2]} out {top[0]}; swap with no route paid {out}')


def case_minimum():
    lp, g = who(350), who(351)
    e = Env(2, [lp, g])
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 1000 * E, 1000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    for l in e.ledgers: e.list_token(l, E // 10)
    h0 = e.state_hash()
    bal = lambda: [e.bal(l, g) for l in e.ledgers]
    b0 = bal()
    r = e.add(g, pid, 600, 660, 1000, 1000)
    e.settle()
    same = e.state_hash() == h0 and bal() == b0
    stage = ('refused: ' + r['err']) if 'err' in r else r.get('ok', {}).get('stage', str(r))
    r2 = e.add(g, pid, 600, 660, E, E)
    e.settle()
    r2s = e.q(e.x, 'getRow', (Nat, r2['ok']['row']))[0]['stage'] if 'ok' in r2 else str(r2)
    ok = stage.startswith('refused') and 'minimum size' in stage and same and r2s == 'done' and e.books_ok()
    check('griefing minimum: a dust position is refused and changes nothing', ok, f'dust: {stage}; state and caller balances unchanged {same}; a position at the minimum: {r2s}')


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    for f in (case_instant, case_round, case_routing, case_minimum):
        try: f()
        except Exception as ex:
            import traceback; traceback.print_exc()
            check(f.__name__, False, f'exception {type(ex).__name__}: {str(ex)[:300]}')
    n = sum(v['pass'] for v in results.values())
    print(f'RESULT {n} of {len(results)}  ({time.time() - t:.0f}s)')
    json.dump(results, open(os.path.join(run_dir, 'gate5.json'), 'w'), indent=1)
