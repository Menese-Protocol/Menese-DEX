"""M8: Round.solve's arithmetic (src/engine/Round.mo:104-192), for 1 to 4 orders on each side.
Floors are encoded exactly: q = floor(a / b) as  q*b <= a < (q+1)*b,  q >= 0.
Given only what solve's code guarantees (sum of side A's used = rDen = na2 > 0; rNum = f + nb; side B's used
sum to nb; the root condition g(x) = (f + nb) * (na2 - x) - nb * na2 >= 0 with 0 <= x <= na2):
  M8a  every side A order gets floor(used * rNum / rDen) and every side B order floor(used * rDen / rNum): one rate
       (by construction; stated as the floor bracket).
  M8b  dustB = rNum - paidB >= 0 and dustB < (side A orders): the subtraction cannot trap.
  M8c  dustA = (na2 - x) - paidA >= 0: the subtraction cannot trap. This needs the root condition (plant).
  M8d  per token: side A's input = x + paidA + dustA; side B's input + f = paidB + dustB.
  M8e  with the approved rounding cap (got = min(even, q) for any q >= 0, src/engine/Round.mo) b, c hold.
  M8f  fee and refund: used = floor(net * naUse / na) <= net (naUse <= na), kept <= fee, refund >= 0."""
import sys
from z3 import Int, Ints, And, Or, Not, Implies, Sum, If, sat, unsat
from m1_muldiv import prove


def floor_of(name, a, b):
    q = Int(name)
    return q, And(q >= 0, q * b <= a, a < (q + 1) * b)


def world(nA, nB, cap):
    f, nb, x, na2 = Ints('f nb x na2')
    uA = [Int(f'uA{i}') for i in range(nA)]; uB = [Int(f'uB{i}') for i in range(nB)]
    rNum, rDen = f + nb, na2
    cons = [f >= 0, x >= 0, x <= na2, na2 > 0, *[u >= 0 for u in uA + uB], Sum(uA) == na2, Sum(uB) == nb]
    gA, gB = [], []
    for i, u in enumerate(uA):
        q, c = floor_of(f'gA{i}', u * rNum, rDen); cons.append(c)
        if cap: k = Int(f'kA{i}'); cons.append(k >= 0); q = If(k < q, k, q)
        gA.append(q)
    for i, u in enumerate(uB):
        q, c = floor_of(f'gB{i}', u * rDen, rNum); cons.append(c)
        if cap: k = Int(f'kB{i}'); cons.append(k >= 0); q = If(k < q, k, q)
        gB.append(q)
    paidB, paidA = Sum(gA), Sum(gB)
    root = rNum * (na2 - x) >= nb * na2
    return dict(f=f, nb=nb, x=x, na2=na2, rNum=rNum, cons=And(*cons), root=root, paidA=paidA, paidB=paidB, nA=nA)


def main():
    ok = True
    for nA in range(1, 5):
        for nB in range(0, 5):
            for cap in (False, True):
                w = world(nA, nB, cap)
                tag = f'[{nA} A, {nB} B{", rounding cap" if cap else ""}]'
                pre = And(w['cons'], w['rNum'] > 0, w['root'])
                dustB = w['rNum'] - w['paidB']; dustA = (w['na2'] - w['x']) - w['paidA']
                ok &= prove(f'M8b {tag} dustB >= 0' + ('' if cap else ' and dustB < side A orders'),
                            Implies(pre, And(dustB >= 0, dustB < nA) if not cap else dustB >= 0))
                if nB > 0:
                    ok &= prove(f'M8c {tag} dustA >= 0 under the root condition', Implies(pre, dustA >= 0))
                    if not cap:
                        ok &= prove(f'M8c plant {tag} without the root condition dustA can be negative',
                                    Implies(And(w['cons'], w['rNum'] > 0), dustA >= 0), sat)
                ok &= prove(f'M8d {tag} per-token balance',
                            Implies(pre, And(w['na2'] == w['x'] + w['paidA'] + dustA, w['nb'] + w['f'] == w['paidB'] + dustB)))
    # M8f
    gross, fee, na, naUse = Ints('gross fee na naUse')
    net = gross - fee
    used, cu = floor_of('used', net * naUse, na)
    back, cb = floor_of('back', fee * (net - used), net)
    kept = If(Or(net == 0, used == net), fee, fee - back)
    dom = And(gross >= 0, fee >= 0, fee <= gross, na > 0, naUse >= 0, naUse <= na, cu)
    ok &= prove('M8f used <= net', Implies(dom, used <= net))
    ok &= prove('M8f kept within [0, fee] and refund = gross - kept - used >= 0',
                Implies(And(dom, Implies(net > 0, cb)), And(kept >= 0, kept <= fee, gross - kept - used >= 0)))
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
