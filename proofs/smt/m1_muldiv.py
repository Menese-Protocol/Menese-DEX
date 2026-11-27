"""M1: U256.mulDiv, mulDivRoundingUp, divRoundingUp (src/math/U256.mo:23-46).
Statements, over all naturals:
  mulDiv(a, b, d) is null exactly when d = 0 or floor(a*b/d) > MAX_U256, else r with r*d <= a*b < (r+1)*d.
  mulDivRoundingUp(a, b, d) is null exactly when d = 0 or ceil(a*b/d) > MAX_U256, else r with
    (r-1)*d < a*b <= r*d.
  divRoundingUp(x, y) = 0 when y = 0, else r with (r-1)*y < x <= r*y."""
from z3 import Ints, If, And, Or, Not, Solver, unsat, sat
MAX_U256 = 2 ** 256 - 1


# transcription: (some, value); some = False is null
def mulDiv(a, b, d):
    r = (a * b) / d
    return And(d != 0, r <= MAX_U256), r


def mulDivRoundingUp(a, b, d, plant=False):
    some, r = mulDiv(a, b, d)
    rem = (a * b) % d
    up = If(rem > 0, r + 1, r) if not plant else r          # plant: never round up
    return And(some, Or(rem == 0, r < MAX_U256)), up


def divRoundingUp(x, y):
    return If(y == 0, 0, x / y + If(x % y > 0, 1, 0))


def prove(name, claim, expect=unsat):
    s = Solver(); s.set('timeout', 600_000)
    s.add(Not(claim))
    r = s.check()
    ok = r == expect
    print(f'{"PASS" if ok else "FAIL"} {name}: {r} (expected {expect})', flush=True)
    return ok


def main():
    a, b, d, x, y = Ints('a b d x y')
    nat = And(a >= 0, b >= 0, d >= 0, x >= 0, y >= 0)
    ok = True
    some, r = mulDiv(a, b, d)
    exact_null = Or(d == 0, And(d > 0, (a * b) / d > MAX_U256))
    ok &= prove('M1 mulDiv null exactly when d = 0 or the floor needs more than 256 bits', Implies_(nat, some == Not(exact_null)))
    ok &= prove('M1 mulDiv = floor(a*b/d)', Implies_(And(nat, some), And(r * d <= a * b, a * b < (r + 1) * d)))
    for plant in (False, True):
        s2, u = mulDivRoundingUp(a, b, d, plant)
        stmt = Implies_(And(nat, s2), And((u - 1) * d < a * b, a * b <= u * d))
        ok &= prove(f'M1 mulDivRoundingUp = ceil(a*b/d){" [plant: no rounding up]" if plant else ""}', stmt, sat if plant else unsat)
    s2, u = mulDivRoundingUp(a, b, d)
    ceil_big = And(d > 0, (a * b + d - 1) / d > MAX_U256)
    ok &= prove('M1 mulDivRoundingUp null exactly when d = 0 or the ceiling needs more than 256 bits', Implies_(nat, s2 == Not(Or(d == 0, ceil_big))))
    v = divRoundingUp(x, y)
    ok &= prove('M1 divRoundingUp = ceil(x/y), 0 when y = 0', Implies_(nat, If(y == 0, v == 0, And((v - 1) * y < x, x <= v * y))))
    return ok


def Implies_(p, q):
    from z3 import Implies
    return Implies(p, q)


if __name__ == '__main__':
    import sys
    sys.exit(0 if main() else 1)
