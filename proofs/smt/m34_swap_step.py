"""M3 and M4: SqrtPriceMath.getNextSqrtPriceFromInput / FromOutput (src/math/SqrtPriceMath.mo:12-77) and
SwapMath.computeSwapStep (src/math/SwapMath.mo). A value is (some, v); some = False is the Motoko null.
Domain (the inputs the pool can give them): MIN_SQRT_RATIO <= prices < MAX_SQRT_RATIO, 0 < liquidity < 2^128,
amounts < 2^255, fee in {500, 3000, 10000}.
  M3  input: zeroForOne, the new price is <= the current one and at least the exact rational price
           L*Q96*sp / (L*Q96 + amount*sp) (the pool keeps at least what the exact math says);
           one-for-zero, the new price is >= the current one and at most sp + amount*Q96/L.
  M4  exact input: amountIn + feeAmount <= amountRemaining; the next price lies between the current price
      and the target (inclusive)."""
import sys
from z3 import Ints, Int, Bool, If, And, Or, Not, Implies, Solver, unsat, sat
from m1_muldiv import mulDiv, mulDivRoundingUp, divRoundingUp, prove
from m2_amount_delta import amount0, amount1

Q96 = 2 ** 96
MAX256, T256 = 2 ** 256 - 1, 2 ** 256
MAX160, T160 = 2 ** 160 - 1, 2 ** 160
MIN_SR, MAX_SR = 4295128739, 1461446703485210103287273052203988822378723970342


def next0_add(sp, L, amt):
    n1 = L * Q96; full = amt * sp
    no_ovf = full <= MAX256
    product = full % T256
    den = n1 + product
    s1, v1 = mulDivRoundingUp(n1, sp, den)
    fast = And(no_ovf, den <= MAX256)
    d = n1 / sp + amt
    slow_some = d <= MAX256
    v2 = divRoundingUp(n1, d)
    some = If(amt == 0, True, If(fast, s1, slow_some))
    val = If(amt == 0, sp, If(fast, v1 % T160, v2 % T160))
    return some, val


def next1_add(sp, L, amt):
    small = amt <= MAX160
    sq, q = mulDiv(amt, Q96, L)
    quotient = If(small, (amt * Q96) / L, q)
    qsome = If(small, L != 0, sq)
    s = sp + quotient
    return And(qsome, s <= MAX256, s <= MAX160), s


def next_from_input(sp, L, amt, z):
    s0, v0 = next0_add(sp, L, amt); s1, v1 = next1_add(sp, L, amt)
    return And(sp != 0, L != 0, If(z, s0, s1)), If(z, v0, v1)


def main():
    sp, L, amt, tgt, rem, fee = Ints('sp L amt tgt rem fee')
    z = Bool('z')
    dom = And(sp >= MIN_SR, sp < MAX_SR, L > 0, L < 2 ** 128, amt >= 0, amt < 2 ** 255)
    ok = True
    s, n = next_from_input(sp, L, amt, z)
    ok &= prove('M3 input, zero for one: the price falls, not below the exact rational price',
                Implies(And(dom, z, s), And(n <= sp, n * (L * Q96 + amt * sp) >= L * Q96 * sp)))
    ok &= prove('M3 input, one for zero: the price rises, not above sp + amount*Q96/L',
                Implies(And(dom, Not(z), s), And(n >= sp, (n - sp) * L <= amt * Q96)))
    # M4, exact input
    feeok = Or(fee == 500, fee == 3000, fee == 10000)
    dom4 = And(sp >= MIN_SR, sp < MAX_SR, tgt >= MIN_SR, tgt < MAX_SR, L > 0, L < 2 ** 128, rem >= 0, rem < 2 ** 255, feeok)
    zz = sp >= tgt
    comp = 1_000_000 - fee
    sl, less = mulDiv(rem, comp, 1_000_000)
    s0, in0 = amount0(tgt, sp, L, True); s1, in1 = amount1(sp, tgt, L, True)
    smax, inmax = If(zz, s0, s1), If(zz, in0, in1)
    sn, nxt_in = next_from_input(sp, L, less, zz)
    nxt = If(less >= inmax, tgt, nxt_in)
    snext = If(less >= inmax, True, sn)
    hit = nxt == tgt
    a0s, a0 = amount0(nxt, sp, L, True); a1s, a1 = amount1(sp, nxt, L, True)
    ain = If(hit, inmax, If(zz, a0, a1))
    ains = If(hit, True, If(zz, a0s, a1s))
    fs, fup = mulDivRoundingUp(ain, fee, comp)
    feeamt = If(Not(hit), (rem - ain) % T256, fup)
    fsome = If(Not(hit), True, fs)
    allsome = And(sl, smax, snext, ains, fsome)
    ok &= prove('M4 exact input: amountIn + feeAmount <= amountRemaining', Implies(And(dom4, allsome), ain + feeamt <= rem))
    ok &= prove('M4 exact input: the next price lies between the current price and the target',
                Implies(And(dom4, allsome), If(zz, And(tgt <= nxt, nxt <= sp), And(sp <= nxt, nxt <= tgt))))
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
