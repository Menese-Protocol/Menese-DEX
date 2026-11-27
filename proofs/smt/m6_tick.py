"""M6 getTickAtSqrtRatio (src/math/TickMath.mo:53-87): ratio(t) <= r < ratio(t + 1) for the returned t, for every
r in [MIN_SQRT_RATIO, MAX_SQRT_RATIO). Pass lines: docs/TESTS.md.

The argument has two parts.
  1. Boundaries, exhaustive. For every tick t the value at ratio(t) is t and the value at ratio(t) - 1 is t - 1.
     On the compiled code: gate 2's tickProps (proof 2 of gate 2, docs/TESTS.md).
     On this transcription: m6_boundaries.py (M6-9). M5, ratio strictly increasing, is exhaustive in gate 2.
  2. Monotonicity, proved here about the transcription: sp <= sp' gives tick(sp) <= tick(sp').
Together they give M6. An r with ratio(t) <= r <= ratio(t + 1) - 1 lies between two boundaries that both give t
(M6-8).

The transcription is written once and runs on z3 terms (these proofs) and on Python integers (m6_boundaries.py),
so the code the boundaries are checked on is the code the lemmas are about.

The lemma chain:
  M6-1  msb, per k in 64..191: 2^k <= x < 2^(k+1) gives msb(x) = k; 2^k <= x < 2^192 gives msb(x) >= k
  M6-2  normalisation, per k: monotone on [2^k, 2^(k+1)), into [2^127, 2^128)
  M6-3  one squaring step: S1, S2 (r*r bounds and monotone, nonlinear, on r alone), then STEPR and STEP as glue
        with r*r a fresh integer P; plant: r not halved
  M6-4  the 14-step loop as glue on fresh integers, from STEPR and STEP instances
  M6-5  log2 range per k (LOGRANGE_k) and log2 monotone per k (LOG_k), glue
  M6-6  tickLow, tickHi monotone in log2 and 0 <= tickHi - tickLow <= 1
  M6-7  the final choice monotone, getSqrtRatioAtTick uninterpreted; plant: the choice reversed
  M6-8  closing glue                                       usage: python3 proofs/smt/m6_tick.py
"""
import sys
from z3 import Int, Ints, Function, IntSort, If, And, Or, Not, Implies, is_expr, sat, unsat
from m1_muldiv import prove

MIN_SR, MAX_SR = 4295128739, 1461446703485210103287273052203988822378723970342
MIN_TICK, MAX_TICK = -887272, 887272
C = 255738958999603826347141
A = 3402992956809132418596140100660247210
B = 291339464771989622907027621153398088495
K_LO, K_HI = 64, 191                      # msb(sp * 2^32) over the domain
BITS = list(range(63, 49, -1))            # the loop's bits
R_LO, R_HI = 2 ** 127, 2 ** 128


# ---- the transcription: runs on Python integers and on z3 terms ----
def _z(*xs): return any(is_expr(x) for x in xs)
def ite(c, a, b): return If(c, a, b) if _z(c, a, b) else (a if c else b)
def div(a, b):  # b > 0 everywhere here; SMT-LIB div by a positive divisor is the floor, as U.floorDiv and Nat '/'
    return a / b if _z(a, b) else a // b


def msb(x):
    r, m = x, 0
    for sh, pw in ((128, 2 ** 128), (64, 2 ** 64), (32, 2 ** 32), (16, 2 ** 16), (8, 256), (4, 16), (2, 4)):
        c = r >= pw
        m = m + ite(c, sh, 0); r = ite(c, div(r, pw), r)
    return m + ite(r > 1, 1, 0)


def norm(x, m):                            # m concrete
    return div(x, 2 ** (m - 127)) if m >= 128 else x * 2 ** (127 - m)


def step_p(P, plant=False):                # P = r * r
    sq = div(P, 2 ** 127)
    f = div(sq, 2 ** 128)
    return f, (sq if plant else ite(f == 1, div(sq, 2), sq))


def step(r, plant=False): return step_p(r * r, plant)


def ticks(lg):
    ls = lg * C
    return div(ls - A, 2 ** 128), div(ls + B, 2 ** 128)


def choose(lo, hi, p_hi, sp, plant=False):  # p_hi = getSqrtRatioAtTick(tickHi), read only when lo != hi
    return ite(lo == hi, lo, ite((p_hi > sp) if plant else (p_hi <= sp), hi, lo))


def log2_of(sp):                           # Python integers
    ratio = sp * 2 ** 32
    m = msb(ratio)
    r, S = norm(ratio, m), 0
    for b in BITS:
        f, r = step(r)
        S += f * 2 ** b
    return (m - 128) * 2 ** 64 + S


def get_tick(sp, ratio_at):                # Python integers; ratio_at(t) is getSqrtRatioAtTick, None when null
    if sp < MIN_SR or sp >= MAX_SR: return None
    lo, hi = ticks(log2_of(sp))
    if lo == hi: return lo
    p = ratio_at(hi)
    return None if p is None else choose(lo, hi, p, sp)


# ---- the proofs ----
def rng(r): return And(r >= R_LO, r < R_HI)


def m6_1():
    ok = True
    x = Int('x')
    for k in range(K_LO, K_HI + 1):
        ok &= prove(f'M6-1 msb = {k} on [2^{k}, 2^{k + 1})', Implies(And(x >= 2 ** k, x < 2 ** (k + 1)), msb(x) == k))
        ok &= prove(f'M6-1 msb >= {k} on [2^{k}, 2^192)', Implies(And(x >= 2 ** k, x < 2 ** 192), msb(x) >= k))
    return ok


def m6_2():
    ok = True
    x, y = Ints('x y')
    for k in range(K_LO, K_HI + 1):
        ok &= prove(f'M6-2 normalisation at k = {k}: monotone, into [2^127, 2^128)',
                    Implies(And(x >= 2 ** k, x <= y, y < 2 ** (k + 1)),
                            And(norm(x, k) <= norm(y, k), rng(norm(x, k)), rng(norm(y, k)))))
    return ok


def m6_3():
    ok = True
    r, s, P, Q = Ints('r s P Q')
    ok &= prove('M6-3 S1 r in [2^127, 2^128) gives 2^254 <= r*r < 2^256', Implies(rng(r), And(r * r >= 2 ** 254, r * r < 2 ** 256)))
    ok &= prove('M6-3 S2 0 <= r <= s gives r*r <= s*s', Implies(And(r >= 0, r <= s), r * r <= s * s))
    # STEPR, STEP: glue with P = r*r, Q = s*s fresh; the hypotheses are S1 and S2 instances
    s1r, s1s = Implies(rng(r), And(P >= 2 ** 254, P < 2 ** 256)), Implies(rng(s), And(Q >= 2 ** 254, Q < 2 ** 256))
    s2 = Implies(And(r >= 0, r <= s), P <= Q)
    f, nr = step_p(P); g, ns = step_p(Q)
    ok &= prove('M6-3 STEPR one step stays in range: f in {0, 1}, next r in [2^127, 2^128)',
                Implies(And(s1r, rng(r)), And(Or(f == 0, f == 1), rng(nr))))
    hyp = And(s1r, s1s, s2, rng(r), rng(s), r <= s)
    ok &= prove('M6-3 STEP hypotheses satisfiable', Not(hyp), sat)
    ok &= prove('M6-3 STEP r <= r\' gives f <= f\' and (f = f\' gives next r <= next r\')',
                Implies(hyp, And(f <= g, Implies(f == g, nr <= ns))))
    fp, nrp = step_p(P, plant=True)
    ok &= prove('M6-3 STEPR [plant: r not halved]', Implies(And(s1r, rng(r)), And(Or(fp == 0, fp == 1), rng(nrp))), sat)
    return ok


def loop_terms(tag):
    rs = [Int(f'{tag}r{i}') for i in range(len(BITS) + 1)]
    fs = [Int(f'{tag}f{i}') for i in range(len(BITS))]
    return rs, fs, sum(f * 2 ** b for f, b in zip(fs, BITS))


def loop_hyps(rs, fs):
    # STEPR instances for one chain: (f_i, r_{i+1}) = step(r_i)
    return And([Implies(rng(rs[i]), And(Or(fs[i] == 0, fs[i] == 1), rng(rs[i + 1]))) for i in range(len(fs))])


def step_hyps(rs, fs, ts, gs):
    # STEP instances between two chains
    return And([Implies(And(rng(rs[i]), rng(ts[i]), rs[i] <= ts[i]), And(fs[i] <= gs[i], Implies(fs[i] == gs[i], rs[i + 1] <= ts[i + 1])))
                for i in range(len(fs))])


def m6_4():
    ok = True
    rs, fs, S = loop_terms('a'); ts, gs, T = loop_terms('b')
    hr = loop_hyps(rs, fs)
    ok &= prove('M6-4 LOOPR the bit sum lies in [0, 2^64 - 2^50]', Implies(And(hr, rng(rs[0])), And(S >= 0, S <= 2 ** 64 - 2 ** 50)))
    hyp = And(hr, loop_hyps(ts, gs), step_hyps(rs, fs, ts, gs), rng(rs[0]), rng(ts[0]), rs[0] <= ts[0])
    ok &= prove('M6-4 LOOPM hypotheses satisfiable', Not(hyp), sat)
    ok &= prove('M6-4 LOOPM r0 <= r0\' gives bit sum <= bit sum\'', Implies(hyp, S <= T))
    return ok


def m6_5():
    ok = True
    x, y, lg, lh, S, T, r0, t0, m2 = Ints('x y lg lh S T r0 t0 m2')
    for k in range(K_LO, K_HI + 1):
        # LOGRANGE_k: msb = k (M6-1), r0 = norm in range (M6-2), LOOPR (M6-4)
        h = And(x >= 2 ** k, x < 2 ** (k + 1), rng(r0), Implies(rng(r0), And(S >= 0, S <= 2 ** 64 - 2 ** 50)),
                lg == (k - 128) * 2 ** 64 + S)
        ok &= prove(f'M6-5 LOGRANGE k = {k}', Implies(h, And(lg >= (k - 128) * 2 ** 64, lg < (k - 127) * 2 ** 64)))
    for k in range(K_LO, K_HI + 1):
        same = y < 2 ** (k + 1)
        h = And(x >= 2 ** k, x < 2 ** (k + 1), x <= y, y < 2 ** 192,
                lg == (k - 128) * 2 ** 64 + S, S >= 0, S <= 2 ** 64 - 2 ** 50,                   # LOGRANGE_k for x
                Implies(same, And(m2 == k, lh == (k - 128) * 2 ** 64 + T,                          # M6-1 for y in the same bucket
                                  r0 <= t0, rng(r0), rng(t0))),                                    # M6-2 instance
                Implies(And(rng(r0), rng(t0), r0 <= t0), S <= T),                                  # LOOPM instance
                And([Implies(And(y >= 2 ** j, y < 2 ** (j + 1)), And(m2 == j, lh >= (j - 128) * 2 ** 64))   # M6-1, LOGRANGE_j for y
                     for j in range(K_LO, K_HI + 1)]))
        ok &= prove(f'M6-5 LOG k = {k} hypotheses satisfiable', Not(h), sat)
        ok &= prove(f'M6-5 LOG k = {k}: x <= y gives log2(x) <= log2(y)', Implies(h, lg <= lh))
    return ok


def m6_6():
    ok = True
    lg, lh = Ints('lg lh')
    lo, hi = ticks(lg); lo2, hi2 = ticks(lh)
    ok &= prove('M6-6 0 <= tickHi - tickLow <= 1', And(hi - lo >= 0, hi - lo <= 1))
    ok &= prove('M6-6 tickLow and tickHi monotone in log2', Implies(lg <= lh, And(lo <= lo2, hi <= hi2)))
    return ok


def m6_7():
    ok = True
    lo, hi, lo2, hi2, sp, sq = Ints('lo hi lo2 hi2 sp sq')
    R = Function('R', IntSort(), IntSort())
    h = And(lo <= lo2, hi <= hi2, hi - lo >= 0, hi - lo <= 1, hi2 - lo2 >= 0, hi2 - lo2 <= 1, sp <= sq)
    ok &= prove('M6-7 hypotheses satisfiable', Not(And(h, lo != hi, lo2 != hi2)), sat)
    ok &= prove('M6-7 the final choice is monotone', Implies(h, choose(lo, hi, R(hi), sp) <= choose(lo2, hi2, R(hi2), sq)))
    ok &= prove('M6-7 [plant: the choice reversed]', Implies(h, choose(lo, hi, R(hi), sp, True) <= choose(lo2, hi2, R(hi2), sq, True)), sat)
    return ok


def m6_8():
    t, r = Ints('t r')
    g, Ra = Function('g', IntSort(), IntSort()), Function('Ra', IntSort(), IntSort())
    h = And(Ra(t) <= r, r < Ra(t + 1),
            Implies(Ra(t) <= r, g(Ra(t)) <= g(r)), Implies(r <= Ra(t + 1) - 1, g(r) <= g(Ra(t + 1) - 1)),   # monotone
            g(Ra(t)) == t, g(Ra(t + 1) - 1) == t)                                                         # boundaries
    return prove('M6-8 hypotheses satisfiable', Not(h), sat) & prove('M6-8 ratio(t) <= r < ratio(t + 1) gives t', Implies(h, g(r) == t))


def main():
    parts = sys.argv[1:] or ['1', '2', '3', '4', '5', '6', '7', '8']
    fns = {'1': m6_1, '2': m6_2, '3': m6_3, '4': m6_4, '5': m6_5, '6': m6_6, '7': m6_7, '8': m6_8}
    ok = True
    for p in parts: ok &= fns[p]()
    print('M6 lemma chain', 'PASS' if ok else 'FAIL', 'parts', ','.join(parts))
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
