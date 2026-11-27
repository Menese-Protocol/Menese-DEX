"""M9: buying in a round and selling back at once (docs/TESTS.md
lines 1-5 and 2-1).

(a) Design A on one liquidity range across the band. A round moves the bought token's price from p0 to p1, with
    p1 <= p0 (1 + 3f) (the band, 3 x the fee). Every order on that side pays the round's rate. That rate is the pool
    leg's average price, and the rounding cap only lowers the output, so the price paid per token is P >= P_avg. On
    one range of constant liquidity, P_avg = sqrt(p0) * sqrt(p1) (v3's amount formulas). The order pays the fee f on
    the way in and sells back at no more than p1 with the fee again. Claim: it gets back less than it paid, for every
    fee 0 < f <= 1% and every size.
    Plant: a band of 5 x the fee, which must be broken.
(b) The same with the one-range condition dropped (P >= p0 only: liquidity may be dense where the leg starts and thin
    to the band's edge). Expected to be broken. The model Z3 returns is printed.
(c) O1, the launch opening round at the end price, on the curve's integer arithmetic (src/engine/Curve.mo, as in M7).
    After the round the curve is in a state left by a buy (t1 = ceil(k / q1)). Each opening buyer gets
    floor(net * t1 / q1) tokens, and selling them back at once returns q1 - ceil(k / (t1 + n)), before the curve fee.
    Claim: that is at most the net paid in.
    Plant: tokens at the price before the round, (q0, t0) with q0 < q1, a state left by a buy, which must be broken.
(c2) The rule as built: the smaller of the end-price amount and the average-price amount, on a fresh curve."""
import sys
from z3 import Reals, Ints, And, Implies, If, Solver, Not, sat, unsat
from m1_muldiv import prove


def band(mult):
    f, s0, s1, a, P = Reals('f s0 s1 a P')
    pre = And(f > 0, f <= 0.01, s0 > 0, s1 >= s0, a > 0,
              s1 * s1 <= s0 * s0 * (1 + mult * f),       # the band
              P >= s0 * s1)                               # the round's price, one range
    tokens = a * (1 - f) / P
    back = tokens * s1 * s1 * (1 - f)                     # sale at no more than the end price, fee again
    return pre, back < a, (f, s0, s1, a, P)


def main():
    ok = True
    pre, claim, _ = band(3)
    ok &= prove('M9a design A, one range across the band: a round trip in the round loses', Implies(pre, claim))
    pre, claim, _ = band(5)
    ok &= prove('M9a plant: a band of 5 x the fee lets a round trip gain', Implies(pre, claim), expect=sat)
    # (b) no one-range condition: the price paid is only known to be at least p0
    f, s0, s1, a, P = Reals('f s0 s1 a P')
    pre = And(f > 0, f <= 0.01, s0 > 0, s1 >= s0, a > 0, s1 * s1 <= s0 * s0 * (1 + 3 * f), P >= s0 * s0)
    back = a * (1 - f) / P * s1 * s1 * (1 - f)
    ok &= prove('M9b design A with uneven liquidity in the band (price paid only >= p0): counterexample expected',
                Implies(pre, back < a), expect=sat)
    s = Solver(); s.add(pre, Not(back < a)); s.check(); m = s.model()
    print('  M9b model:', {str(d): str(m[d]) for d in m.decls()}, flush=True)
    # (c) O1 on integers
    q1, t1, k, net, q0, t0 = Ints('q1 t1 k net q0 t0')
    def ceil_div(x, y): return (x + y - 1) / y
    left_by_buy = lambda q, t: t == ceil_div(k, q)
    reach = And(k > 0, q1 > 0, t1 > 0, left_by_buy(q1, t1), q1 < t1, net >= 0)
    n = (net * t1) / q1
    gross = q1 - ceil_div(k, t1 + n)
    ok &= prove('M9c O1: selling back at once what the opening round gave returns at most the net paid', Implies(reach, gross <= net))
    n_plant = (net * t0) / q0
    gross_p = q1 - ceil_div(k, t1 + n_plant)
    reach_p = And(reach, q0 > 0, t0 > 0, left_by_buy(q0, t0), q0 < q1)
    ok &= prove('M9c plant: tokens at the price before the round let a sale return more than the net', Implies(reach_p, gross_p <= net), expect=sat)
    # (c2) the rule as built (src/engine/Curve.mo openingRate): a fresh curve (q*t = k), a round total b, one buyer
    # with net <= b, who gets the smaller of floor(net*t1/q1) and floor(net*X/b); selling back at once returns <= net
    q, t, b = Ints('q t b')
    kf = q * t
    q1f = q + b
    t1f = ceil_div(kf, q1f)
    xf = t - t1f
    nf = If(b * t1f <= xf * q1f, (net * t1f) / q1f, (net * xf) / b)
    grossf = q1f - ceil_div(kf, t1f + nf)
    reachf = And(q > 0, t > q, b > 0, net >= 0, net <= b, q1f < t1f)    # q < t after the round: M9c3
    ok &= prove('M9c2 O1 as built (the smaller of end price and average): selling back at once returns at most the net paid',
                Implies(reachf, grossf <= net))
    # (c3) q < t in every state the curve reaches inside the settings' bounds (src/Settings.mo check(), Curve.params):
    # q/t is largest at graduation, q = Q0 + R and t = T0 - S, and that ratio is R / (N - S)
    for name, rmax, want in (('', 10 ** 13, unsat), (' plant: graduationTarget up to 10^15', 10 ** 15, sat)):
        R, N = Reals('R N')
        S = 0.7931 * N
        T0 = S * S / (2 * S - N)
        Q0 = R * (T0 - S) / S
        bounds = And(R >= 10 ** 10, R <= rmax, N >= 10 ** 14, N <= 10 ** 20)
        ok &= prove(f'M9c3 the curve keeps q < t inside the settings bounds (q/t at graduation < 1/2){name}',
                    Implies(bounds, (Q0 + R) / (T0 - S) < 0.5), expect=want)
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
