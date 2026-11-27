"""M4 (SwapMath.computeSwapStep, exact input) and the M2 width-monotonicity of amount0 rounded up, proved as a
chain of small lemmas instead of one formula (m34_swap_step.py and m2_amount_delta.py leave them "unknown"
within 600 s).

The chain, for exact input. sp is the current price, tgt the target, `less` the input after the fee,
n = getNextSqrtPriceFromInput(sp, L, less), and F(x) the input the step charges to move from sp to x, rounded up
(amount0(x, sp, L, up) when zeroForOne, amount1(sp, x, L, up) otherwise).
  T0  amount0 rounded up is tight: (u - 1) * hi * lo < L*Q96*(hi - lo). In three steps: T0a for the inner
      mulDivRoundingUp, T0b for the outer divRoundingUp, T0c combining them (fresh integers).
  T1  amount1 rounded up is tight: (u - 1) * Q96 < L*(hi - lo).
  E0, E1  the exact amount is at most the rounded-up one (as proved in M2, restated here on the same terms).
  B0  zeroForOne, from M3's inequality n*(K + a*sp) >= K*sp and T0 at (n, sp): u <= a (fresh integers).
  B1  oneForZero, from M3's (n - sp)*L <= a*Q96 and T1: u <= a.
  W0  amount0 rounded up does not grow as the lower price rises: from E0 at x1 and T0 at x2, for
      0 < x1 <= x2 <= sp, F(x1) >= F(x2) (fresh integers). This is the M2 width statement for amount0 rounded up
      with the upper price fixed. With the lower price fixed it is W0b.
  W1  amount1 rounded up does not shrink as the upper price rises (sp <= x1 <= x2 gives F(x1) <= F(x2)).
  G4a, G4b  the step itself: F uninterpreted. The glue assumes only the lemmas' conclusions instantiated on the
      step's own values (M3 at less, B0/B1 at less, W0/W1 at nxt and tgt), each together with its preconditions.
      It proves amountIn + feeAmount <= amountRemaining and that the next price lies between the current price
      and the target. One case per fee tier, so each case is linear.
Each glue hypothesis is a lemma proved above (or M3, proved in m34_swap_step.py and re-proved here), applied
to values that satisfy its preconditions. The glue states those preconditions, so Z3 checks them too.
The m3 instance carries P0's n > 0 for zeroForOne. Instantiation map: B0 at (K = L*Q96, sp, n = nin, a = amt,
u = F(nin)) with T0 at (lo = nin, hi = sp), since nin <= sp. W0 at (x1 = nin, x2 = tgt). W1 at (x1 = tgt, x2 = nin).
Plant: the glue with the fee not taken (n computed from the whole amountRemaining) must give sat for G4a.
usage: python3 proofs/smt/m4_lemmas.py"""
import sys
from z3 import Ints, Int, Bool, Function, IntSort, If, And, Or, Not, Implies, sat, unsat
from m1_muldiv import mulDiv, mulDivRoundingUp, divRoundingUp, prove
from m2_amount_delta import amount0, amount1
from m34_swap_step import next_from_input, Q96, MIN_SR, MAX_SR

T256 = 2 ** 256


def transcription_lemmas():
    ok = True
    a, b, L = Ints('a b L')
    nat = And(a >= 0, b >= 0, L >= 0)
    lo, hi = If(a > b, b, a), If(a > b, a, b)
    X = L * Q96 * (hi - lo)
    # T0a: the inner mulDivRoundingUp(L*Q96, hi - lo, hi) is tight
    sv, v = mulDivRoundingUp(L * Q96, hi - lo, hi)
    ok &= prove('T0a inner ceiling tight: (v - 1) * hi < L*Q96*(hi - lo)', Implies(And(nat, lo > 0, sv), (v - 1) * hi < X))
    # T0b: the outer divRoundingUp(v, lo) is tight
    vv, lo_ = Ints('vv lo_')
    ok &= prove('T0b outer ceiling tight: (divRoundingUp(v, lo) - 1) * lo < v', Implies(And(vv >= 0, lo_ > 0), (divRoundingUp(vv, lo_) - 1) * lo_ < vv))
    # T0c: combining the two (fresh integers)
    u, v2, h, l2, x = Ints('u v2 h l2 x')
    ok &= prove('T0c (v - 1)*h < x and (u - 1)*l < v give (u - 1)*h*l < x',
                Implies(And(h > 0, l2 > 0, (v2 - 1) * h < x, (u - 1) * l2 < v2), (u - 1) * h * l2 < x))
    # T0 on the transcription, from T0a and T0b (u is divRoundingUp of the inner value): stated for the record
    su, uu = amount0(a, b, L, True)
    ok &= prove('T0 link: amount0 up is divRoundingUp(inner, lo)', Implies(And(nat, su), uu == divRoundingUp(v, lo)))
    ok &= prove('T0 link: amount0 up some implies the inner value some', Implies(And(nat, su), sv))
    ok &= prove('T0 link: the inner value is >= 0', Implies(And(nat, lo > 0, sv), v >= 0))
    # T1: amount1 rounded up is tight
    s1, u1 = amount1(a, b, L, True)
    ok &= prove('T1 amount1 up tight: (u - 1) * Q96 < L*(hi - lo)', Implies(And(nat, s1), (u1 - 1) * Q96 < L * (hi - lo)))
    # E0, E1 (M2's statements, on the same terms)
    ok &= prove('E0 amount0 exact <= rounded up', Implies(And(nat, su), X <= uu * hi * lo))
    ok &= prove('E1 amount1 exact <= rounded up', Implies(And(nat, s1), L * (hi - lo) <= u1 * Q96))
    # N: the glue's F >= 0 where it is some
    ok &= prove('N amount0 up >= 0 and amount1 up >= 0', Implies(nat, And(Implies(su, uu >= 0), Implies(s1, u1 >= 0))))
    return ok


def abstract_lemmas():
    ok = True
    K, sp, n, a, u, Lq = Ints('K sp n a u Lq')
    # P0: M3's inequality gives a positive next price (B0 and W0 need n > 0)
    ok &= prove('P0 n*(K + a*sp) >= K*sp with K, sp > 0 and a >= 0 gives n > 0',
                Implies(And(K > 0, sp > 0, a >= 0, n * (K + a * sp) >= K * sp), n > 0))
    # B0: zeroForOne. M3: n*(K + a*sp) >= K*sp, n <= sp; T0 at (lo=n, hi=sp): (u - 1)*sp*n < K*(sp - n)
    ok &= prove('B0 zeroForOne: the step charges at most the input offered',
                Implies(And(K > 0, sp > 0, n > 0, n <= sp, a >= 0, n * (K + a * sp) >= K * sp, (u - 1) * sp * n < K * (sp - n)), u <= a))
    # B1: oneForZero. M3: (n - sp)*L <= a*Q96, n >= sp; T1: (u - 1)*Q96 < L*(n - sp)
    ok &= prove('B1 oneForZero: the step charges at most the input offered',
                Implies(And(Lq > 0, n >= sp, a >= 0, (n - sp) * Lq <= a * Q96, (u - 1) * Q96 < Lq * (n - sp)), u <= a))
    # W0: amount0 up, upper price sp fixed, lower price x1 <= x2: E0 at x1, T0 at x2
    x1, x2, u_1, u_2 = Ints('x1 x2 u_1 u_2')
    ok &= prove('W0 amount0 up does not grow as the lower price rises',
                Implies(And(K > 0, x1 > 0, x1 <= x2, x2 <= sp, K * (sp - x1) <= u_1 * sp * x1, (u_2 - 1) * sp * x2 < K * (sp - x2)), u_1 >= u_2))
    # W0b: lower price lo fixed, upper price y1 <= y2 (the other half of the M2 width statement): T0 at y1, E0 at y2
    y1, y2, lo = Ints('y1 y2 lo')
    ok &= prove('W0b amount0 up does not shrink as the upper price rises',
                Implies(And(K > 0, lo > 0, lo <= y1, y1 <= y2, (u_1 - 1) * y1 * lo < K * (y1 - lo), K * (y2 - lo) <= u_2 * y2 * lo), u_2 >= u_1))
    # W1: amount1 up, lower price sp fixed, upper price x1 <= x2: E1 at x2, T1 at x1
    ok &= prove('W1 amount1 up does not shrink as the upper price rises',
                Implies(And(Lq >= 0, sp <= x1, x1 <= x2, (u_1 - 1) * Q96 < Lq * (x1 - sp), Lq * (x2 - sp) <= u_2 * Q96), u_2 >= u_1))
    return ok


def step(rem, fee, tgt, Fx, nin_of, plant=False):
    """computeSwapStep, exact input (src/math/SwapMath.mo), as terms: Fx(x) the input to move from sp to x
    rounded up, nin_of(a) the next price from input a. The glue uses Fx uninterpreted; vectors.py uses the
    transcribed amount and next-price functions and compares with test/py/v3ref.py."""
    comp = 1_000_000 - fee
    sl, less = mulDiv(rem, comp, 1_000_000)
    amt = rem if plant else less
    inmax = Fx(tgt)
    nin = nin_of(amt)
    nxt = If(amt >= inmax, tgt, nin)
    hit = nxt == tgt
    ain = If(hit, inmax, Fx(nxt))
    fs, fup = mulDivRoundingUp(ain, fee, comp)
    feeamt = If(Not(hit), (rem - ain) % T256, fup)
    return {'sl': sl, 'less': less, 'amt': amt, 'inmax': inmax, 'nin': nin, 'nxt': nxt, 'hit': hit, 'ain': ain, 'fs': fs, 'feeamt': feeamt}


def glue(plant=False):
    """G4a and G4b, per direction and fee tier. F is the step's input function from sp (uninterpreted)."""
    ok = True
    sp, tgt, L, rem, nin = Ints('sp tgt L rem nin')
    F = Function('F', IntSort(), IntSort())
    dom = And(sp >= MIN_SR, sp < MAX_SR, tgt >= MIN_SR, tgt < MAX_SR, L > 0, L < 2 ** 128, rem >= 0, rem < 2 ** 255)
    K = L * Q96
    for zz in (True, False):
        for fee in (500, 3000, 10000):
            st = step(rem, fee, tgt, F, lambda _a: nin, plant)
            sl, amt, inmax, nxt, hit, ain, fs, feeamt = (st[k] for k in ('sl', 'amt', 'inmax', 'nxt', 'hit', 'ain', 'fs', 'feeamt'))
            direction = sp >= tgt if zz else sp < tgt
            sfn = Bool('sfn'); sft = Bool('sft'); sn = Bool('sn')   # F(nin) some, F(tgt) some, next price some
            allsome = And(sl, sft, Or(amt >= inmax, sn), Or(hit, sfn), Or(Not(hit), fs))
            # lemma instances, each with its preconditions
            m3 = Implies(And(dom, sn, amt >= 0, amt < 2 ** 255),
                         And(nin <= sp, nin * (K + amt * sp) >= K * sp, nin > 0) if zz else And(nin >= sp, (nin - sp) * L <= amt * Q96))
            # B0/B1 at amt (from M3, T0/T1 at nin): F(nin) <= amt when F(nin) is some
            bstep = Implies(And(dom, sn, sfn, amt >= 0, amt < 2 ** 255), F(nin) <= amt)
            # W0/W1 at (nin, tgt) on the side the price moves
            if zz:
                w = Implies(And(dom, sfn, sft, nin > 0, nin <= tgt, tgt <= sp), F(nin) >= F(tgt))
            else:
                w = Implies(And(dom, sfn, sft, sp <= tgt, tgt <= nin), F(nin) >= F(tgt))
            # F(tgt) is some and equals F(nin) when nin = tgt (F is a function), F >= 0 where some
            nonneg = And(Implies(sfn, F(nin) >= 0), Implies(sft, F(tgt) >= 0))    # lemma N
            same = Implies(nin == tgt, sfn == sft)                                   # F and its some flag are functions of x
            hyp = And(dom, direction, allsome, m3, bstep, w, nonneg, same)
            if not plant:
                ok &= prove(f'G4 {"zeroForOne" if zz else "oneForZero"} fee {fee}: the hypotheses are consistent (not vacuous)', Not(hyp), sat)
            tag = f'{"zeroForOne" if zz else "oneForZero"} fee {fee}' + (' [plant: fee not taken]' if plant else '')
            ok &= prove(f'G4a {tag}: amountIn + feeAmount <= amountRemaining', Implies(hyp, ain + feeamt <= rem), sat if plant else unsat)
            if not plant:
                between = And(tgt <= nxt, nxt <= sp) if zz else And(sp <= nxt, nxt <= tgt)
                ok &= prove(f'G4b {tag}: the next price lies between the current price and the target', Implies(hyp, between))
    return ok


def m2_width():
    """M2's open item: amount0 rounded up is monotone in the interval width. [a, b] inside [c, e] (c <= a <= b <= e)
    gives amount0(a, b) <= amount0(c, e), through the middle interval [c, b]: W0 (lower price c <= a, upper b),
    then W0b (lower c, upper b <= e). S: the middle amount is some when the wide one is."""
    ok = True
    a, b, c, e, L = Ints('a b c e L')
    pre = And(L >= 0, c > 0, c <= a, a <= b, b <= e)
    s_ab, v_ab = amount0(a, b, L, True); s_cb, v_cb = amount0(c, b, L, True); s_ce, v_ce = amount0(c, e, L, True)
    ok &= prove('S the middle interval [c, b] is some when [c, e] is', Implies(And(pre, s_ce), s_cb))
    u1, um, u2 = Ints('u1 um u2')
    w0 = Implies(And(c <= a, a <= b, s_ab, s_cb), um >= u1)        # W0 at (x1 = c, x2 = a), upper price b
    w0b = Implies(And(c <= b, b <= e, s_cb, s_ce), u2 >= um)       # W0b at (lo = c, y1 = b, y2 = e)
    ok &= prove('M2W amount0 rounded up, monotone in the interval width (glue over W0, W0b, S)',
                Implies(And(pre, s_ab, s_ce, Implies(s_ce, s_cb), w0, w0b), u2 >= u1))
    return ok


def main():
    ok = transcription_lemmas()
    ok &= m2_width()
    ok &= abstract_lemmas()
    ok &= glue()
    ok &= glue(plant=True)
    print('M4 lemma chain', 'PASS' if ok else 'FAIL')
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
