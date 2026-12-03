"""Reference vectors for `lake exe m6check`, from test/py/v3ref.py (the exchange's second implementation of
TickMath, equal to the canister and to v3-core on every tick). The same points as proofs/smt/m6_boundaries.py M6-9 and M6-10:
every tick t, getSqrtRatioAtTick(t); getTickAtSqrtRatio at ratio(t) - 1, ratio(t), ratio(t) + 1 inside the domain;
and 200,000 prices (half uniform, half log-uniform), seeds 20261127 + i.   usage: python3 -I m6check/vectors.py [procs]"""
import os, random, sys
from multiprocessing import Pool
d = os.path.dirname(os.path.abspath(__file__))   # the repository root: the nearest parent with test/py/v3ref.py
while not os.path.exists(os.path.join(d, 'test/py/v3ref.py')) and d != os.path.dirname(d): d = os.path.dirname(d)
sys.path.insert(0, os.path.join(d, 'test/py'))
import v3ref as R


def tick_of(p):
    try: return str(R.getTickAtSqrtRatio(p))
    except R.Revert: return '-'


def block(se):
    s, e = se
    out = []
    for t in range(s, e + 1):
        p = R.getSqrtRatioAtTick(t)
        out.append(f'R {t} {p}')
        for q in (-1, 0, 1):
            v = p + q
            out.append(f'Q {v} {tick_of(v)}')
    return '\n'.join(out) + '\n'


def rand(seed, n):
    rng, out = random.Random(seed), []
    for i in range(n):
        if i % 2: v = rng.randrange(R.MIN_SQRT_RATIO, R.MAX_SQRT_RATIO)
        else:
            lo, hi = R.MIN_SQRT_RATIO.bit_length(), R.MAX_SQRT_RATIO.bit_length()
            b = rng.randint(lo, hi)
            v = min(max(rng.randrange(1 << (b - 1), 1 << b), R.MIN_SQRT_RATIO), R.MAX_SQRT_RATIO - 1)
        out.append(f'Q {v} {tick_of(v)}')
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    procs = int(sys.argv[1]) if len(sys.argv) > 1 else 4
    blocks = [(s, min(s + 20_000 - 1, R.MAX_TICK)) for s in range(R.MIN_TICK, R.MAX_TICK + 1, 20_000)]
    with Pool(procs) as pool:
        for chunk in pool.imap(block, blocks): sys.stdout.write(chunk)
        for chunk in pool.starmap(rand, [(20261127 + i, 20_000) for i in range(10)]): sys.stdout.write(chunk)
