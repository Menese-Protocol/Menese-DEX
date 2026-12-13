"""A new pool of two coins that both have a market price opens at that price, read when it opens, whatever price the
opener names; a pool with a coin that has no market price opens at the opener's price (its first deposit sets it).
Prices come from the exchange rate canister (test/canisters/MockXrc.mo), the dollar coin
($1) and the MENES/ICP pool (test/canisters/MockMenesPool.mo), as in test/py/pool_open_fee.py.
Each line is a case; every case ends with the books equal to the ledgers.
  1  ICP + dollar coin, the opener naming ICP at $1.20 while the feed says $2.00: it opens, at exactly the price the
     exchange computes from the two market prices (Python reference from the same integers), not the opener's;
  2  the same pair at another fee level, the opener naming $5.00: it opens at the market price too;
  3  MENES (priced by the MENES/ICP pool times ICP's rate) + dollar coin, the opener naming MENES at $1.00: it opens at
     MENES's market price;
  4  a coin with no market price: ICP + X and X + Y open at exactly the opener's price;
  5  the feed has failed for longer than priceMaxAgeSec: ICP + dollar coin and MENES + dollar coin are refused at entry
     ("the market price of ICP could not be read", of MEN for MENES), nothing written, no balance moved, no pool; the
     prices are read again 60 s after a reading that missed (not priceMaxAgeSec), so once the feed answers again the
     same opening opens at the market price after that;
  6  a world whose feed never answered: ICP + dollar coin is refused (no fallback to the opener's price), while the
     dollar coin + X (no market price) still opens at the opener's price;
  7  the MENES/ICP pool paused: MENES + dollar coin is refused (MENES has a market price by the settings, none now);
  8  a feed that stays down is not read more often than a healthy one: openings tried every 30 s for 10 minutes read
     it 4 times (at 0, 60, 180 and 420 s: the wait after a miss doubles from 60 s up to priceMaxAgeSec).
  XC_WASM=<module> python3 test/py/pool_open_market.py"""
import math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xc
from xc import *
import pool_open_fee as pof
from pool_open_fee import World, ICP_RATE, POOL_ICP, POOL_MEN, TIER, done

LINES = {}
USD = 10 ** 6


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:900], flush=True)


def market(e, sym, icp_rate=ICP_RATE, pool=(POOL_ICP, POOL_MEN)):
    """a coin's market price as the exchange keeps it: millionths of a dollar per smallest unit = num / den"""
    if sym == 'USD': return (USD, 10 ** e.dec['USD'])
    if sym == 'ICP': return (icp_rate * USD, 10 ** 9 * 10 ** e.dec['ICP'])
    if sym == 'MEN': return (pool[0] * icp_rate * USD, pool[1] * 10 ** 9 * 10 ** e.dec['ICP'])
    raise ValueError(sym)


def market_sqrt(e, a, b):
    """sqrtPriceX96 of token1 per token0 at the market prices: isqrt(m0.num * m1.den * 2^192 / (m0.den * m1.num))"""
    t0, t1 = e.order(a, b)
    (n0, d0), (n1, d1) = market(e, t0), market(e, t1)
    return math.isqrt((n0 * d1 * 2 ** 192) // (d0 * n1))


def own_sqrt(e, a, b, price_b=None):
    """the opener's sqrtPriceX96, as World.open computes it"""
    pa, pb = e.px(a), (price_b if price_b is not None else e.px(b))
    t0, t1 = e.order(a, b)
    p = {a: pa, b: pb}
    ratio = (p[t0] / 10 ** e.dec[t0]) / (p[t1] / 10 ** e.dec[t1])
    return math.isqrt(int(ratio * 2 ** 192)) if ratio < 1e30 else int(math.sqrt(ratio) * 2 ** 96)


def pool_sqrt(e, a, b, tier):
    pid = e.pid(a, b, tier)
    return None if pid is None else e.pool(pid)['sqrtPriceX96']


def opened(e, r):
    row = done(e, r)
    return 'ok' in r and row is not None and row['stage'] in ('done', 'committed'), row


def main():
    A, B = who(11), who(12)
    for n in ('sqrtPriceX96', 'stage', 'result'):
        xc.NAMES[f'_{idl_hash(n)}'] = n
    e = World([A, B])

    # 1
    want = market_sqrt(e, 'ICP', 'USD')
    asked = own_sqrt(e, 'USD', 'ICP', price_b=1.2)
    r = e.open(A, 'USD', 'ICP', 600, price_b=1.2)
    ok, row = opened(e, r)
    got = pool_sqrt(e, 'ICP', 'USD', TIER)
    line(1, ok and got == want and got != asked and e.books_ok(), (r, row and row['result'], got, want, asked))

    # 2
    r = e.open(A, 'USD', 'ICP', 1500, price_b=5.0, tier=10000)
    ok, row = opened(e, r)
    got = pool_sqrt(e, 'ICP', 'USD', 10000)
    line(2, ok and got == want and got != own_sqrt(e, 'USD', 'ICP', price_b=5.0) and e.books_ok(), (r, row and row['result'], got, want))

    # 3
    r = e.open(A, 'USD', 'MEN', 6000, price_b=1.0)
    ok, row = opened(e, r)
    got, want_m = pool_sqrt(e, 'MEN', 'USD', TIER), market_sqrt(e, 'MEN', 'USD')
    line(3, ok and got == want_m and got != own_sqrt(e, 'USD', 'MEN', price_b=1.0) and e.books_ok(), (r, row and row['result'], got, want_m))

    # 4
    for a, b in (('ICP', 'X'), ('X', 'Y')):
        r = e.open(A, a, b, 600)
        ok, row = opened(e, r)
        got = pool_sqrt(e, a, b, TIER)
        line(4, ok and got == own_sqrt(e, a, b) and e.books_ok(), (a, b, r, row and row['result'], got, own_sqrt(e, a, b)))

    # 5
    e.call(GOV, e.xrc, 'setFailing', (Bool, True))
    e.p.advance_time(400 * 10 ** 9); e.run(2)
    for a, b, tier in (('USD', 'ICP', 500), ('USD', 'MEN', 10000)):
        n0, b0 = e.q(e.x, 'rowCount'), e.bals(A)
        r = e.open(A, a, b, 1500, tier=tier)
        sym = 'MEN' if 'MEN' in (a, b) else 'ICP'   # MENES's price is ICP's rate times the MENES/ICP pool: old with it
        line(5, 'err' in r and f'the market price of {sym} could not be read' in r['err'] and e.q(e.x, 'rowCount') == n0 and e.bals(A) == b0
             and e.pid(a, b, tier) is None and e.books_ok(), (a, b, r))
    # the feed answers again: an opening within PRICES_RETRY_SEC (60 s) of the last missed reading still waits; past it, it opens
    e.call(GOV, e.xrc, 'setFailing', (Bool, False))
    k0 = e.xrc_calls()
    r = e.open(A, 'USD', 'ICP', 1500, price_b=1.2, tier=500)
    line(5, 'err' in r and 'could not be read' in r['err'] and e.xrc_calls() == k0, (r, e.xrc_calls() - k0))
    e.p.advance_time(61 * 10 ** 9); e.run(2)
    r = e.open(A, 'USD', 'ICP', 1500, price_b=1.2, tier=500)
    ok, row = opened(e, r)
    got = pool_sqrt(e, 'ICP', 'USD', 500)
    line(5, ok and got == want and e.books_ok(), (r, row and row['result'], got, want))

    # 6
    w = World([A], feed_up=False)
    n0, b0 = w.q(w.x, 'rowCount'), w.bals(A)
    r = w.open(A, 'USD', 'ICP', 600, price_b=1.2)
    line(6, 'err' in r and 'the market price of ICP could not be read' in r['err'] and w.q(w.x, 'rowCount') == n0 and w.bals(A) == b0
         and w.pid('USD', 'ICP') is None, r)
    r = w.open(A, 'USD', 'X', 600)
    ok, row = opened(w, r)
    got = pool_sqrt(w, 'USD', 'X', TIER)
    line(6, ok and got == own_sqrt(w, 'USD', 'X') and w.books_ok(), (r, row and row['result'], got))

    # 7
    v = World([A])
    v.set_pool(POOL_ICP, POOL_MEN, True)
    n0, b0 = v.q(v.x, 'rowCount'), v.bals(A)
    r = v.open(A, 'USD', 'MEN', 6000)
    line(7, 'err' in r and 'the market price of MEN could not be read' in r['err'] and v.q(v.x, 'rowCount') == n0 and v.bals(A) == b0
         and v.pid('USD', 'MEN') is None and v.books_ok(), r)

    # 8
    z = World([A], feed_up=False)
    k0, times = z.xrc_calls(), []
    for i in range(20):
        k = z.xrc_calls()
        r = z.open(A, 'USD', 'ICP', 600)
        if z.xrc_calls() > k: times.append(i * 30)
        z.p.advance_time(30 * 10 ** 9)
    line(8, times == [0, 60, 180, 420] and z.xrc_calls() - k0 == 4 and z.books_ok(), (times, z.xrc_calls() - k0))

    red = [k for k, v_ in sorted(LINES.items()) if not v_]
    print('RESULT', 'PASS' if not red else f'RED lines {red}', flush=True)
    sys.exit(1 if red else 0)


if __name__ == '__main__':
    main()
