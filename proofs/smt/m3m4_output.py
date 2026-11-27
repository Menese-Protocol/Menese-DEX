"""M3 for an output and M4 for exact output.
SqrtPriceMath.getNextSqrtPriceFromOutput (src/math/SqrtPriceMath.mo:12-69) and the exact-output branch of
SwapMath.computeSwapStep (src/math/SwapMath.mo). A value is (some, v); some = False is the Motoko null.
Domain as in m34_swap_step.py: MIN_SQRT_RATIO <= prices < MAX_SQRT_RATIO, 0 < liquidity < 2^128, amounts < 2^255.
  M3o  output, zeroForOne (token1 out): the price falls at least as far as the exact price sp - x*Q96/L:
       n <= sp and (sp - n)*L >= x*Q96.
       output, oneForZero (token0 out): the price rises at least as far as the exact price L*Q96*sp/(L*Q96 - x*sp):
       n >= sp and n*(L*Q96 - x*sp) >= L*Q96*sp (and x*sp < L*Q96 whenever the result is some).
  M4o  exact output: amountOut <= the amount wanted (the statement).
  M4o' exact output: the next price lies between the current price and the target. This is not in the
       table in. It is proved as a chain: the tight ceiling of the quotient or of mulDivRoundingUp, M2's
       rounded-down bound at the target, and a step on fresh integers.
Plants: the token1-out quotient rounded down (must break M3o zeroForOne); the cap on amountOut removed (must
break M4o).   usage: python3 proofs/smt/m3m4_output.py"""
import sys
from z3 import Ints, Bool, Function, IntSort, If, And, Or, Not, Implies, sat, unsat
from m1_muldiv import mulDiv, mulDivRoundingUp, divRoundingUp, prove
from m2_amount_delta import amount0, amount1
from m34_swap_step import Q96, MIN_SR, MAX_SR

MAX256, T256 = 2 ** 256 - 1, 2 ** 256
MAX160, T160 = 2 ** 160 - 1, 2 ** 160


def next1_remove(sp, L, amt, plant=False):
    """getNextSqrtPriceFromAmount1RoundingDown(sp, L, amt, add = false)"""
    small = amt <= MAX160
    sq, q = mulDivRoundingUp(amt, Q96, L)
    quotient = If(small, ((amt * Q96) / L) if plant else divRoundingUp(amt * Q96, L), q)
    qsome = If(small, True, sq)
    return And(qsome, sp > quotient), (sp - quotient) % T160, quotient


def next0_remove(sp, L, amt):
    """getNextSqrtPriceFromAmount0RoundingUp(sp, L, amt, add = false)"""
    n1 = L * Q96; full = amt * sp
    no_ovf = full <= MAX256
    product = full % T256
    den = n1 - product
    s, v = mulDivRoundingUp(n1, sp, den)
    some = If(amt == 0, True, And(no_ovf, n1 > product, s, v <= MAX160))
    return some, If(amt == 0, sp, v)


def next_from_output(sp, L, amt, z, plant=False):
    s1, v1, _ = next1_remove(sp, L, amt, plant); s0, v0 = next0_remove(sp, L, amt)
    return And(sp != 0, L != 0, If(z, s1, s0)), If(z, v1, v0)


def step_out(rem, fee, tgt, Gx, nout_of, plant=False):
    """computeSwapStep, exact output (amountRemaining = rem < 0), as terms. Gx(x) is the output for the move
    from sp to x, rounded down; nout_of(w) is the next price from output w."""
    want = (-rem) % T256
    outmax = Gx(tgt)
    nout = nout_of(want)
    nxt = If(want >= outmax, tgt, nout)
    hit = nxt == tgt
    aout = If(hit, outmax, Gx(nxt))
    final = aout if plant else If(aout > want, want, aout)
    return {'want': want, 'outmax': outmax, 'nout': nout, 'nxt': nxt, 'hit': hit, 'aout': final}


def m3_output():
    ok = True
    sp, L, x = Ints('sp L x')
    dom = And(sp >= MIN_SR, sp < MAX_SR, L > 0, L < 2 ** 128, x >= 0, x < 2 ** 255)
    s, n = next_from_output(sp, L, x, True)
    ok &= prove('M3o output, zeroForOne: the price falls at least as far as the exact price',
                Implies(And(dom, s), And(n <= sp, (sp - n) * L >= x * Q96)))
    s, n = next_from_output(sp, L, x, False)
    ok &= prove('M3o output, oneForZero: some implies x*sp < L*Q96',
                Implies(And(dom, s), x * sp < L * Q96))
    ok &= prove('M3o output, oneForZero: the price rises at least as far as the exact price',
                Implies(And(dom, s), And(n >= sp, n * (L * Q96 - x * sp) >= L * Q96 * sp)))
    s, n = next_from_output(sp, L, x, True, plant=True)
    ok &= prove('M3o output, zeroForOne [plant: quotient rounded down]', Implies(And(dom, s), And(n <= sp, (sp - n) * L >= x * Q96)), sat)
    return ok


def tight_lemmas():
    """The tight ceilings the M4o' chain uses, on the transcribed terms."""
    ok = True
    sp, L, w = Ints('sp L w')
    dom = And(sp >= MIN_SR, sp < MAX_SR, L > 0, L < 2 ** 128, w >= 0, w < 2 ** 255)
    s1, _, q = next1_remove(sp, L, w)
    ok &= prove('Tq quotient (token1 out) tight: (q - 1)*L < w*Q96', Implies(And(dom, s1), (q - 1) * L < w * Q96))
    _, v1, _ = next1_remove(sp, L, w)
    ok &= prove('R1 the token1-out next price is sp - quotient', Implies(And(dom, s1), v1 == sp - q))
    s0, v0 = next0_remove(sp, L, w)
    ok &= prove('Tn next price (token0 out) tight: (n - 1)*(L*Q96 - w*sp) < L*Q96*sp',
                Implies(And(dom, s0, w > 0), (v0 - 1) * (L * Q96 - w * sp) < L * Q96 * sp))
    a, b = Ints('a b')
    nat = And(a >= 0, b >= 0, L >= 0)
    lo, hi = If(a > b, b, a), If(a > b, a, b)
    sd1, d1 = amount1(a, b, L, False); sd0, d0 = amount0(a, b, L, False)
    ok &= prove('D1 amount1 rounded down <= exact', Implies(And(nat, sd1), d1 * Q96 <= L * (hi - lo)))
    ok &= prove('D0 amount0 rounded down <= exact', Implies(And(nat, sd0), d0 * hi * lo <= L * Q96 * (hi - lo)))
    return ok


def abstract_lemmas():
    ok = True
    q, Lq, w, o, D, K, sp, t, n = Ints('q Lq w o D K sp t n')
    # O1, zeroForOne: (q-1)*L < w*Q96 (Tq), w <= o - 1, o*Q96 <= L*D (D1 at the target, D = sp - tgt): q <= D
    ok &= prove('O1 zeroForOne: the quotient is at most the distance to the target',
                Implies(And(Lq > 0, (q - 1) * Lq < w * Q96, w <= o - 1, o * Q96 <= Lq * D), q <= D))
    # O0, oneForZero: (n-1)*(K - w*sp) < K*sp (Tn), K - w*sp > 0, (w+1)*sp*t <= K*(t - sp) (D0 at the target): n <= t
    ok &= prove('O0 oneForZero: the next price is at most the target',
                Implies(And(K > 0, sp > 0, t >= sp, w >= 0, K - w * sp > 0, (n - 1) * (K - w * sp) < K * sp, o >= w + 1, o * sp * t <= K * (t - sp)), n <= t))
    return ok


def glue(plant=False):
    ok = True
    sp, tgt, L, rem, nout, q = Ints('sp tgt L rem nout q')
    G = Function('G', IntSort(), IntSort())
    dom = And(sp >= MIN_SR, sp < MAX_SR, tgt >= MIN_SR, tgt < MAX_SR, L > 0, L < 2 ** 128, rem < 0, rem > -(2 ** 255))
    K = L * Q96
    for zz in (True, False):
        st = step_out(rem, 3000, tgt, G, lambda _w: nout, plant)
        want, outmax, nxt, hit, aout = st['want'], st['outmax'], st['nxt'], st['hit'], st['aout']
        direction = sp >= tgt if zz else sp < tgt
        sgt, sn = Bool('sgt'), Bool('sn')       # G(tgt) some (D0/D1 apply), next price from output some
        tag = 'zeroForOne' if zz else 'oneForZero'
        ok &= prove(f'M4o {tag}: amountOut <= the amount wanted' + (' [plant: no cap]' if plant else ''),
                    Implies(And(dom, direction), aout <= want), sat if plant else unsat)
        if plant: continue
        # M4o' instances: want = -rem here (0 < -rem < 2^255); G(tgt) = o
        if zz:
            m3 = Implies(And(sn, want < outmax), And(nout <= sp, nout == sp - q))      # M3o, and nout = sp - quotient
            tq = Implies(And(sn, want < outmax), (q - 1) * L < want * Q96)              # Tq
            d = Implies(sgt, outmax * Q96 <= L * (sp - tgt))                             # D1 at (tgt, sp)
            o1 = Implies(And((q - 1) * L < want * Q96, want <= outmax - 1, outmax * Q96 <= L * (sp - tgt)), q <= sp - tgt)   # O1
            hyp = And(dom, direction, sgt, Or(want >= outmax, sn), m3, tq, d, o1)
            between = And(tgt <= nxt, nxt <= sp)
        else:
            m3 = Implies(And(sn, want < outmax), And(nout >= sp, want * sp < K))
            tn = Implies(And(sn, want < outmax, want > 0), (nout - 1) * (K - want * sp) < K * sp)   # Tn
            d = Implies(sgt, outmax * sp * tgt <= K * (tgt - sp))                          # D0 at (sp, tgt)
            o0 = Implies(And(K - want * sp > 0, (nout - 1) * (K - want * sp) < K * sp, outmax >= want + 1, outmax * sp * tgt <= K * (tgt - sp)), nout <= tgt)   # O0
            hyp = And(dom, direction, sgt, Or(want >= outmax, sn), m3, tn, d, o0)
            between = And(sp <= nxt, nxt <= tgt)
        ok &= prove(f"M4o' {tag}: the hypotheses are consistent (not vacuous)", Not(hyp), sat)
        ok &= prove(f"M4o' {tag}: the next price lies between the current price and the target", Implies(hyp, between))
    return ok


def main():
    ok = m3_output()
    ok &= tight_lemmas()
    ok &= abstract_lemmas()
    ok &= glue()
    ok &= glue(plant=True)
    print('M3 output and M4 exact output', 'PASS' if ok else 'FAIL')
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
