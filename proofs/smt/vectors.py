"""Ties the transcriptions to the code they stand for: each transcribed function is evaluated by Z3 on concrete
inputs and compared with test/py/v3ref.py, the reference that gate 2 checks byte for byte against v3-core's
Solidity (and against the canister). A transcription's null is compared with a revert.
Inputs: seeded random values over the proofs' domain plus edge values.   python3 proofs/smt/vectors.py [n]"""
import os, sys, random
from z3 import simplify, is_true, is_false, IntVal, BoolVal
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'test', 'py'))
import v3ref as R
import m1_muldiv as M1, m2_amount_delta as M2, m34_swap_step as M34, m4_lemmas as M4, m3m4_output as MO

MIN_SR, MAX_SR = M34.MIN_SR, M34.MAX_SR


def ev(pair):
    s, v = pair
    s = simplify(BoolVal(s) if isinstance(s, bool) else s); v = simplify(IntVal(v) if isinstance(v, int) else v)
    if is_false(s): return None
    assert is_true(s), s
    return v.as_long()


def ref(f, *a):
    try: return f(*a)
    except R.Revert: return None


def main(n):
    rng = random.Random(20261127)
    def big(bits): return rng.choice([0, 1, 2, (1 << bits) - 1, rng.getrandbits(bits), rng.getrandbits(rng.randint(1, bits))])
    def price(): return rng.choice([MIN_SR, MAX_SR - 1, 2 ** 96, rng.randint(MIN_SR, MAX_SR - 1)])
    def liq(): return rng.choice([1, (1 << 128) - 1, rng.getrandbits(rng.randint(1, 128)) or 1])
    cases = {
        'mulDiv': (lambda: (big(256), big(256), big(256)), lambda a, b, d: ev(M1.mulDiv(a, b, d)), R.mulDiv),
        'mulDivRoundingUp': (lambda: (big(256), big(256), big(256)), lambda a, b, d: ev(M1.mulDivRoundingUp(a, b, d)), R.mulDivRoundingUp),
        'divRoundingUp': (lambda: (big(256), big(256)), lambda x, y: ev((True, M1.divRoundingUp(x, y))), R.divRoundingUp),
        'amount0 up': (lambda: (price(), price(), liq()), lambda a, b, L: ev(M2.amount0(a, b, L, True)), lambda a, b, L: R.getAmount0Delta(a, b, L, True)),
        'amount0 down': (lambda: (price(), price(), liq()), lambda a, b, L: ev(M2.amount0(a, b, L, False)), lambda a, b, L: R.getAmount0Delta(a, b, L, False)),
        'amount1 up': (lambda: (price(), price(), liq()), lambda a, b, L: ev(M2.amount1(a, b, L, True)), lambda a, b, L: R.getAmount1Delta(a, b, L, True)),
        'amount1 down': (lambda: (price(), price(), liq()), lambda a, b, L: ev(M2.amount1(a, b, L, False)), lambda a, b, L: R.getAmount1Delta(a, b, L, False)),
        'next price from input, zero for one': (lambda: (price(), liq(), big(255)), lambda p, L, x: ev(M34.next_from_input(p, L, x, True)), lambda p, L, x: R.getNextSqrtPriceFromInput(p, L, x, True)),
        'next price from input, one for zero': (lambda: (price(), liq(), big(255)), lambda p, L, x: ev(M34.next_from_input(p, L, x, False)), lambda p, L, x: R.getNextSqrtPriceFromInput(p, L, x, False)),
    }
    cases['next price from output, zero for one'] = (lambda: (price(), liq(), big(255)), lambda p, L, x: ev(MO.next_from_output(p, L, x, True)), lambda p, L, x: R.getNextSqrtPriceFromOutput(p, L, x, True))
    cases['next price from output, one for zero'] = (lambda: (price(), liq(), big(255)), lambda p, L, x: ev(MO.next_from_output(p, L, x, False)), lambda p, L, x: R.getNextSqrtPriceFromOutput(p, L, x, False))
    ohits = {True: 0, False: 0}
    def out_tr(sp, tgt, L, rem, fee, plant=False):
        zz = sp.as_long() >= tgt.as_long()
        nulls = []
        def Gx(x):
            s_, v_ = M2.amount1(x, sp, L, False) if zz else M2.amount0(sp, x, L, False)
            nulls.append(s_); return v_
        def nout_of(w):
            s_, v_ = MO.next_from_output(sp, L, w, zz); nulls.append(s_); return v_
        st = MO.step_out(rem, fee.as_long(), tgt, Gx, nout_of, plant)
        want, outmax = ev((True, st['want'])), ev((nulls[0], st['outmax']))
        if outmax is None: return None
        if want < outmax and ev((nulls[1], st['nout'])) is None: return None
        hit = is_true(simplify(st['hit']))
        if not plant: ohits[hit] += 1
        if not hit and ev((nulls[2], st['aout'])) is None: return None
        return (ev((True, st['nxt'])), ev((True, st['aout'])))
    def out_ref(sp, tgt, L, rem, fee):
        r = ref(R.computeSwapStep, sp, tgt, L, rem, fee)
        return None if r is None else (r[0], r[2])
    # exact output: rem < 0. Compared on (next price, amountOut). amountIn and the fee are not in these terms: a
    # vector on which the reference reverts in them shows as a difference here (the terms give a value).
    cases['computeSwapStep exact output (M4o terms)'] = (
        lambda: (price(), price(), liq(), -(big(255) or 1), rng.choice([500, 3000, 10000])), out_tr, out_ref)
    hits = {True: 0, False: 0}
    def step_tr(sp, tgt, L, rem, fee, plant=False):
        # M4's glue terms (m4_lemmas.step) with the transcribed F and next price; null when any part is null
        zz = sp.as_long() >= tgt.as_long()
        def Fx(x):
            s_, v_ = M2.amount0(x, sp, L, True) if zz else M2.amount1(sp, x, L, True)
            nulls.append(s_); return v_
        def nin_of(a):
            s_, v_ = M34.next_from_input(sp, L, a, zz); nulls.append(s_); return v_
        nulls = []
        st = M4.step(rem, fee.as_long(), tgt, Fx, nin_of, plant)
        less, inmax = ev((st['sl'], st['less'])), ev((True, st['inmax']))
        if less is None or ev((nulls[0], inmax)) is None: return None
        if less < inmax and ev((nulls[1], st['nin'])) is None: return None   # the next price is computed only then
        hit = is_true(simplify(st['hit']))
        if not plant: hits[hit] += 1
        if not hit and ev((nulls[2], st['ain'])) is None: return None
        if hit and ev((st['fs'], st['feeamt'])) is None: return None
        return (ev((True, st['nxt'])), ev((True, st['ain'])), ev((True, st['feeamt'])))
    def step_ref(sp, tgt, L, rem, fee):
        r = ref(R.computeSwapStep, sp, tgt, L, rem, fee)
        return None if r is None else (r[0], r[1], r[3])
    cases['computeSwapStep exact input (M4 glue terms)'] = (
        lambda: (price(), price(), liq(), big(255), rng.choice([500, 3000, 10000])), step_tr, step_ref)
    bad = 0
    for name, (gen, tr, rf) in cases.items():
        diff, nulls = [], 0
        for _ in range(n):
            a = gen(); t = tr(*[IntVal(x) for x in a]); r = ref(rf, *a)   # Z3 integers: '/' is integer division
            nulls += t is None
            if t != r: diff.append((a, t, r))
        bad += bool(diff)
        print(f'{"PASS" if not diff else "FAIL"} {name}: {n} vectors, {len(diff)} differ, {nulls} null/revert' + (f'; first {diff[0]}' if diff else ''), flush=True)
    print(f'  computeSwapStep exact output vectors: target reached {ohits[True]}, stopped short {ohits[False]}')
    bad += not (ohits[True] and ohits[False])
    gen = cases['computeSwapStep exact output (M4o terms)'][0]
    od = sum(1 for _ in range(n) for a in [gen()] if out_tr(*[IntVal(x) for x in a], plant=True) != out_ref(*a))
    print(f'{"PASS" if od else "FAIL"} plant (exact output without the cap): {od} of {n} vectors differ (expected some)')
    bad += not od
    print(f'  computeSwapStep vectors: target reached {hits[True]}, stopped short {hits[False]} (both branches must occur)')
    bad += not (hits[True] and hits[False])
    gen = cases['computeSwapStep exact input (M4 glue terms)'][0]
    sd = 0
    for _ in range(n):
        a = gen(); t = step_tr(*[IntVal(x) for x in a], plant=True); r = step_ref(*a)
        sd += t != r
    print(f'{"PASS" if sd else "FAIL"} plant (computeSwapStep with the fee not taken): {sd} of {n} vectors differ (expected some)')
    bad += not sd
    # plant: the transcription that never rounds up must differ from the reference on some vectors
    pd = sum(1 for _ in range(n) for a in [(big(256), big(256), big(256))]
             if ev(M1.mulDivRoundingUp(*[IntVal(x) for x in a], plant=True)) != ref(R.mulDivRoundingUp, *a))
    print(f'{"PASS" if pd else "FAIL"} plant (mulDivRoundingUp never rounds up): {pd} of {n} vectors differ (expected some)')
    return bad == 0 and pd > 0


if __name__ == '__main__':
    sys.exit(0 if main(int(sys.argv[1]) if len(sys.argv) > 1 else 2000) else 1)
