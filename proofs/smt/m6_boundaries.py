"""M6-9, M6-10, M6-11 (docs/TESTS.md): the m6_tick.py transcription of getTickAtSqrtRatio run on Python
integers.
  M6-9   every tick boundary: the value at ratio(t) is t (t < MAX_TICK) and at ratio(t) - 1 is t - 1 (t > MIN_TICK);
         at ratio(t) - 1, ratio(t), ratio(t) + 1 (inside the domain) it equals v3ref.getTickAtSqrtRatio
  M6-10  100,000 uniform and 100,000 log-uniform prices in the domain: equal to v3ref
  M6-11  tickHi at MIN_SQRT_RATIO >= MIN_TICK and at MAX_SQRT_RATIO - 1 <= MAX_TICK, so getSqrtRatioAtTick(tickHi)
         is never null on the domain (tickHi is monotone by M6-5 and M6-6)
ratio(t) is v3ref.getSqrtRatioAtTick, equal to the compiled code and to v3-core on every tick (gate 2).
usage: python3 proofs/smt/m6_boundaries.py [processes]"""
import os, random, sys
from multiprocessing import Pool
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../../test/py'))
import v3ref as R
import m6_tick as M


def ratio_at(t):
    try: return R.getSqrtRatioAtTick(t)
    except R.Revert: return None


def ref_tick(p):
    try: return R.getTickAtSqrtRatio(p)
    except R.Revert: return None


def block(se):
    s, e = se
    bnd = lookups = differ = 0
    first = None
    for t in range(s, e + 1):
        p = R.getSqrtRatioAtTick(t)
        for q in (-1, 0, 1):
            v = p + q
            if v < M.MIN_SR or v >= M.MAX_SR: continue
            a = M.get_tick(v, ratio_at)
            lookups += 1
            if a != ref_tick(v):
                differ += 1; first = first or (t, q, a)
            if (q == 0 and t < M.MAX_TICK and a != t) or (q == -1 and t > M.MIN_TICK and a != t - 1):
                bnd += 1; first = first or (t, q, a)
    return bnd, lookups, differ, first


def rand(seed, n):
    rng, d = random.Random(seed), 0
    first = None
    for i in range(n):
        if i % 2: v = rng.randrange(M.MIN_SR, M.MAX_SR)
        else:
            lo, hi = M.MIN_SR.bit_length(), M.MAX_SR.bit_length()
            b = rng.randint(lo, hi)
            v = min(max(rng.randrange(1 << (b - 1), 1 << b), M.MIN_SR), M.MAX_SR - 1)
        a = M.get_tick(v, ratio_at)
        if a != ref_tick(v): d += 1; first = first or (v, a)
    return d, first


def main():
    procs = int(sys.argv[1]) if len(sys.argv) > 1 else 6
    blocks = [(s, min(s + 20_000 - 1, M.MAX_TICK)) for s in range(M.MIN_TICK, M.MAX_TICK + 1, 20_000)]
    with Pool(procs) as pool:
        res = pool.map(block, blocks)
        rr = pool.starmap(rand, [(20261127 + i, 20_000) for i in range(10)])
    bnd = sum(r[0] for r in res); lookups = sum(r[1] for r in res); differ = sum(r[2] for r in res)
    firsts = [r[3] for r in res if r[3]]
    boundary_points = 2 * (M.MAX_TICK - M.MIN_TICK)
    ok9 = bnd == 0 and differ == 0
    print(f'{"PASS" if ok9 else "FAIL"} M6-9 boundaries: {boundary_points} boundary lookups, {bnd} wrong; '
          f'{lookups} lookups at ratio(t) - 1, ratio(t), ratio(t) + 1 in the domain, {differ} differ from v3ref'
          + (f'; first {firsts[0]}' if firsts else ''), flush=True)
    rd = sum(d for d, _ in rr)
    ok10 = rd == 0
    print(f'{"PASS" if ok10 else "FAIL"} M6-10 random: 200000 prices (half uniform, half log-uniform), {rd} differ from v3ref'
          + (f'; first {[f for _, f in rr if f][0]}' if rd else ''), flush=True)
    lo_min = M.ticks(M.log2_of(M.MIN_SR))[1]; hi_max = M.ticks(M.log2_of(M.MAX_SR - 1))[1]
    ok11 = lo_min >= M.MIN_TICK and hi_max <= M.MAX_TICK
    print(f'{"PASS" if ok11 else "FAIL"} M6-11 tickHi at MIN_SQRT_RATIO = {lo_min} (>= {M.MIN_TICK}), '
          f'at MAX_SQRT_RATIO - 1 = {hi_max} (<= {M.MAX_TICK})', flush=True)
    ok = ok9 and ok10 and ok11
    print('M6 boundaries', 'PASS' if ok else 'FAIL')
    return ok


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
