"""Opening a pool: the pool fee ($20 in MENES) and the least value of a new pool ($1,000 when a coin of it has a price),
on the prices of the exchange rate canister (test/canisters/MockXrc.mo) and the MENES/ICP pool
(test/canisters/MockMenesPool.mo).
Each line is a case; every case ends with the books equal to the ledgers.
  1  the quote before any price is read: the fallback amount; the dollar coin priced, an unknown coin not;
  2  an opening worth $1,200 opens and pays exactly the quoted fee to the DAO book (Python reference: ceil of $20 at
     ICP's feed rate times the MENES/ICP pool's ICP per MENES); the opener's MENES falls by the fee and one ledger
     fee; one feed call, carrying at least 1,000,000,000 cycles;
  3  an opening worth $600 is refused E_POOL_TOO_SMALL before anything is written (rowCount and every balance unchanged);
  4  an opening price the opener sets cannot count the unknown side above the priced side again: $150 of the dollar
     coin with an unknown coin "worth" $1,000 a coin is refused;
  5  two unknown coins open without the least value and pay the fee; no second feed call inside priceMaxAgeSec;
  6  a fee above maxPoolFee is refused before anything is written;
  7  MENES on one side of the pool: the entry checks the deposit and the fee together (a balance short by 1 is refused
     at entry, before any pull); a full balance opens, and MENES falls by the used deposit, the fee and two ledger fees;
  8  two openings of one pair at once: one pays, the other joins and gets the fee back; the DAO book grows by one fee;
  9  an opening refused at its commit (a breaker comes on while its deposit is still arriving) returns the fee;
  10 adding to a pool and increaseLiquidity pay no fee;
  11 a failed feed read keeps the last rate for the fee (ICP + an unknown coin, which opens at the opener's price; a
     pair of two market-priced coins is refused on an old price, test/py/pool_open_market.py line 5); a world whose
     feed never answers charges the fallback, and the dollar coin's least value still holds;
  12 the bounds: MENES pumped 10x on the MENES/ICP pool charges the floor, dumped 10x the ceiling; a paused or thin
     (ICP side under $5,000) MENES/ICP pool charges the fallback;
  13 a fee of $0 charges nothing and the quote has no fee;
  14 routes: a priced pool under routeMinUsd is no hop of a route through another pool, and still a direct candidate;
  15 an upgrade from the live build (XC_FROM): a pool opened before it pays nothing more; the install argument's
     poolOpen is in force after it; an opening after it pays the fee.
  XC_WASM=<module> XC_UPGRADE_WASM=<its steady twin> XC_FROM=<live steady module> python3 test/py/pool_open_fee.py"""
import math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xc
from xc import *

for n in ('exists', 'feeError', 'minUsd', 'priced0', 'priced1', 'pricesAt', 'amount', 'usd', 'source', 'price', 'fallback', 'token',
          'calls', 'lastCycles', 'current', 'pending', 'result', 'stage', 'position', 'liquidity', 'used0', 'used1', 'added', 'outcome',
          'poolOpenFeeUsd', 'poolFeeToken', 'poolOpenMinUsd', 'routeMinUsd'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

LINES = {}
E8, E6, USD = 10 ** 8, 10 ** 6, 10 ** 6
LFEE = 10_000
XRC_WASM = os.path.join(ROOT, '.build/mock_xrc.wasm')
POOL_WASM = os.path.join(ROOT, '.build/mock_menes_pool.wasm')
FULL_LO, FULL_HI = -887220, 887220
TIER = 3000
ICP_RATE = 2_000_000_000          # $2.00, 9 decimals
POOL_ICP, POOL_MEN = 8_000 * E8, 100_000 * E8   # ICP per MENES 0.08: MENES $0.16
FALLBACK, FLOOR, CEIL = 160 * E8, 80 * E8, 640 * E8
AddT = Rec({'pool': Opt(Nat), 'open': Opt(OpenT), 'lower': Int, 'upper': Int, 'amount0': Nat, 'amount1': Nat, 'minLiquidity': Nat,
            'deadlineSec': Opt(Nat), 'fromSubaccount': Opt(Blob), 'maxPoolFee': Opt(Nat)})
IncT = Rec({'position': Nat, 'amount0': Nat, 'amount1': Nat, 'minLiquidity': Nat, 'deadlineSec': Opt(Nat), 'fromSubaccount': Opt(Blob), 'opId': Opt(Blob)})
BreakerArg = Rec({'ledger': Prin, 'on': Bool, 'reason': Text, 'pool': Opt(Nat), 'launch': Opt(Nat)})
xc.MONEY_SETTINGS |= {'poolOpenFeeUsd', 'routeMinUsd', 'poolOpenMinUsd'}


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:900], flush=True)


def fee_ref(icp_rate, pool_icp, pool_men, icp_dec=8):
    """the exchange's fee, in MENES base units, by its formula, from first principles"""
    num = pool_icp * icp_rate * USD          # millionths of a dollar per MENES unit = num / den
    den = pool_men * 10 ** 9 * 10 ** icp_dec
    raw = -(-(20 * USD) * den // num)
    return min(CEIL, max(FLOOR, raw))


class World(Env):
    """five coins: USD (a dollar coin, 6 decimals), ICP (a feed asset), MEN (the fee token), X and Y (unknown)"""
    FEED_UP = True

    def __init__(self, users, exchange_wasm=None, feed_up=True):
        self.feed_up = feed_up
        super().__init__(ntokens=0, users=users, exchange_wasm=exchange_wasm)
        self.ledgers += [self.c[k] for k in ('USD', 'ICP', 'MEN', 'X', 'Y')]
        for u in self.users:
            for l in self.ledgers:
                self.call(u, l, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(self.x), 'amount': BIG, 'expected_allowance': [],
                                                                  'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
            pass
        for l in self.ledgers:
            self.list_token(l, 0)

    def pool_open(self):
        if not hasattr(self, 'c'):
            self.c, self.dec = {}, {}
            for sym, d in (('USD', 6), ('ICP', 8), ('MEN', 8), ('X', 8), ('Y', 8)):
                arg = enc((LedgerInit, {'symbol': sym, 'decimals': d, 'fee': LFEE, 'minter': MINTER.to_str(),
                                        'initial': [(u.to_str(), BIG) for u in self.users]}))
                self.c[sym] = self.pic.install(os.environ.get('XC_LEDGER') or os.path.join(ROOT, '.build/fault_ledger.wasm'), arg)
                self.dec[sym] = d
            self.xrc = self.pic.install(XRC_WASM, b'DIDL\x00\x00')
            self.mp = self.pic.install(POOL_WASM, b'DIDL\x00\x00')
            self.call(GOV, self.xrc, 'setRate', (Text, 'ICP'), (Nat64, ICP_RATE))
            self.call(GOV, self.xrc, 'setFailing', (Bool, not self.feed_up))
            self.set_pool(POOL_ICP, POOL_MEN, False)
            self.p.set_anonymous_sender()   # the exchange is created next, by the anonymous controller (pic.install)
        return {'poolFeeToken': [self.c['MEN'].to_str()], 'poolOpenFeeUsd': 20 * USD, 'poolFeeWindowSec': 1800, 'poolFeeMinDepthUsd': 5_000 * USD,
                'poolFeeMenesFallback': FALLBACK, 'poolFeeMenesMin': FLOOR, 'poolFeeMenesMax': CEIL, 'dollarCoins': [self.c['USD'].to_str()],
                'feedAssets': [{'token': self.c['ICP'].to_str(), 'symbol': 'ICP'}], 'xrc': [self.xrc.to_str()], 'menesIcpPool': [self.mp.to_str()],
                'priceMaxAgeSec': 300, 'poolOpenMinUsd': 1_000 * USD, 'routeMinUsd': 500 * USD}

    def set_pool(self, icp, men, paused):
        self.call(GOV, self.mp, 'set', (Nat, icp), (Nat, men), (Bool, paused))

    def px(self, sym):
        """the test's dollar price of a whole coin"""
        return {'USD': 1.0, 'ICP': ICP_RATE / 1e9, 'MEN': (POOL_ICP / POOL_MEN) * ICP_RATE / 1e9, 'X': 0.5, 'Y': 0.5}[sym]

    def order(self, a, b):
        return (a, b) if self.c[a].bytes < self.c[b].bytes else (b, a)

    def open(self, u, a, b, usd_each, price_b=None, max_fee=None, deadline=None, call=True, usd_a=None, tier=TIER, only=None):
        """open pool a/b on a full range with about usd_each dollars of each side (usd_a for a's side), at the coins'
        test prices (price_b: b's price for the opening, the opener's own); only=b: a range on one side of the opening
        price that holds only b (the first position puts in none of a); returns the reply (or the ingress message)"""
        pa, pb = self.px(a), (price_b if price_b is not None else self.px(b))
        amt = {a: int((usd_a if usd_a is not None else usd_each) / pa * 10 ** self.dec[a]), b: int(usd_each / pb * 10 ** self.dec[b])}
        t0, t1 = self.order(a, b)
        p = {a: pa, b: pb}
        ratio = (p[t0] / 10 ** self.dec[t0]) / (p[t1] / 10 ** self.dec[t1])   # token1 units per token0 unit
        sqrtp = math.isqrt(int(ratio * 2 ** 192)) if ratio < 1e30 else int(math.sqrt(ratio) * 2 ** 96)
        lo, hi = {500: (-887270, 887270), 3000: (FULL_LO, FULL_HI), 10000: (-887200, 887200)}[tier]
        if only is not None:
            # a range wholly above the price holds only token0, wholly below it only token1 (Uniswap v3 §6.2.3)
            tick = math.floor(math.log(ratio) / math.log(1.0001))
            sp = {500: 10, 3000: 60, 10000: 200}[tier]
            if only == t0: lo = (tick // sp + 2) * sp
            else: hi = (tick // sp - 1) * sp
        args = {'pool': [], 'open': [{'tokenA': self.c[a].to_str(), 'tokenB': self.c[b].to_str(), 'fee': tier, 'sqrtPriceX96': sqrtp}],
                'lower': lo, 'upper': hi, 'amount0': amt[t0], 'amount1': amt[t1], 'minLiquidity': 0,
                'deadlineSec': [] if deadline is None else [deadline], 'fromSubaccount': [], 'maxPoolFee': [] if max_fee is None else [max_fee]}
        if not call: return self.submit(u, self.x, 'addLiquidity', (AddT, args))
        return self.call(u, self.x, 'addLiquidity', (AddT, args))

    def terms(self, a, b):
        return self.q(self.x, 'poolOpenTerms', (Prin, self.c[a].to_str()), (Prin, self.c[b].to_str()), (Nat, TIER))

    def dao(self, sym):
        return dict((pstr(k), v) for k, v in self.q(self.x, 'daoBookView')).get(self.c[sym].to_str(), 0)

    def bals(self, u):
        return {s: self.bal(self.c[s], u) for s in ('USD', 'ICP', 'MEN', 'X', 'Y')}

    def row(self, rid):
        return self.q(self.x, 'getRow', (Nat, rid))[0]

    def xrc_calls(self):
        return self.q(self.xrc, 'stats')['calls']

    def pid(self, a, b, tier=TIER):
        r = self.q(self.x, 'poolFor', (Prin, self.c[a].to_str()), (Prin, self.c[b].to_str()), (Nat, tier))
        return r[0] if isinstance(r, list) and r else (r if isinstance(r, int) else None)


def rid_of(r):
    return r['ok']['row'] if 'ok' in r else None


def done(e, r, settle=True):
    if settle: e.settle()
    rid = rid_of(r)
    return e.row(rid) if rid is not None else None


def main():
    A, B, C2 = who(11), who(12), who(13)
    e = World([A, B])
    want = fee_ref(ICP_RATE, POOL_ICP, POOL_MEN)
    print(f'reference fee {want / E8} MEN', flush=True)

    # 1
    t = e.terms('USD', 'X')
    f = t['fee'][0] if t['fee'] else None
    us, xs = e.order('USD', 'X')
    line(1, f and f['amount'] == FALLBACK and 'fallback' in f['source'] and t['minUsd'] == 1_000 * USD and not t['exists'] and t['pricesAt'] == 0
         and (t['priced0'], t['priced1']) == ((True, False) if us == 'USD' else (False, True)), t)

    # 2
    b0, d0 = e.bals(A), e.dao('MEN')
    r = e.open(A, 'USD', 'X', 600)
    row = done(e, r)
    xu_positions = [row['outcome'][0]['added']['position']] if row and row['outcome'] else []
    b1 = e.bals(A)
    st = e.q(e.xrc, 'stats')
    line(2, 'ok' in r and row and 'pool fee' in row['result'] and e.dao('MEN') - d0 == want and b0['MEN'] - b1['MEN'] == want + LFEE
         and st['calls'] == 1 and st['lastCycles'] >= 10 ** 9 and e.books_ok(), (r, row and row['result'], e.dao('MEN') - d0, b0['MEN'] - b1['MEN'], st))
    t = e.terms('USD', 'X')
    line(2, t['exists'] and not t['fee'], t)

    # 3
    n0, b0 = e.q(e.x, 'rowCount'), e.bals(A)
    r = e.open(A, 'USD', 'Y', 300)
    line(3, 'err' in r and r['err'].startswith('E_POOL_TOO_SMALL') and e.q(e.x, 'rowCount') == n0 and e.bals(A) == b0 and e.books_ok(), r)

    # 4
    n0, b0 = e.q(e.x, 'rowCount'), e.bals(A)
    r = e.open(A, 'USD', 'Y', 150, price_b=1000.0)
    # and the cap itself: a first position holding only the unknown coin, $5,000 of it at the opener's own price,
    # beside $300 of the dollar coin, counts at most $600 (twice the priced side), so it is refused before anything moves
    r2 = e.open(A, 'USD', 'Y', 5000, usd_a=300, price_b=1000.0, only='Y')
    line(4, 'err' in r and r['err'].startswith('E_POOL_TOO_SMALL') and 'err' in r2 and r2['err'].startswith('E_POOL_TOO_SMALL')
         and e.q(e.x, 'rowCount') == n0 and e.bals(A) == b0, (r, r2))

    # 5
    b0, d0, k0 = e.bals(A), e.dao('MEN'), e.xrc_calls()
    r = e.open(A, 'X', 'Y', 10)
    row = done(e, r)
    line(5, 'ok' in r and row and e.dao('MEN') - d0 == want and b0['MEN'] - e.bals(A)['MEN'] == want + LFEE and e.xrc_calls() == k0 and e.books_ok(),
         (r, row and row['result'], e.xrc_calls(), k0))

    # 6
    n0, b0 = e.q(e.x, 'rowCount'), e.bals(A)
    r = e.open(A, 'ICP', 'Y', 600, max_fee=want - 1)
    line(6, 'err' in r and 'maxPoolFee' in r['err'] and e.q(e.x, 'rowCount') == n0 and e.bals(A) == b0, r)
    r = e.open(A, 'ICP', 'Y', 600, max_fee=want)
    row = done(e, r)
    line(6, 'ok' in r and row and 'pool fee' in row['result'], (r, row and row['result']))

    # 7: C2 holds exactly what the MENES side needs, less 1
    men_amt = int(600 / e.px('MEN') * E8)
    usd_amt = int(600 / e.px('USD') * E6)
    e.call(MINTER, e.c['USD'], 'mint', (Account, acct(C2)), (Nat, usd_amt + 10 * LFEE))
    e.call(MINTER, e.c['MEN'], 'mint', (Account, acct(C2)), (Nat, men_amt + want + 2 * LFEE - 1 + LFEE))   # + its own approve fee
    for s in ('USD', 'MEN'):
        e.call(C2, e.c[s], 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(e.x), 'amount': BIG, 'expected_allowance': [],
                                                           'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
    n0 = e.q(e.x, 'rowCount')
    r = e.open(C2, 'MEN', 'USD', 600)
    line(7, 'err' in r and r['err'].startswith('E_PAYMENT') and 'balance on MEN' in r['err'] and e.q(e.x, 'rowCount') == n0, r)
    e.call(MINTER, e.c['MEN'], 'mint', (Account, acct(C2)), (Nat, 1))
    m0 = e.bal(e.c['MEN'], C2)
    r = e.open(C2, 'MEN', 'USD', 600)
    row = done(e, r)
    used = None
    if row and row['outcome']:
        o = row['outcome'][0]
        ad = o.get('added') if isinstance(o, dict) else None
        if ad:
            t0, _ = e.order('MEN', 'USD')
            used = ad['used0'] if t0 == 'MEN' else ad['used1']
    m1 = e.bal(e.c['MEN'], C2)
    # the unused MENES comes back as a payout, less its ledger fee when there is any
    back = men_amt - used if used is not None else None
    spent = m0 - m1
    line(7, 'ok' in r and used is not None and spent in (used + want + 2 * LFEE, used + want + 2 * LFEE + LFEE - min(LFEE, back or 0))
         and e.books_ok(), (r, row and row['result'], spent, used, want))

    # 8: A and B open ICP/X at once
    bA, bB, d0 = e.bals(A)['MEN'], e.bals(B)['MEN'], e.dao('MEN')
    mA = e.open(A, 'ICP', 'X', 600, call=False)
    mB = e.open(B, 'ICP', 'X', 600, call=False)
    for _ in range(40):
        e.run(1)
        if e.status(mA) is not None and e.status(mB) is not None: break
    rA, rB = e.status(mA), e.status(mB)
    e.settle()
    resA, resB = done(e, rA, False), done(e, rB, False)
    paid = [x for x in (resA, resB) if x and 'pool fee ' in x['result'] and 'paid' in x['result']]
    back = [x for x in (resA, resB) if x and 'pool fee returned' in x['result']]
    netA, netB = bA - e.bals(A)['MEN'], bB - e.bals(B)['MEN']
    line(8, len(paid) == 1 and len(back) == 1 and e.dao('MEN') - d0 == want and sorted([netA, netB])[1] == want + LFEE
         and sorted([netA, netB])[0] <= 3 * LFEE and e.books_ok(), (rA, rB, resA and resA['result'], resB and resB['result'], netA, netB))

    # 9: the Y deposit waits at its ledger; a breaker on Y comes on; the row is refused at its commit
    Mh = Var({'none': Types.Null, 'rejectBefore': Types.Null, 'applyThenReject': Types.Null, 'applyThenErr': Types.Null, 'okWithoutApply': Types.Null,
              'dupLie': Types.Null, 'errBusy': Types.Null, 'delay': Nat, 'hold': Text, 'applyThenHold': Text, 'errGeneric': Types.Null,
              'applyThenFalseErr': Types.Null})
    e.call(GOV, e.c['Y'], 'setGate', (Text, 'g9'), (Bool, False))
    e.call(GOV, e.c['Y'], 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mh), [{'hold': 'g9'}]))
    bA, d0 = e.bals(A)['MEN'], e.dao('MEN')
    m = e.open(A, 'USD', 'Y', 600, call=False)
    for _ in range(12): e.run(1)
    e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': e.c['Y'].to_str(), 'on': True, 'reason': 'test 9', 'pool': [], 'launch': []}))
    e.call(GOV, e.c['Y'], 'setGate', (Text, 'g9'), (Bool, True))
    for _ in range(40):
        e.run(1)
        if e.status(m) is not None: break
    r = e.status(m)
    e.settle()
    row = done(e, r, False) if r and 'ok' in r else None
    refused = row and 'refused' in str(row['stage']).lower() or (r and 'err' in r)
    netA = bA - e.bals(A)['MEN']
    line(9, refused and e.dao('MEN') == d0 and netA <= 2 * LFEE and e.pid('USD', 'Y') is None and e.books_ok(), (r, row and (row['stage'], row['result']), netA))
    e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': e.c['Y'].to_str(), 'on': False, 'reason': 'test 9 off', 'pool': [], 'launch': []}))
    e.call(GOV, e.c['Y'], 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mh), []))

    # 10
    pid = e.pid('USD', 'X')
    bA = e.bals(A)['MEN']
    t0, _ = e.order('USD', 'X')
    a0, a1 = (100 * E6, 200 * E8) if t0 == 'USD' else (200 * E8, 100 * E6)
    r = e.add(A, pid, FULL_LO, FULL_HI, a0, a1)
    row = done(e, r)
    pos = row['outcome'][0]['added']['position'] if row and row['outcome'] else None
    if pos is not None: xu_positions.append(pos)
    r2 = e.call(A, e.x, 'increaseLiquidity', (IncT, {'position': pos, 'amount0': a0, 'amount1': a1, 'minLiquidity': 0, 'deadlineSec': [],
                                                     'fromSubaccount': [], 'opId': []})) if pos is not None else {'err': 'no position'}
    done(e, r2)
    line(10, 'ok' in r and 'ok' in r2 and e.bals(A)['MEN'] == bA and e.books_ok(), (r, r2))

    # 11: the feed fails; the last ICP rate stays in use
    e.call(GOV, e.xrc, 'setFailing', (Bool, True))
    e.p.advance_time(400 * 10 ** 9); e.run(2)
    k0, d0 = e.xrc_calls(), e.dao('MEN')
    r = e.open(A, 'ICP', 'Y', 600, tier=10000)
    done(e, r)
    line(11, 'ok' in r and e.xrc_calls() == k0 + 1 and e.dao('MEN') - d0 == want and e.books_ok(), (r, e.xrc_calls(), e.dao('MEN') - d0))
    e.call(GOV, e.xrc, 'setFailing', (Bool, False))
    w = World([A], feed_up=False)
    d0 = w.dao('MEN')
    r = w.open(A, 'USD', 'X', 600)
    row = done(w, r)
    r2 = w.open(A, 'USD', 'Y', 300)
    line(11, 'ok' in r and row and f'pool fee {FALLBACK} paid' in row['result'] and w.dao('MEN') - d0 == FALLBACK
         and 'err' in r2 and r2['err'].startswith('E_POOL_TOO_SMALL') and w.books_ok(), (r, row and row['result'], r2))

    # 12: the bounds, each read after priceMaxAgeSec, each on a pair and fee not open yet
    cases = [('pumped', POOL_ICP, POOL_MEN // 10, False, FLOOR, 'X', 'Y', 500), ('dumped', POOL_ICP, POOL_MEN * 10, False, CEIL, 'X', 'Y', 10000),
             ('paused', POOL_ICP, POOL_MEN, True, FALLBACK, 'MEN', 'X', 3000), ('thin', 2_000 * E8, 25_000 * E8, False, FALLBACK, 'MEN', 'Y', 3000)]
    for name, icp, men, paused, exp, ta, tb, tier in cases:
        e.set_pool(icp, men, paused)
        e.p.advance_time(400 * 10 ** 9); e.run(2)
        d0 = e.dao('MEN')
        r = e.open(A, ta, tb, 600, tier=tier)
        row = done(e, r)
        line(12, 'ok' in r and row and f'pool fee {exp} paid' in row['result'] and e.dao('MEN') - d0 == exp and e.books_ok(), (name, r, row and row['result']))
    e.set_pool(POOL_ICP, POOL_MEN, False)
    e.p.advance_time(400 * 10 ** 9); e.run(2)

    # 13
    e.set_settings(poolOpenFeeUsd=0)
    b0, d0 = e.bals(A)['MEN'], e.dao('MEN')
    t = e.q(e.x, 'poolOpenTerms', (Prin, e.c['USD'].to_str()), (Prin, e.c['Y'].to_str()), (Nat, 500))
    r = e.open(A, 'USD', 'Y', 700, tier=500)
    done(e, r)
    line(13, not t['fee'] and 'ok' in r and e.bals(A)['MEN'] == b0 and e.dao('MEN') == d0 and e.books_ok(), (t, r))
    e.set_settings(poolOpenFeeUsd=20 * USD)

    # 14: hubs = [USD]; X/USD emptied (every position on it removed)
    e.set_settings(hubs=[e.c['USD']])
    pid_xu, pid_uy = e.pid('USD', 'X'), e.pid('USD', 'Y', 500)
    def via_usd():
        return [c for c in e.q(e.x, 'routeCandidates', (Prin, e.c['X'].to_str()), (Prin, e.c['Y'].to_str())) if list(c) == [pid_xu, pid_uy]]
    before = via_usd()
    for pp in xu_positions:
        rr = e.remove(A, pp)
        if 'err' in rr: print('    remove', pp, rr)
    e.settle()
    after = via_usd()
    direct = [c for c in e.q(e.x, 'routeCandidates', (Prin, e.c['X'].to_str()), (Prin, e.c['USD'].to_str())) if list(c) == [pid_xu]]
    line(14, before and not after and direct and e.books_ok(), (pid_xu, pid_uy, before, after, direct))

    # 15
    frm = os.environ.get('XC_FROM')
    if not frm:
        line(15, False, 'XC_FROM not set')
    else:
        up = os.environ.get('XC_UPGRADE_WASM') or e.xw
        w = World([A], exchange_wasm=frm)
        r0 = w.open(A, 'USD', 'X', 600)
        done(w, r0)
        m0 = w.bals(A)['MEN']
        w.stop_upgrade_start(up)
        cur = w.q(w.x, 'getPoolOpenSettings')['current']
        r = w.open(A, 'ICP', 'X', 600)
        row = done(w, r)
        pid = w.pid('USD', 'X')
        t0, _ = w.order('USD', 'X')
        a0, a1 = (100 * E6, 200 * E8) if t0 == 'USD' else (200 * E8, 100 * E8)
        r2 = w.add(A, pid, FULL_LO, FULL_HI, a0, a1)
        done(w, r2)
        line(15, 'ok' in r0 and cur['poolOpenFeeUsd'] == 20 * USD and pstr(cur['poolFeeToken'][0]) == w.c['MEN'].to_str() and 'ok' in r
             and row and 'pool fee' in row['result'] and m0 - w.bals(A)['MEN'] == want + LFEE and 'ok' in r2 and w.books_ok(),
             (r0, cur, r, row and row['result'], m0 - w.bals(A)['MEN'], r2))

    red = [k for k, v in sorted(LINES.items()) if not v]
    print('RESULT', 'PASS' if not red else f'RED lines {red}', flush=True)
    sys.exit(1 if red else 0)


if __name__ == '__main__':
    main()
