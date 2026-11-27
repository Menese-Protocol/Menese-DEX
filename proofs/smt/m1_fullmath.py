"""M1: FullMath on exact naturals (src/math/U256.mo: mulDiv, mulDivRoundingUp, divRoundingUp).

Each function is transcribed from the Motoko line for line into Z3 terms over unbounded integers, and
proved equal to its specification: the floor or ceiling of a·b/d, or `null` exactly where v3-core
reverts. Proved for every natural product p = a·b: the code reads a and b only through their product,
so a statement for every p >= 0 holds for every pair (a, b).

Teeth: each proof is also run against a planted wrong transcription, which must give a counterexample.
A proof that cannot fail is not counted.

  python3 proofs/smt/m1_fullmath.py      (prints one line per statement; exit 1 on any failure)"""
import sys
from z3 import Int, If, And, Or, Not, Solver, unsat, sat, IntVal, set_param

MAX_U256 = IntVal(2 ** 256 - 1)
NONE = IntVal(-1)          # stands for `null` (every real result is >= 0)

p, d, x, y = Int('p'), Int('d'), Int('x'), Int('y')


# ── transcriptions of the Motoko (src/math/U256.mo) ──

def mulDiv(p, d):
    # if (d == 0) return null; let r = (a * b) / d; if (r > MAX_U256) null else ?r
    r = p / d                                       # Z3 integer division is the floor for d > 0
    return If(d == 0, NONE, If(r > MAX_U256, NONE, r))


def mulDivRoundingUp(p, d, plant=False):
    # switch (mulDiv(a, b, d)) { case null null; case (?r) if ((a*b) % d > 0) { if (r >= MAX_U256) null else ?(r+1) } else ?r }
    r = mulDiv(p, d)
    bump_guard = (r > MAX_U256) if plant else (r >= MAX_U256)    # plant: the guard off by one (`>` for `>=`), letting r + 1 reach 2^256
    return If(r == NONE, NONE, If(p % d > 0, If(bump_guard, NONE, r + 1), r))


def divRoundingUp(x, y, plant=False):
    # if (y == 0) return 0; x / y + (if (x % y > 0) 1 else 0)
    return If(y == 0, 0, x / y + If((x % y >= 0) if plant else (x % y > 0), 1, 0))   # plant: always rounds up


# ── specifications (v3-core FullMath / UnsafeMath, stated as properties, not as code) ──

def floor_spec(p, d, q):          # q = floor(p / d)
    return And(q * d <= p, p < (q + 1) * d)


def ceil_spec(p, d, c):           # c = ceil(p / d)
    return And(c * d >= p, p > (c - 1) * d)


def check(name, claim, assumptions, expect=unsat):
    s = Solver(); s.set('timeout', 120_000)
    s.add(*assumptions); s.add(Not(claim))
    r = s.check()
    ok = r == expect
    cex = s.model() if r == sat else None
    print(f'{"PASS" if ok else "FAIL"}  {name}: z3 says {r}' + (f'  counterexample {cex}' if cex is not None and expect == unsat else ''), flush=True)
    return ok


def main():
    base = [p >= 0, d >= 0, x >= 0, y >= 0]
    res = []
    q = mulDiv(p, d)
    # mulDiv: null exactly when d = 0 or the floor exceeds 2^256 - 1; otherwise the floor
    res.append(check('mulDiv is null exactly where v3-core reverts',
                     (q == NONE) == Or(d == 0, p / d > MAX_U256), base))
    res.append(check('mulDiv returns floor(a*b/d) otherwise', floor_spec(p, d, q), base + [q != NONE]))
    c = mulDivRoundingUp(p, d)
    # mulDivRoundingUp: null exactly when d = 0 or the ceiling exceeds 2^256 - 1; otherwise the ceiling
    cs = Int('cs')
    res.append(check('mulDivRoundingUp is null exactly where v3-core reverts',
                     (c == NONE) == Or(d == 0, And(ceil_spec(p, d, cs), cs > MAX_U256)), base + [Or(d == 0, ceil_spec(p, d, cs))]))
    res.append(check('mulDivRoundingUp returns ceil(a*b/d) otherwise', ceil_spec(p, d, c), base + [c != NONE]))
    res.append(check('divRoundingUp returns ceil(x/y) for y > 0, and 0 for y = 0',
                     If(y == 0, divRoundingUp(x, y) == 0, ceil_spec(x, y, divRoundingUp(x, y))), base))
    # teeth: the planted wrong transcriptions must be caught
    cp = mulDivRoundingUp(p, d, plant=True)
    res.append(check('teeth: an off-by-one overflow guard in mulDivRoundingUp is caught',
                     Or(cp == NONE, cp <= MAX_U256), base, expect=sat))
    res.append(check('teeth: a divRoundingUp that always rounds up is caught',
                     If(y == 0, divRoundingUp(x, y, plant=True) == 0, ceil_spec(x, y, divRoundingUp(x, y, plant=True))), base, expect=sat))
    bad = res.count(False)
    print(f'RESULT {"PASS" if not bad else "FAIL"}: M1 {len(res) - bad} of {len(res)} statements as expected')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
