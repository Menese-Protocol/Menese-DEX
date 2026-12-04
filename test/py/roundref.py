"""Second implementation of the round clearing rule, written from the
rule, not from Round.mo. Uses PoolSim (v3pool.py) for the pool leg.

  fee_i = ceil(gross_i * fee / 1e6), net_i = gross_i - fee_i
  side A = token0 if n0 * P >= n1 (P = sqrtP^2 / 2^192), else token1
  f(x)   = pool output for x of A with fee 0, or None when the pool cannot take all of x
           (tick cap, price range, the input reserve with the fees reaching 2^127, output above reserve)
  x      = the largest x in [0, min(NA, Xmax)] with (f(x)+NB)*(NA-x) >= NB*NA
  if f(Xmax) = 0, or side A is more than the pool and side B absorb at Xmax, side A is filled pro rata to
     NA' = Xmax + NB*Xmax // f(Xmax) (or NB at the pool price when f = 0), each order's fee refunded in proportion
  band edges (b = 3 x fee level in bps, at the opening price P): lo(net) = net * rate * (1e4 - b) / 1e4 and
     hi(net) = net * rate * 1e4 / (1e4 - b), rate = P for token0 in, 1/P for token1 in; a fill with no instant
     quote is paid at most hi(used); a fill whose output at the round's rate (before the instant cap) is below
     lo(used) is below its floor
  rate   = (f(x) + NB) / NA ; side A gets floor(net * rNum / rDen) ; side B gets floor(net * rDen / rNum)
  an order whose output is below its floor leaves (the newest first) and the round is solved again."""
from v3pool import PoolSim, extreme, RESERVE_CAP
import math


def band_input(pool, zin, na, cap):
    """design A: input that takes the pool to 3 x its fee level of price move (fee 0), or all of na"""
    if na == 0: return 0
    s2 = pool.sqrtP * pool.sqrtP; b = 3 * pool.fee // 100
    lim = math.isqrt(s2 * (10_000 - b) // 10_000) + 1 if zin else math.isqrt(s2 * (10_000 + b) // 10_000)
    r = pool.swap(zin, na, lim, cap, fee=0)
    return 0 if r is None else r['inp']

Q192 = 1 << 192


def leg(pool, zin, x, cap, fees_in):
    res_in = pool.r0 if zin else pool.r1
    if res_in + x + fees_in >= RESERVE_CAP: return None
    r = pool.swap(zin, x, extreme(zin), cap, fee=0)
    if r is None or r['capped'] or r['inp'] != x: return None
    if r['out'] > (pool.r1 if zin else pool.r0): return None
    return r


def f_of(pool, zin, x, cap, fees_in):
    if x == 0: return 0
    r = leg(pool, zin, x, cap, fees_in)
    return None if r is None else r['out']


def largest(pred, hi):
    """Largest x in [0, hi] with pred(x), given pred(0) and a single switch from True to False."""
    if pred(hi): return hi
    lo, top = 0, hi
    while top - lo > 1:
        m = (lo + top) // 2
        if pred(m): lo = m
        else: top = m
    return lo


def instant_out(pool, z, inp, cap):
    """what one order alone gets in the instant lane on this pool state for `inp` (fee per step), or None
    when the instant lane could not fill all of it"""
    if inp == 0: return None
    r = pool.swap(z, inp, extreme(z), cap)
    if r is None or r['capped'] or r['inp'] != inp: return None
    res_in, res_out = (pool.r0, pool.r1) if z else (pool.r1, pool.r0)
    if res_in + inp >= RESERVE_CAP or r['out'] > res_out: return None
    return r['out']


def solve(pool, orders, cap):
    """orders: list of (id, zeroForOne, gross) in id order. Returns dict like Round.solve."""
    fees = [min(-(-g * pool.fee // 1_000_000), g) for _, _, g in orders]
    nets = [g - f for (_, _, g), f in zip(orders, fees)]
    n0 = sum(n for (_, z, _), n in zip(orders, nets) if z)
    n1 = sum(n for (_, z, _), n in zip(orders, nets) if not z)
    sp = pool.sqrtP
    zin = n0 * sp * sp >= n1 * Q192
    na, nb = (n0, n1) if zin else (n1, n0)
    fee_in = sum(f for (_, z, _), f in zip(orders, fees) if z == zin)

    xmax = min(largest(lambda x: f_of(pool, zin, x, cap, fee_in) is not None, na), band_input(pool, zin, na, cap))

    def root(na_, hi, fin):
        def ok(x):
            f = f_of(pool, zin, x, cap, fin)
            return f is not None and (f + nb) * (na_ - x) >= nb * na_
        return largest(ok, hi)

    x0 = root(na, min(na, xmax), fee_in)
    na_use, scaled = na, False
    if x0 == xmax and xmax < na:
        fmax = f_of(pool, zin, xmax, cap, fee_in) or 0
        if fmax == 0 or (fmax + nb) * (na - xmax) > nb * na:
            capv = xmax + (nb * xmax) // fmax if fmax > 0 else ((nb * Q192) // (sp * sp) if zin else (nb * sp * sp) // Q192)
            na_use = min(capv, na)
            scaled = na_use < na
    # design P: side A, when scaled, fills in arrival order (id), each order fully before the next
    used, room = [], na_use
    for (oid, z, _), n in sorted(zip(orders, nets), key=lambda t: t[0][0]):
        if z == zin and scaled: u = min(n, room); room -= u
        else: u = n
        used.append((oid, u))
    used = [dict(used)[oid] for oid, _, _ in orders]
    na2 = sum(u for (_, z, _), u in zip(orders, used) if z == zin)
    kept = []
    for f, n, u in zip(fees, nets, used):
        kept.append(f if (n == 0 or u == n) else f - (f * (n - u)) // n)
    feeA = sum(k for (_, z, _), k in zip(orders, kept) if z == zin)
    feeB = sum(k for (_, z, _), k in zip(orders, kept) if z != zin)
    x = root(na2, min(na2, xmax), feeA) if scaled else x0
    r = leg(pool, zin, x, cap, feeA) if x > 0 else None
    f = r['out'] if r else 0
    rnum, rden = f + nb, na2
    b = 3 * pool.fee // 100
    s2 = sp * sp
    lo = lambda z, u: (u * s2 * (10_000 - b)) // (Q192 * 10_000) if z else (u * Q192 * (10_000 - b)) // (s2 * 10_000)
    hi = lambda z, u: (u * s2 * 10_000) // (Q192 * (10_000 - b)) if z else (u * Q192 * 10_000) // (s2 * (10_000 - b))
    fills = []
    paidA = paidB = 0
    for (oid, z, g), k, u in zip(orders, kept, used):
        a = z == zin
        got = ((u * rnum) // rden if rden else 0) if a else ((u * rden) // rnum if rnum else 0)
        q = instant_out(pool, z, u + k, cap)       # option B rounding: never more than alone at once
        got = min(got, q) if q is not None else min(got, hi(z, u))
        if a: paidB += got
        else: paidA += got
        even = ((u * rnum) // rden if rden else 0) if a else ((u * rden) // rnum if rnum else 0)
        fills.append({'id': oid, 'sideA': a, 'fee': k, 'refund': g - k - u, 'used': u, 'out': got, 'bandFloor': lo(z, u), 'atRate': even})
    return {'zeroIn': zin, 'x': x, 'f': f, 'rNum': rnum, 'rDen': rden, 'leg': r, 'fills': fills, 'feeA': feeA, 'feeB': feeB,
            'dustA': (na2 - x) - paidA, 'dustB': rnum - paidB, 'scaled': scaled}


def floor_of(o, fl, prorate):
    """The output a fill must reach: the order's floor (its minOut), or with prorate (carry) that
    floor prorated to the input the fill uses, ceil(floor * (gross - refund) / amount), where amount is the order's
    whole input and gross what it brings to this round."""
    if not prorate: return o['floor']
    amt = o.get('amount', o['gross'])
    return -(-o['floor'] * (o['gross'] - fl['refund']) // amt)


def clear(pool, orders, cap, prorate=False):
    """orders: list of dict(id, z, gross, floor[, amount]) for single-pool orders. Applies the removal rule.
    Returns (solution or None, removed ids)."""
    live = sorted(orders, key=lambda o: o['id'])
    removed = []
    while live:
        sol = solve(pool, [(o['id'], o['z'], o['gross']) for o in live], cap)
        # design P: an order that gets nothing only because earlier orders took the band waits whole: not a miss
        fail = [o['id'] for o, fl in zip(live, sol['fills'])
                if not (fl['sideA'] and sol['scaled'] and fl['used'] == 0) and (fl['out'] < max(floor_of(o, fl, prorate), 1) or fl['atRate'] < fl['bandFloor'])]
        if not fail: return sol, removed
        v = max(fail)
        removed.append(v)
        live = [o for o in live if o['id'] != v]
    return None, removed
