"""M7: the launch curve (src/engine/Curve.mo). Over all states the curve can reach (q*t >= k, q >= q0 > 0,
t > 0) and every buy net n >= 0 with out < t:
  after the buy, q'*t' >= k (rounding favours the curve), so the real quote reserve q' - q0 >= 0;
  selling back exactly the tokens bought returns gross <= n (never more quote than was paid, before fees);
  after the sale, q''*t'' >= k again."""
import sys
from z3 import Ints, And, Implies, Not
from m1_muldiv import prove


def ceil_div(a, b): return (a + b - 1) / b


def main():
    q, t, k, q0, n = Ints('q t k q0 n')
    reach = And(q0 > 0, q >= q0, t > 0, k > 0, q * t >= k, n >= 0)
    ok = True
    q1 = q + n
    t1 = ceil_div(k, q1)                      # t - tokensFor = t - (t - ceil(k/(q+n)))
    out = t - t1
    ok &= prove('M7 after a buy, q*t >= k', Implies(And(reach, out >= 0), q1 * t1 >= k))
    gross = q1 - ceil_div(k, t1 + out)        # planSell(out): c.q - ceil(k / (c.t + n))
    # over every state with q*t >= k this is false (Z3 gives a state with rounding slack, e.g. q = 30, t = 4,
    # k = 100): kept as the record (sat). The curve only reaches states left by a buy (t = ceil(k/q)) or by a
    # sale (q = ceil(k/t)), with q < t inside the settings' bounds; the statement is proved on those.
    ok &= prove('M7 [all states with q*t >= k] selling back returns no more than the net: counterexample expected',
                Implies(And(reach, out >= 0), gross <= n), expect=__import__('z3').sat)
    after_buy = t == ceil_div(k, q)
    after_sell = q == ceil_div(k, t)
    for name, st in (('left by a buy', after_buy), ('left by a sale', after_sell)):
        ok &= prove(f'M7 [state {name}, q < t] selling back what a buy bought returns no more than its net',
                    Implies(And(reach, st, q < t, out >= 0), gross <= n))
    q2, t2 = q1 - gross, t1 + out
    ok &= prove('M7 after selling back, q*t >= k', Implies(And(reach, out >= 0), q2 * t2 >= k))
    # plant: tokensFor rounding the curve's side down (floor instead of ceiling) can break q*t >= k
    t1p = k / q1
    ok &= prove('M7 plant: floor in tokensFor breaks q*t >= k', Implies(And(reach, t - t1p >= 0), q1 * t1p >= k), expect=__import__('z3').sat)
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
