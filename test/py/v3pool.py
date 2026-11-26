"""Independent swap loop over a pool's initialized ticks, from the Uniswap v3 rules (UniswapV3Pool.swap),
with the exchange's tick cap. It shares only the step math (v3ref.py, itself byte-checked against
v3-core) with nothing else: the tick search here is a sorted list, not the engine's ordered map walk.

Tick cap rule: a swap stops at an initialized tick it would cross as the (cap+1)th; the price stays at
that tick and the tick index is the tick (moving down) or the tick minus one (moving up)."""
from bisect import bisect_left, bisect_right
import v3ref as R

RESERVE_CAP = 1 << 127


class PoolSim:
    def __init__(self, sqrtP, tick, liquidity, ticks, spacing, fee, reserve0=0, reserve1=0):
        self.sqrtP, self.tick, self.L = sqrtP, tick, liquidity
        self.net = dict(ticks)
        self.comp = sorted(t // spacing for t in self.net)
        self.spacing, self.fee = spacing, fee
        self.r0, self.r1 = reserve0, reserve1

    @classmethod
    def from_exchange(cls, view, ticks):
        sp = {500: 10, 3000: 60, 10000: 200}[view['fee']]
        return cls(view['sqrtPriceX96'], view['tick'], view['liquidity'], ticks, sp, view['fee'], view['reserve0'], view['reserve1'])

    def copy(self):
        c = PoolSim.__new__(PoolSim)
        c.__dict__.update(self.__dict__)
        return c

    def next_init(self, tick, lte):
        """v3 TickBitmap.nextInitializedTickWithinOneWord, from its definition: 256 compressed ticks a word."""
        c = tick // self.spacing  # floor, as v3 does for negative ticks
        if lte:
            lo = (c >> 8) << 8
            i = bisect_right(self.comp, c) - 1
            if i >= 0 and self.comp[i] >= lo: return self.comp[i] * self.spacing, True
            return lo * self.spacing, False
        c1 = c + 1
        hi = ((c1 >> 8) << 8) + 255
        i = bisect_left(self.comp, c1)
        if i < len(self.comp) and self.comp[i] <= hi: return self.comp[i] * self.spacing, True
        return hi * self.spacing, False

    def swap(self, z, amount, limit, cap, fee=None):
        """Exact input `amount` > 0. Returns dict(inp, out, sqrtP, tick, L, crossed, capped) or None (v3 revert)."""
        fee = self.fee if fee is None else fee
        if z and not (limit < self.sqrtP and limit > R.MIN_SQRT_RATIO): return None
        if not z and not (limit > self.sqrtP and limit < R.MAX_SQRT_RATIO): return None
        rem, out = amount, 0
        sp, tick, L = self.sqrtP, self.tick, self.L
        crossed, capped = 0, False
        steps = []          # (fee amount, liquidity) of each step, for the owners' share of the fee (pool activity)
        while rem != 0 and sp != limit:
            start = sp
            tn, init = self.next_init(tick, z)
            tn = max(R.MIN_TICK, min(R.MAX_TICK, tn))
            pn = R.getSqrtRatioAtTick(tn)
            target = (limit if pn < limit else pn) if z else (limit if pn > limit else pn)
            sp, a_in, a_out, fa = R.computeSwapStep(sp, target, L, rem, fee)
            rem -= a_in + fa
            out += a_out
            steps.append((fa, L))
            if sp == pn:
                if init:
                    if crossed >= cap:
                        capped = True
                        tick = tn if z else tn - 1
                        break
                    crossed += 1
                    n = self.net[tn]
                    L = R.addDelta(L, -n if z else n)
                tick = tn - 1 if z else tn
            elif sp != start:
                tick = R.getTickAtSqrtRatio(sp)
        return {'inp': amount - rem, 'out': out, 'sqrtP': sp, 'tick': tick, 'L': L, 'crossed': crossed, 'capped': capped, 'steps': steps}

    def apply(self, z, res):
        self.sqrtP, self.tick, self.L = res['sqrtP'], res['tick'], res['L']
        if z: self.r0 += res['inp']; self.r1 -= res['out']
        else: self.r1 += res['inp']; self.r0 -= res['out']


def extreme(z):
    return R.MIN_SQRT_RATIO + 1 if z else R.MAX_SQRT_RATIO - 1
