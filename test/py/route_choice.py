"""The route search's choice on ordinary markets (acceptance 3).

  python3 test/py/route_choice.py <run_dir> [swaps=300] [seed=20261126]

Eight tokens, four of them hubs. Pools at random prices on most pairs and fee levels, each with full-range liquidity
and seeded narrow ranges, so larger swaps cross ticks and the spot estimate can misorder routes. For each seeded
swap (random pair, amount 10^6 to 10^12):
- bestRoute gives the route, its output, the shortlist the search planned and whether the search was complete;
- every candidate is quoted exactly (quote, the same planner a swap uses);
- the new choice must be the best exact quote among the shortlist (ties: fewer pools, then the earlier candidate);
- the old search's choice (the best exact quote among all candidates, same ties) is compared: when it is in the
  shortlist the outputs must be identical; otherwise the case is counted with its shortfall in basis points.
Every third swap is then sent unrouted, so the market moves. The plan count is also set through governance: the
bounds 1 and 32 are enforced, and a shortlist never exceeds the setting."""
import os, sys, json, random, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *

SPACING = {500: 10, 3000: 60, 10000: 200}
FULL = {500: 887270, 3000: 887220, 10000: 887200}


def isqrt(n):
    import math
    return math.isqrt(n)


def pick(quotes, routes):
    """the best (route, out) by the search's rule: most output, then fewer pools, then the earlier route"""
    top = None
    for rt in routes:
        o = quotes.get(tuple(rt))
        if o is None: continue
        if top is None or o > top[1] or (o == top[1] and len(rt) < len(top[0])): top = (list(rt), o)
    return top


def main(run_dir, n, seed):
    t = time.time()
    rng = random.Random(seed)
    lp = who(940); users = [who(941 + i) for i in range(6)]
    e = Env(8, [lp] + users)
    T = e.ledgers
    hubs = T[4:8]
    e.set_settings(hubs=[h.to_str() for h in hubs], maxPositionsPerOwner=5000)
    if os.environ.get('ROUTE_PLANS'):   # a shortlist size other than the default, for comparison
        e.set_settings(routePlans=int(os.environ['ROUTE_PLANS']))
    rs = e.q(e.x, 'getRouteSettings')
    res = {'seed': seed, 'swaps': n, 'route settings at install': rs, 'refusals': {}}
    for bad in (0, 33):
        v = e.call(GOV, e.x, 'validate_dao_settings', change_arg({'routePlans': bad}))
        res['refusals'][bad] = str(v)[:120]
    pools = 0
    for i in range(8):
        for j in range(i + 1, 8):
            x, y = sorted([T[i], T[j]], key=lambda c: c.bytes)
            for fee in (500, 3000, 10000):
                if rng.random() < 0.25: continue
                r = rng.uniform(0.5, 2.0)
                sp = isqrt(int(r * 2 ** 64) * 2 ** 128)
                q = e.call(lp, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': x.to_str(), 'tokenB': y.to_str(), 'fee': fee, 'sqrtPriceX96': sp}],
                                                            'lower': -FULL[fee], 'upper': FULL[fee], 'amount0': 10 ** 11, 'amount1': 10 ** 11, 'minLiquidity': 0,
                                                            'deadlineSec': [], 'fromSubaccount': []}))
                assert 'ok' in q, q
                pv = [p for p in e.q(e.x, 'listPools') if {pstr(p['token0']), pstr(p['token1'])} == {x.to_str(), y.to_str()} and p['fee'] == fee][0]
                pid, tick = pv['id'], pv['tick']
                s = SPACING[fee]
                for _ in range(rng.randint(2, 8)):
                    lo = (tick // s - rng.randint(1, 40)) * s; hi = (tick // s + rng.randint(1, 40)) * s
                    e.add(lp, pid, lo, hi, 10 ** rng.randint(9, 12), 10 ** rng.randint(9, 12))
                pools += 1
    e.settle()
    res['pools'] = pools
    print(f'  {pools} pools ({time.time() - t:.0f}s)', flush=True)
    rows, bad, outside, shortfalls, incomplete = [], [], 0, [], 0
    for k in range(n):
        if k == n // 2:   # the setting through governance: 3, then back to the default
            e.set_settings(routePlans=3)
            res['route settings after setting 3'] = e.q(e.x, 'getRouteSettings')
        if k == n // 2 + 30:
            e.set_settings(routePlans=int(os.environ.get('ROUTE_PLANS', '8')))
        a, b = rng.sample(range(8), 2)
        tin, tout = T[a], T[b]
        amt = int(10 ** rng.uniform(6, 12))
        cands = [list(c) for c in e.q(e.x, 'routeCandidates', (Prin, tin.to_str()), (Prin, tout.to_str()))]
        br = e.q(e.x, 'bestRoute', (Prin, tin.to_str()), (Nat, amt), (Prin, tout.to_str()))
        quotes = {}
        for c in cands:
            q = e.q(e.x, 'quote', (Prin, tin.to_str()), (Nat, amt), (Vec(Nat), c), (Opt(Nat), []))
            if 'ok' in q:
                hp = q['ok']['hops']
                if hp and hp[-1]['amountOut'] >= 0: quotes[tuple(c)] = q['ok']['out']
        old = pick(quotes, cands)
        br = br[0] if isinstance(br, list) and br else (br if isinstance(br, dict) else None)
        row = {'k': k, 'in': a, 'out': b, 'amount': amt, 'candidates': len(cands)}
        if br is None:
            row['bestRoute'] = None
            if old is not None and old[1] > 0: bad.append({**row, 'why': 'no route from bestRoute, but a candidate quotes', 'old': old})
        else:
            sl = [list(x) for x in br['shortlist']]
            limit = 3 if n // 2 <= k < n // 2 + 30 else int(os.environ.get('ROUTE_PLANS', '8'))
            new = pick(quotes, sl)
            row.update({'route': list(br['route']), 'outQ': br['out'], 'shortlist': len(sl), 'complete': br['complete']})
            if not br['complete']: incomplete += 1
            if len(sl) > limit: bad.append({**row, 'why': f'shortlist above the setting {limit}'})
            if new is None or new[0] != list(br['route']) or new[1] != br['out']:
                bad.append({**row, 'why': 'not the best exact plan among the shortlist', 'expected': new})
            if old is not None:
                if old[0] in sl:
                    if new is None or new[1] != old[1]: bad.append({**row, 'why': 'old route in the shortlist but outputs differ', 'old': old})
                else:
                    outside += 1
                    sf = (old[1] - (new[1] if new else 0)) * 10_000 / old[1] if old[1] else 0
                    shortfalls.append(round(sf, 3))
                    row.update({'old route': old[0], 'old out': old[1], 'shortfall bps': round(sf, 3)})
        rows.append(row)
        if k % 3 == 0 and br is not None:
            r = e.swap(users[k % len(users)], tin, amt, [], tout)
            row['swap'] = 'ok' if 'ok' in r else str(r)[:120]
            e.settle()
    res.update({'checked': len(rows), 'findings': bad[:50], 'findings count': len(bad), 'incomplete searches': incomplete,
                'old route outside the shortlist': outside, 'largest shortfall (bps)': max(shortfalls) if shortfalls else 0,
                'shortfalls (bps)': sorted(shortfalls, reverse=True)[:30], 'seconds': round(time.time() - t)})
    res['lines'] = {
        'the route is the best exact plan among the shortlist, every swap': not [b for b in bad if 'best exact' in b['why']],
        'old route in the shortlist: identical output': not [b for b in bad if 'outputs differ' in b['why']],
        'shortlist within the setting': not [b for b in bad if 'shortlist above' in b['why']],
        'no ordinary search stopped by the budget': incomplete == 0,
        'routePlans 0 and 33 refused': all('Err' in v or 'err' in v for v in res['refusals'].values()),
        'not vacuous: >= 200 searches with a route': sum(1 for r in rows if r.get('route')) >= 200,
    }
    res['pass'] = all(res['lines'].values()) and not bad
    json.dump(res, open(os.path.join(run_dir, 'route_choice.json'), 'w'), indent=1, default=str)
    json.dump(rows, open(os.path.join(run_dir, 'route_choice-rows.json'), 'w'), default=str)
    print(f"RESULT {'PASS' if res['pass'] else 'FAIL'}: {len(rows)} searches, {len(bad)} findings, old route outside the shortlist "
          f"{outside} (largest shortfall {res['largest shortfall (bps)']} bps), incomplete {incomplete}")


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    main(run_dir, int(sys.argv[2]) if len(sys.argv) > 2 else 300, int(sys.argv[3]) if len(sys.argv) > 3 else 20261126)
