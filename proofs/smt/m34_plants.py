"""Plants for M3 and M4 (m34_swap_step.py): each breaks the transcription the way a real slip would, and
Z3 must find a counterexample (sat)."""
import sys
from z3 import Ints, Bool, If, And, Or, Not, Implies, sat
import m34_swap_step as M
from m1_muldiv import prove, mulDiv


def main():
    sp, L, amt = Ints('sp L amt')
    z = Bool('z')
    dom = And(sp >= M.MIN_SR, sp < M.MAX_SR, L > 0, L < 2 ** 128, amt >= 0, amt < 2 ** 255)
    ok = True
    # plant 1: one-for-zero price step rounds the quotient up (amount*Q96/L + 1): the price may overshoot
    small = amt <= M.MAX160
    q = If(small, (amt * M.Q96) / L + 1, (amt * M.Q96) / L + 1)
    n = sp + q
    ok &= prove('M3 plant: one-for-zero quotient rounded up overshoots sp + amount*Q96/L',
                Implies(And(dom, n <= M.MAX160), (n - sp) * L <= amt * M.Q96), sat)
    # plant 2: zero-for-one price rounded down instead of up (mulDiv in place of mulDivRoundingUp)
    n1 = L * M.Q96; den = n1 + amt * sp
    s2, v2 = mulDiv(n1, sp, den)
    ok &= prove('M3 plant: zero-for-one price rounded down falls below the exact rational price',
                Implies(And(dom, s2, amt > 0, den <= M.MAX256), v2 * (L * M.Q96 + amt * sp) >= L * M.Q96 * sp), sat)
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
