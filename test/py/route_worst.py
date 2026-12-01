"""The route search's worst case (docs/TESTS.md): the instructions of the worst unrouted swap
against the update-message instruction limit.

  python3 test/py/route_worst.py <run_dir> [tickCap ...]

Eight tokens (in, out, six hubs) and a pool at each fee level (500, 3000, 10000) for every pair a candidate route uses
(in-out, in-hub, hub-out, hub-hub): 28 pairs, 84 pools. Each pool holds nested ranges (position k spans -k to +k
spacings), one initialized tick on each side per position, so a hop walks its full tick cap. A swap with no route then plans every candidate (3 direct, 54 through one hub,
810 through two) and each hop stops at the cap. The exchange's entry meter (instructions of the entry message, read
before its first await, the route search included) is read for each tick cap given (default: 200 and 500)."""
import os, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *

LIMIT = 40_000_000_000          # instructions in one update message on the IC
SPACING = {500: 10, 3000: 60, 10000: 200}
E8 = 10 ** 8


def main(run_dir, caps):
    t = time.time()
    lps = [who(960 + i) for i in range(18)]; tr = who(990)   # about 5 pools of 502 positions each: under maxPositionsPerOwner 5,000
    lp = lps[0]
    e = Env(8, lps + [tr])
    T = e.ledgers
    tin, tout, hubs = T[0], T[1], T[2:8]
    e.set_settings(hubs=[h.to_str() for h in hubs], maxPositionsPerOwner=5000)   # the setup's density only; routing does not read it
    if os.environ.get('ROUTE_PLANS'):   # a shortlist size other than the default, for comparison
        e.set_settings(routePlans=int(os.environ['ROUTE_PLANS']))
    pairs = [(tin, tout)] + [(tin, h) for h in hubs] + [(h, tout) for h in hubs] + [(hubs[i], hubs[j]) for i in range(6) for j in range(i + 1, 6)]
    need = max(caps) + 2
    pools = 0
    for a, b in pairs:
        x, y = sorted([a, b], key=lambda c: c.bytes)
        for fee in (500, 3000, 10000):
            sp = SPACING[fee]
            r = e.call(lp, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': x.to_str(), 'tokenB': y.to_str(), 'fee': fee, 'sqrtPriceX96': 2 ** 96}],
                                                            'lower': -sp, 'upper': sp, 'amount0': 10 ** 8, 'amount1': 10 ** 8, 'minLiquidity': 0,
                                                            'deadlineSec': [], 'fromSubaccount': []}))
            assert 'ok' in r, r
            pid = [p['id'] for p in e.q(e.x, 'listPools') if {pstr(p['token0']), pstr(p['token1'])} == {x.to_str(), y.to_str()} and p['fee'] == fee][0]
            for k in range(1, need + 1):   # nested ranges: one initialized tick on each side per position
                r = e.add(lps[pools % len(lps)], pid, -k * sp, k * sp, 10 ** 6, 10 ** 6)
                assert 'ok' in r, (pid, k, r)
            pools += 1
        print(f'  pools {pools} ({time.time() - t:.0f}s)', flush=True)
    e.settle()
    cands = e.q(e.x, 'routeCandidates', (Prin, tin.to_str()), (Prin, tout.to_str()))
    res = {'pools': pools, 'candidates': len(cands), 'limit': LIMIT, 'runs': []}
    for cap in caps:
        e.set_settings(tickCap=cap)
        e.settle()
        try:
            r = e.call(tr, e.x, 'swap', (SwapArgs, e.swap_args(tr, tin, 10 ** 15, [], tout)))
        except Exception as x:   # a message over the limit is rejected and changes nothing: recorded as a trap
            r = {'trap': str(x)[:200]}
        m = e.q(e.x, 'meters')
        e.settle()
        trap = 'trap' in r
        run = {'tickCap': cap, 'reply': str(r)[:160], 'trap (at least the limit)': trap,
               'entry instructions': LIMIT if trap else m['entry'], 'commit instructions': 0 if trap else m['commit']}
        run['entry share of the limit'] = round(run['entry instructions'] / LIMIT, 4)
        res['runs'].append(run)
        print(' ', run, flush=True)
    worst = max(max(x['entry instructions'], x['commit instructions']) for x in res['runs'])
    res['worst instructions'] = worst
    res['worst share of the limit'] = round(worst / LIMIT, 4)
    res['above half the limit'] = worst > LIMIT // 2
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'route_worst.json'), 'w'), indent=1, default=str)
    print(f"RESULT {'ABOVE HALF' if res['above half the limit'] else 'WITHIN HALF'}: worst unrouted swap {worst:,} instructions, "
          f"{100 * worst / LIMIT:.1f}% of {LIMIT:,}; {len(cands)} candidates over {pools} pools")


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    main(run_dir, [int(x) for x in sys.argv[2:]] or [200, 500])
