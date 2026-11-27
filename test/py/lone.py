"""Round rounding: lone orders in rounds against the instant lane.
Pass lines in docs/TESTS.md ("Round rounding").

  python3 test/py/lone.py <run_dir> [seeds=5] [orders=40] [seed=20261190]
"""
import os, sys, json, random, time
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
from v3pool import PoolSim, extreme
import roundref as RR
from rounds import check_round, legs_of, release

E = 10 ** 8


def lone_orders(seed, n):
    rng = random.Random(seed)
    lp, u = who(700), who(701)
    e = Env(2, [lp, u])
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10000 * E, 10000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    for _ in range(rng.randint(0, 6)):
        c = rng.randint(-30, 30) * 60; w = rng.randint(1, 20) * 60
        e.add(lp, pid, c - w, c + w, rng.randint(100, 3000) * E, rng.randint(100, 3000) * E)
    e.set_settings(largeOrderBps=10)
    cap = e.q(e.x, 'getSettings')['tickCap']
    p1, p2, cuts, over, compared = [], [], [], [], 0
    for i in range(n):
        z = rng.random() < 0.5
        amt = rng.randint(60, 2500) * E
        tin, tout = (t0, t1) if z else (t1, t0)
        view, ticks = e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid))
        qx = e.q(e.x, 'quote', (Prin, tin.to_str()), (Nat, amt), (Vec(Nat), [pid]), (Opt(Nat), []))
        qfull = 'ok' in qx and not qx['ok']['unfilled'] and not any(h['capped'] for h in qx['ok']['hops'])
        sim_q = PoolSim.from_exchange(view, ticks)
        rq = sim_q.swap(z, amt, extreme(z), cap)
        vq = rq['out'] if rq and not rq['capped'] and rq['inp'] == amt else None
        r = e.swap(u, tin, amt, [pid], tout)
        st = r.get('ok', {}).get('stage', str(r))
        if not st.startswith('in round'):
            p1.append(f'order {i} ({amt // E} units) did not go to a round: {st[:80]}'); e.settle(); continue
        o = {'id': r['ok']['row'], 'z': z, 'gross': amt, 'floor': 0}
        sim = PoolSim.from_exchange(view, ticks)
        e.p.advance_time(16 * 10 ** 9); e.run(4)
        after = e.pool(pid)
        e.settle()
        a1, a2, removed, sol = check_round(e, pid, sim, [o], cap, after)
        p1 += [f'order {i}: {x}' for x in a1]; p2 += [f'order {i}: {x}' for x in a2]
        # carry (GATE6_CARRY=1): a rest that carries is taken back before the next order, so each round holds one
        # order, as under A; the rest comes back as an 'unfilled part' leg and that order is not compared to the quote
        if release(e, u, [o['id']]): e.settle()
        row = e.q(e.x, 'getRow', (Nat, o['id']))[0]
        got = legs_of(row, 'swap output'); back = legs_of(row, 'unfilled part')
        if qfull and back == 0:
            compared += 1
            qo = qx['ok']['out']
            if got > qo: over.append((i, amt // E, got - qo)); p1.append(f'order {i} ({amt // E} units): round out {got} > instant quote {qo}')
            if vq is not None and got > vq: p2.append(f'order {i}: round out {got} > v3pool instant {vq}')
            if vq is not None and vq != qo: p2.append(f'order {i}: exchange quote {qo} != v3pool instant {vq}')
            if sol:
                fl = sol['fills'][0]
                even = (fl['used'] * sol['rNum']) // sol['rDen'] if fl['sideA'] else (fl['used'] * sol['rDen']) // sol['rNum']
                if even > got: cuts.append(even - got)
        if not e.books_ok(): p1.append(f'order {i}: books differ')
        w = e.q(e.x, 'openWork')
        if w['pulls'] or w['legs']: p1.append(f'order {i}: open work {w}')
    return {'seed': seed, 'orders': n, 'compared': compared, 'over_quote': over, 'cut_count': len(cuts),
            'cut_max': max(cuts) if cuts else 0, 'proof1': p1, 'proof2': p2}


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    seeds = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 40
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 20261190
    t = time.time(); rep = []
    for k in range(seeds):
        try: r = lone_orders(seed + k, n)
        except Exception as ex:
            import traceback; traceback.print_exc()
            r = {'seed': seed + k, 'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': ['not run']}
        rep.append(r)
        print(('PASS ' if not r['proof1'] and not r['proof2'] else 'FAIL '), {k_: v for k_, v in r.items() if k_ not in ('proof1', 'proof2')}, (r['proof1'] + r['proof2'])[:4], flush=True)
    bad = sum(1 for r in rep if r['proof1'] or r['proof2'])
    over = sum(len(r.get('over_quote', [])) for r in rep)
    print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: {seeds} seeds x {n} lone orders; compared {sum(r.get("compared", 0) for r in rep)}; '
          f'over the instant quote {over}; capped {sum(r.get("cut_count", 0) for r in rep)}; failing {bad}  ({time.time() - t:.0f}s)')
    json.dump({'pass': bad == 0, 'cases': rep}, open(os.path.join(run_dir, 'lone.json'), 'w'), indent=1, default=str)
