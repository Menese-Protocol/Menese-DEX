"""The independent replay for standing orders (docs/TESTS.md, SO-1 proof 2 and SO-2 proof 2). Written
from (sections 1 to 4); it shares no code with the exchange.
Its tick math is test/py/v3ref.py (v3-core's TickMath, in Python).

Inputs: per pool, the second its observations start, its tick then, and the tick at the end of every step's second
(read from getPool); the check log (second, average) the harness read after every step; each order's parameters and
the times it became armed (placement, a #keep return)."""
import math
import v3ref

Q96 = 2 ** 96


def sqrt_at(t): return v3ref.getSqrtRatioAtTick(t)
def tick_at(p): return v3ref.getTickAtSqrtRatio(p)


def tick_down(p):
    """the largest tick whose sqrt price is at most p"""
    return tick_at(p)


def tick_up(p):
    """the smallest tick whose sqrt price is at least p"""
    t = tick_at(p)
    return t if sqrt_at(t) == p else t + 1


def trail_ticks(bps):
    """the smallest d with price(-d) at most 1 - bps/10^4, from the sqrt of that ratio"""
    s = math.isqrt(((10_000 - bps) * Q96 * Q96) // 10_000)
    return -tick_at(s)


def floor_price(x, zero, s):
    return (x * s * s) // (Q96 * Q96) if zero else (x * Q96 * Q96) // (s * s)


def floor_tick(x, zero, t, bps):
    s = sqrt_at(t)
    return (x * s * s * (10_000 - bps)) // (Q96 * Q96 * 10_000) if zero else (x * Q96 * Q96 * (10_000 - bps)) // (s * s * 10_000)


def floor_of(kind, x, zero, fire):
    """an execution's floor from its order's kind and the fire record it executes on"""
    name, k = next(iter(kind.items()))
    if name == 'limit': return floor_price(x, zero, k['price'])
    if name == 'stop': return (floor_price(x, zero, k['price']) * (10_000 - k['slipBps'])) // 10_000
    if name == 'trailing': return floor_tick(x, zero, fire['triggerTick'], k['slipBps'])
    return floor_tick(x, zero, fire['avgTick'], k['maxDeviationBps'])


class Oracle:
    """A pool's tick as a function of whole seconds: tick(u) is the tick at the end of second u, held until the next
    second that changed it. tc(s) is the sum of tick(u) for u from the start to s - 1."""

    def __init__(self, start, tick0):
        self.start = start
        self.seg = [(start, tick0)]          # (from second, tick), increasing
        self.cum = [0]                       # tc at each segment's start

    def at(self, sec, tick):
        last_s, last_t = self.seg[-1]
        if sec < last_s: raise ValueError('the path went back in time')
        if tick == last_t: return
        c = self.cum[-1] + last_t * (sec - last_s)
        if sec == last_s:
            self.seg[-1] = (sec, tick)
        else:
            self.seg.append((sec, tick)); self.cum.append(c)

    def tc(self, s):
        lo, hi = 0, len(self.seg) - 1
        while lo < hi:
            m = (lo + hi + 1) // 2
            if self.seg[m][0] <= s: lo = m
            else: hi = m - 1
        return self.cum[lo] + self.seg[lo][1] * (s - self.seg[lo][0])

    def average(self, s, w):
        if s - w < self.start: return None
        d = self.tc(s) - self.tc(s - w)
        return d // w                        # Python's // rounds toward negative infinity


def level_cond(above, level, avg):
    return avg >= level if above else avg <= level


def plan(kind, zero):
    """(level, above, d) of an order, from its kind, as section 8's reading 2 states"""
    name, k = next(iter(kind.items()))
    if name == 'limit': return ((tick_up(k['price']) if zero else tick_down(k['price'])), zero, 0)
    if name == 'stop': return ((tick_down(k['price']) if zero else tick_up(k['price'])), not zero, 0)
    if name == 'trailing': return (0, False, trail_ticks(k['trailBps']))
    return (0, False, 0)


class PoolReplay:
    """The price orders of one pool through its checks (section 8, readings 3 and 4).

    Level orders are armed, or waiting to re-arm after a #keep miss: one waiting is armed at the first check whose
    average is back across its level (counted as re-armed), and fires at a subsequent check that reaches it.
    A trailing order's highest value starts at the value it was armed at (value = average for an order selling
    token0, -average for token1); when the pool had no average then, it starts at the first check that has one. It
    is then raised by the checks, and fires when the value falls its distance below that high.

    The trailing groups are kept beside the highs to count what the exchange meters: a group per high h, {id: d}. A
    check's value v pops every group with h <= v (m counts them) and merges them into one group at v; arming joins
    the group at its value, touching no other group. A group fires its orders with h - d >= v, smallest d first; an
    order that ended while in a group stays there (dead) until it reaches the top of its heap at a firing. The fires
    found from the groups must equal those found from the per-order highs (`inconsistent` counts the checks where they
    do not)."""

    def __init__(self):
        self.level = {}       # id -> [above, level, armed]
        self.trail = {}       # id -> [sign, d, high or None (no average when armed: joins at the next check)]
        self.groups = {1: {}, -1: {}}     # sign -> {h: {id: d}}
        self.pending = {1: {}, -1: {}}    # sign -> {id: d}
        self.dead = set()
        self.inconsistent = 0

    def add(self, oid, kind, zero, rearm=False, start=None):
        name = next(iter(kind))
        lv, above, d = plan(kind, zero)
        self.dead.discard(oid)
        if name in ('limit', 'stop'): self.level[oid] = [above, lv, not rearm]
        elif name == 'trailing':
            sign = 1 if zero else -1
            self.trail[oid] = [sign, d, start]
            if start is None: self.pending[sign][oid] = d
            else: self.groups[sign].setdefault(start, {})[oid] = d

    def drop(self, oid):
        self.level.pop(oid, None)
        if self.trail.pop(oid, None) is not None: self.dead.add(oid)

    def check(self, avg):
        """(fired {id: trigger tick}, groups popped, level orders re-armed) at a check with this average. Fired orders
        leave the replay until added again."""
        fired, r = {}, 0
        for oid, (above, lv, armed) in list(self.level.items()):
            if not armed and not level_cond(above, lv, avg): self.level[oid][2] = True; r += 1
        for oid, (above, lv, armed) in list(self.level.items()):
            if self.level[oid][2] and level_cond(above, lv, avg): fired[oid] = lv
        m = 0
        for sign in (1, -1):
            v, gs = sign * avg, self.groups[sign]
            low = sorted(h for h in gs if h <= v)
            merged = {}
            for h in low: merged.update(gs.pop(h))
            m += len(low)
            merged.update(self.pending[sign]); self.pending[sign] = {}
            if merged: gs.setdefault(v, {}).update(merged)
        trail_fired = {}
        for oid, (sign, d, high) in list(self.trail.items()):
            v = sign * avg
            h = v if high is None else max(high, v)
            self.trail[oid][2] = h
            if v <= h - d: trail_fired[oid] = sign * (h - d)
        group_fired = {}
        for sign in (1, -1):
            v, gs = sign * avg, self.groups[sign]
            for h in sorted(gs):
                g = gs[h]
                if h - min(g.values()) < v: continue
                for oid, d in sorted(g.items(), key=lambda x: (x[1], x[0])):
                    if oid in self.dead: del g[oid]; self.dead.discard(oid)
                    elif h - d >= v: del g[oid]; group_fired[oid] = sign * (h - d)
                    else: break
            for h in [h for h, g in gs.items() if not g]: del gs[h]
        if group_fired != trail_fired: self.inconsistent += 1
        fired.update(trail_fired)
        for oid in fired:
            self.level.pop(oid, None); self.trail.pop(oid, None)
        return fired, m, r
