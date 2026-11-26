"""Second implementation of the launch curve (gate 7), from the curve's formulas."""
from math import isqrt

Q96 = 1 << 96


def ceil_div(a, b): return -(-a // b)


def params(R, N):
    """(Q0, T0, S) from the graduation target R and the supply N (the curve)."""
    S = N * 7931 // 10_000
    T0 = S * S // (2 * S - N)
    return R * (T0 - S) // S, T0, S


class Curve:
    def __init__(self, Q0, T0, S, fee_bps):
        self.Q0, self.T0, self.S, self.fee_bps = Q0, T0, S, fee_bps
        self.k = Q0 * T0
        self.q, self.t = Q0, T0
        self.sold = 0
        self.priced_out = 0
        self.rate = None
        self.graduated = False

    @property
    def L(self):
        tg = self.T0 - self.S
        return tg - (tg * tg) // self.T0

    def fee(self, amount): return ceil_div(amount * self.fee_bps, 10_000)

    def tokens_for(self, d):
        """Tokens a quote amount d (after fee) buys, before the S cap."""
        return self.t - ceil_div(self.k, self.q + d)

    def buy(self, gross):
        """Returns (tokens out, gross used, quote back, fee, graduates). A buy reaching S uses the smallest
        gross whose net (gross - fee) buys the rest of S; the remainder comes back."""
        left = self.S - self.sold
        f = self.fee(gross)
        out = self.tokens_for(gross - f)
        if out < left:
            self.q += gross - f; self.t -= out; self.sold += out
            return out, gross, 0, f, False
        lo, hi = 0, gross          # tokens_for(net(hi)) >= left
        while hi - lo > 1:
            m = (lo + hi) // 2
            if self.tokens_for(m - self.fee(m)) >= left: hi = m
            else: lo = m
        g = hi
        fu = self.fee(g)
        self.q += g - fu; self.t -= left; self.sold += left
        return left, g, gross - g, fu, True

    def sell(self, n):
        """Returns (quote out after fee, fee)."""
        gross = self.q - ceil_div(self.k, self.t + n)
        f = self.fee(gross)
        self.q -= gross; self.t += n; self.sold -= n
        return gross - f, f

    def opening(self, buys):
        """buys: list of (id, gross). O1: each buyer gets the smaller of its net at the curve's
        price after the round (q1 / t1) and its net at the round's average (B / X). The curve moves as one buy of
        B; the tokens X counts beyond those delivered are priced out. Returns {id: (tokens, fee)} and (B, X)."""
        fees = {i: self.fee(g) for i, g in buys}
        B = sum(g - fees[i] for i, g in buys)
        X = min(self.tokens_for(B), self.S - self.sold)
        q1, t1 = self.q + B, self.t - X
        fills = {i: (min((g - fees[i]) * t1 // q1, (g - fees[i]) * X // B) if B else 0, fees[i]) for i, g in buys}
        # the round's one rate, as the exchange writes it: quote / tokens
        self.rate = f'{q1}/{t1}' if (B == 0 or t1 * B <= X * q1) else f'{B}/{X}'
        delivered = sum(v[0] for v in fills.values())
        self.q += B; self.t -= X; self.sold += X
        self.priced_out += X - delivered
        return fills, B, X

    def graduation(self, quote_is_token0):
        """R, L, sqrtPriceX96 of the pool at the curve's last price R / L in pool order."""
        R = self.q - self.Q0
        L = self.L
        a0, a1 = (R, L) if quote_is_token0 else (L, R)   # pool amounts in token order
        return R, L, isqrt((a1 << 192) // a0)            # price = token1 per token0
