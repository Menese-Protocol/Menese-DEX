"""M2: SqrtPriceMath.getAmount0Delta, getAmount1Delta (src/math/SqrtPriceMath.mo:79-101).
Statements, for every input the function accepts (non-null result), lo < hi or lo = hi, liquidity >= 0:
  amount0: down * hi * lo <= L*Q96*(hi-lo) <= up * hi * lo, and up - down <= 1;
  amount1: down * Q96 <= L*(hi-lo) <= up * Q96, and up - down <= 1;
  each is monotone in liquidity (L1 <= L2 gives a result no smaller), for both roundings."""
import sys
from z3 import Ints, If, And, Or, Not, Implies, Solver, unsat, sat
from m1_muldiv import mulDiv, mulDivRoundingUp, divRoundingUp, prove
Q96 = 2 ** 96


def amount0(a, b, L, up, plant=False):
    lo, hi = If(a > b, b, a), If(a > b, a, b)
    n1, n2 = L * Q96, hi - lo
    if up:
        s, v = mulDivRoundingUp(n1, n2, hi)
        return And(lo != 0, s), (divRoundingUp(v, lo) if not plant else v / lo)
    s, v = mulDiv(n1, n2, hi)
    return And(lo != 0, s), v / lo


def amount1(a, b, L, up):
    lo, hi = If(a > b, b, a), If(a > b, a, b)
    return mulDivRoundingUp(L, hi - lo, Q96) if up else mulDiv(L, hi - lo, Q96)


def main():
    a, b, L, L2 = Ints('a b L L2')
    nat = And(a >= 0, b >= 0, L >= 0, L2 >= 0)
    lo, hi = If(a > b, b, a), If(a > b, a, b)
    ok = True
    su, u = amount0(a, b, L, True); sd, d = amount0(a, b, L, False)
    ok &= prove('M2 amount0 rounded down <= exact', Implies(And(nat, sd), d * hi * lo <= L * Q96 * (hi - lo)))
    ok &= prove('M2 amount0 exact <= rounded up', Implies(And(nat, su), L * Q96 * (hi - lo) <= u * hi * lo))
    ok &= prove('M2 amount0 up - down <= 1', Implies(And(nat, su, sd), u - d <= 1))
    sp, p = amount0(a, b, L, True, plant=True)
    ok &= prove('M2 amount0 exact <= rounded up [plant: last division rounds down]', Implies(And(nat, sp), L * Q96 * (hi - lo) <= p * hi * lo), sat)
    su1, u1 = amount1(a, b, L, True); sd1, d1 = amount1(a, b, L, False)
    ok &= prove('M2 amount1 rounded down <= exact <= rounded up', Implies(And(nat, su1, sd1), And(d1 * Q96 <= L * (hi - lo), L * (hi - lo) <= u1 * Q96)))
    ok &= prove('M2 amount1 up - down <= 1', Implies(And(nat, su1, sd1), u1 - d1 <= 1))
    for up in (True, False):
        s1, v1 = amount0(a, b, L, up); s2, v2 = amount0(a, b, L2, up)
        ok &= prove(f'M2 amount0 monotone in liquidity (round {"up" if up else "down"})', Implies(And(nat, s1, s2, L <= L2), v1 <= v2))
        s1, v1 = amount1(a, b, L, up); s2, v2 = amount1(a, b, L2, up)
        ok &= prove(f'M2 amount1 monotone in liquidity (round {"up" if up else "down"})', Implies(And(nat, s1, s2, L <= L2), v1 <= v2))
    # width: [c, e] contains [a, b] (a <= b), same liquidity, gives a result no smaller
    c, e2 = Ints('c e2')
    wide = And(nat, c >= 0, e2 >= 0, a <= b, c <= a, b <= e2)
    for up in (True, False):
        s1, v1 = amount0(a, b, L, up); s2, v2 = amount0(c, e2, L, up)
        ok &= prove(f'M2 amount0 monotone in the interval width (round {"up" if up else "down"})', Implies(And(wide, s1, s2), v1 <= v2))
        s1, v1 = amount1(a, b, L, up); s2, v2 = amount1(c, e2, L, up)
        ok &= prove(f'M2 amount1 monotone in the interval width (round {"up" if up else "down"})', Implies(And(wide, s1, s2), v1 <= v2))
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
