"""Gate 2: math oracle. Motoko engine math vs Uniswap v3-core Solidity, byte for byte.

  python3 test/py/gate2.py all <run_dir>

Proof 1: Motoko (compiled canister on PocketIC) output bytes == Solidity (v3-core, forge) output bytes.
Proof 2: independent Python reference (test/py/v3ref.py) output bytes == Solidity output bytes,
         and in-canister TickMath properties (monotone, round trip) hold on every tick.
"""
import os, sys, json, random, hashlib, subprocess, time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(__file__))
import v3ref as R

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
IO = os.path.join(ROOT, '.tmp', 'oracle-io')
CHUNK = 1000
RANDOM_N = int(os.environ.get("G2_RANDOM", 100_000))
SEED = 20261126
M = 1 << 256


def w(v): return (v % M).to_bytes(32, 'big')


def bits(rng, lo, hi):
    """log-uniform: random bit length in [lo, hi], then uniform below it."""
    b = rng.randint(lo, hi)
    return rng.getrandbits(b) if b else 0


TICK_P = [R.getSqrtRatioAtTick(t) for t in (R.MIN_TICK, -1, 0, 1, R.MAX_TICK)]


def price(rng):
    c = rng.random()
    if c < 0.35: return rng.randint(R.MIN_SQRT_RATIO, R.MAX_SQRT_RATIO)
    if c < 0.70: return max(1, min((1 << 160) - 1, R.getSqrtRatioAtTick(rng.randint(R.MIN_TICK, R.MAX_TICK)) + rng.choice([0, 0, 1, -1, rng.randint(-1000, 1000)])))
    if c < 0.90: return max(1, bits(rng, 1, 160))
    return rng.choice([1, 2, R.MIN_SQRT_RATIO - 1, R.MIN_SQRT_RATIO, R.MIN_SQRT_RATIO + 1, R.MAX_SQRT_RATIO - 1, R.MAX_SQRT_RATIO,
                       R.MAX_SQRT_RATIO + 1, (1 << 160) - 1, 1 << 96, (1 << 96) - 1] + TICK_P)


def price0(rng):  # may be zero (to reach the zero-price reverts)
    return 0 if rng.random() < 0.01 else price(rng)


def liq(rng):
    c = rng.random()
    if c < 0.85: return bits(rng, 0, 128)
    return rng.choice([0, 1, 2, (1 << 128) - 1, (1 << 127), (1 << 64)])


def amount(rng):
    c = rng.random()
    if c < 0.85: return bits(rng, 0, 256)
    return rng.choice([0, 1, (1 << 160) - 1, 1 << 160, M - 1, (1 << 255) - 1, 1 << 255])


def sint(rng, nbits):
    lim = 1 << (nbits - 1)
    c = rng.random()
    if c < 0.85:
        v = bits(rng, 0, nbits - 1)
        return min(v, lim - 1) if rng.random() < 0.5 else -min(v, lim)
    return rng.choice([0, 1, -1, lim - 1, -lim, -lim + 1])


def fee(rng):
    c = rng.random()
    if c < 0.5: return rng.choice([0, 1, 100, 500, 3000, 10000, 999999])
    if c < 0.95: return rng.randint(0, 999999)
    return rng.randint(1000000, (1 << 24) - 1)


def gen_random(fn, rng):
    if fn == 0:
        c = rng.random()
        if c < 0.8: t = rng.randint(R.MIN_TICK, R.MAX_TICK)
        elif c < 0.9: t = rng.choice([1, -1]) * (R.MAX_TICK + rng.randint(-50, 50))
        else: t = rng.randint(-(1 << 23), (1 << 23) - 1)
        return [t]
    if fn == 1: return [price(rng)]
    if fn in (2, 3):
        c = rng.random()
        if c < 0.8: return [amount(rng), amount(rng), amount(rng)]
        a, b = amount(rng), amount(rng)
        d = max(0, (a * b >> 256) + rng.randint(-2, 2)) if rng.random() < 0.5 else rng.choice([0, 1, 2, M - 1])
        return [a, b, d % M]
    if fn in (4, 5): return [price0(rng), price0(rng), liq(rng), rng.randint(0, 1)]
    if fn in (6, 7): return [price0(rng), price0(rng), sint(rng, 128)]
    if fn in (8, 9): return [price0(rng), liq(rng), amount(rng), rng.randint(0, 1)]
    if fn == 10:
        mag = bits(rng, 0, 255)
        rem = mag if rng.random() < 0.5 else -mag
        if rng.random() < 0.02: rem = rng.choice([0, 1, -1, (1 << 255) - 1, -(1 << 255)])
        return [price(rng), price(rng), liq(rng), rem, fee(rng)]
    if fn == 11:
        x = liq(rng)
        return [x, sint(rng, 128)]


def gen_edges(fn, rng, n):
    """Tick-edge vectors: prices exactly at tick ratios (and +-1), amounts exactly at the boundary."""
    out = []
    while len(out) < n:
        t = rng.randint(R.MIN_TICK, R.MAX_TICK)
        sp = rng.choice([1, 10, 60, 200, rng.randint(1, 5000)])
        t2 = max(R.MIN_TICK, min(R.MAX_TICK, t + rng.choice([-1, 1]) * sp))
        pa, pb = R.getSqrtRatioAtTick(t), R.getSqrtRatioAtTick(t2)
        pa += rng.choice([0, 0, 0, 1, -1]); pb += rng.choice([0, 0, 0, 1, -1])
        pa = max(1, min((1 << 160) - 1, pa)); pb = max(1, min((1 << 160) - 1, pb))
        L = liq(rng) if rng.random() < 0.5 else rng.choice([1, 10**6, 10**12, 10**18, 10**24, (1 << 128) - 1])
        d = rng.choice([-1, 0, 1])
        try:
            if fn in (2, 3):
                a = rng.choice([M - 1, (1 << 255), (1 << 128), pa, L])
                b = rng.choice([M - 1, pb, 1 << 96, L or 1])
                den = rng.choice([max(1, (a * b >> 256) + d), M - 1, 1 << 96, pa])
                out.append([a, b, den % M]); continue
            if fn in (4, 5): out.append([pa, pb, L, rng.randint(0, 1)]); continue
            if fn in (6, 7):
                l = L if L < (1 << 127) else (1 << 127) - 1
                out.append([pa, pb, rng.choice([l, -l, (1 << 127) - 1, -(1 << 127)])]); continue
            if fn in (8, 9):
                z = pa > pb
                if L == 0: L = 1
                if fn == 8:
                    x = R.getAmount0Delta(pb, pa, L, True) if z else R.getAmount1Delta(pa, pb, L, True)
                else:
                    x = R.getAmount1Delta(pb, pa, L, False) if z else R.getAmount0Delta(pa, pb, L, False)
                out.append([pa, L, max(0, x + d), int(z)]); continue
            if fn == 10:
                f = rng.choice([100, 500, 3000, 10000, 0, rng.randint(0, 999999)])
                z = pa >= pb
                if rng.random() < 0.5:
                    need = R.getAmount0Delta(pb, pa, L, True) if z else R.getAmount1Delta(pa, pb, L, True)
                    rem = -(-need * 1000000 // (1000000 - f)) + d if f < 1000000 else need
                    rem = max(0, rem)
                else:
                    got = R.getAmount1Delta(pb, pa, L, False) if z else R.getAmount0Delta(pa, pb, L, False)
                    rem = -max(0, got + d)
                if not (-(1 << 255) <= rem < (1 << 255)): continue
                out.append([pa, pb, L, rem, f]); continue
            if fn == 11:
                x = L
                y = rng.choice([-x, -x - 1, -x + 1, (1 << 128) - 1 - x, (1 << 128) - x, 1, -1, 0, (1 << 127) - 1, -(1 << 127)])
                if not (-(1 << 127) <= y < (1 << 127)): continue
                out.append([x, y]); continue
            if fn == 0: out.append([t2]); continue
            if fn == 1: out.append([pa]); continue
        except R.Revert:
            continue
    return out


EDGES_N = int(os.environ.get("G2_EDGES", 20_000))


def gen(fn):
    rng = random.Random(SEED * 100 + fn)
    rows = [gen_random(fn, rng) for _ in range(RANDOM_N)] + gen_edges(fn, rng, EDGES_N)
    d = os.path.join(IO, f'f{fn}'); os.makedirs(d, exist_ok=True)
    chunks = 0
    for k in range(0, len(rows), CHUNK):
        with open(os.path.join(d, f'in_{chunks}.bin'), 'wb') as fh:
            fh.write(b''.join(w(v) for r in rows[k:k + CHUNK] for v in r))
        chunks += 1
    return fn, chunks, len(rows)


def ref_chunk(args):
    fn, k = args
    d = os.path.join(IO, f'f{fn}')
    data = open(os.path.join(d, f'in_{k}.bin'), 'rb').read()
    open(os.path.join(d, f'ref_{k}.bin'), 'wb').write(R.run_rows(fn, data))
    return fn, k


def forge(env_extra, test):
    env = dict(os.environ, **env_extra)
    t = time.time()
    p = subprocess.run([os.path.join(ROOT, 'oracle/foundry/bin/forge'), 'test', '--match-test', test, '-q', '--offline'],
                       cwd=os.path.join(ROOT, 'oracle'), env=env, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f'forge failed {test} {env_extra}:\n{p.stdout[-3000:]}\n{p.stderr[-3000:]}')
    return time.time() - t


def main():
    run_dir = sys.argv[2]
    os.makedirs(run_dir, exist_ok=True)
    os.makedirs(os.path.join(IO, 'sweep'), exist_ok=True)
    log = open(os.path.join(run_dir, 'run.log'), 'a')
    def say(*a):
        s = ' '.join(str(x) for x in a); print(s, flush=True); log.write(s + '\n'); log.flush()

    t0 = time.time()
    with ProcessPoolExecutor(8) as ex:
        meta = {fn: (c, n) for fn, c, n in ex.map(gen, range(12))}
    say('generated', {R.FNS[f][0]: n for f, (c, n) in meta.items()}, f'{time.time()-t0:.0f}s')

    # Solidity oracle
    for fn in range(12):
        dt = forge({'ORACLE_FN': str(fn), 'ORACLE_DIR': f'f{fn}', 'ORACLE_CHUNKS': str(meta[fn][0]), 'ORACLE_ARITY': str(R.FNS[fn][1])}, 'test_vectors')
        say('solidity', R.FNS[fn][0], f'{dt:.0f}s')
    dt = forge({}, 'test_tick_sweep'); say('solidity tick sweep', f'{dt:.0f}s')

    # Python reference (parallel)
    t = time.time()
    jobs = [(fn, k) for fn in range(12) for k in range(meta[fn][0])]
    with ProcessPoolExecutor(8) as ex:
        list(ex.map(ref_chunk, jobs))
    say('python reference', f'{time.time()-t:.0f}s')

    # Motoko on PocketIC
    from pic import Pic, arg_nat_blob, arg_int_nat, ret_blob, ret_nat
    wasm = os.path.join(ROOT, '.build/math_harness.wasm')
    say('wasm sha256', hashlib.sha256(open(wasm, 'rb').read()).hexdigest())
    pics = [Pic() for _ in range(6)]
    cids = [p.install(wasm) for p in pics]
    t = time.time()
    def mo_job(i, jobs):
        p, c = pics[i], cids[i]
        for fn, k in jobs:
            d = os.path.join(IO, f'f{fn}')
            data = open(os.path.join(d, f'in_{k}.bin'), 'rb').read()
            open(os.path.join(d, f'mo_{k}.bin'), 'wb').write(ret_blob(p.query(c, 'run', arg_nat_blob(fn, data))))
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda i: mo_job(i, jobs[i::6]), range(6)))
    say('motoko vectors', f'{time.time()-t:.0f}s')

    # Tick sweep on Motoko, same 100k blocks as the Solidity sweep
    t = time.time()
    blocks = list(range(R.MIN_TICK, R.MAX_TICK + 1, 100000))
    def sweep_block(i_b):
        i, s = i_b
        done = os.path.join(IO, 'sweep', f'mo_props_{i}.txt')
        if os.path.exists(done): return int(open(done).read())
        p, c = pics[i % 6], cids[i % 6]
        e = min(s + 100000 - 1, R.MAX_TICK); n = e - s + 1
        sq = b''.join(ret_blob(p.query(c, 'sweepSqrt', arg_int_nat(x, min(4000, e - x + 1)))) for x in range(s, e + 1, 4000))
        tk = b''.join(ret_blob(p.query(c, 'sweepTick', arg_int_nat(x, min(1000, e - x + 1)))) for x in range(s, e + 1, 1000))
        bad = sum(ret_nat(p.query(c, 'tickProps', arg_int_nat(x, min(1000, e - x + 1)))) for x in range(s, e + 1, 1000))
        open(os.path.join(IO, 'sweep', f'mo_sqrt_{i}.bin'), 'wb').write(sq)
        open(os.path.join(IO, 'sweep', f'mo_tick_{i}.bin'), 'wb').write(tk)
        open(done, 'w').write(str(bad))
        return bad
    with ThreadPoolExecutor(6) as ex:
        props_bad = sum(ex.map(sweep_block, list(enumerate(blocks))))
    say('motoko tick sweep', f'{time.time()-t:.0f}s', 'property failures', props_bad)

    # Python reference sweep
    t = time.time()
    with ProcessPoolExecutor(8) as ex:
        list(ex.map(ref_sweep, list(enumerate(blocks))))
    say('python tick sweep', f'{time.time()-t:.0f}s')

    # Compare
    report = {'seed': SEED, 'random_per_fn': RANDOM_N, 'edge_per_fn': EDGES_N, 'functions': {}, 'sweep': {}}
    all_ok = props_bad == 0
    for fn in range(12):
        name = R.FNS[fn][0]
        hs = {s: hashlib.sha256() for s in ('sol', 'mo', 'ref')}
        rows = ok_rows = mism_mo = mism_ref = 0
        first = None
        for k in range(meta[fn][0]):
            d = os.path.join(IO, f'f{fn}')
            b = {s: open(os.path.join(d, f'{s}_{k}.bin'), 'rb').read() for s in hs}
            for s in hs: hs[s].update(b[s])
            n = len(b['sol']) // 129
            if len(b['mo']) != len(b['sol']) or len(b['ref']) != len(b['sol']):
                mism_mo += n; first = first or ('length', k); continue
            for r in range(n):
                rs = b['sol'][r * 129:(r + 1) * 129]
                rows += 1; ok_rows += rs[0] == 1
                if b['mo'][r * 129:(r + 1) * 129] != rs:
                    mism_mo += 1
                    if first is None:
                        inp = open(os.path.join(d, f'in_{k}.bin'), 'rb').read()
                        ar = R.FNS[fn][1]
                        first = {'chunk': k, 'row': r, 'input': [hex(int.from_bytes(inp[(r * ar + j) * 32:(r * ar + j + 1) * 32], 'big')) for j in range(ar)],
                                 'sol': rs.hex(), 'mo': b['mo'][r * 129:(r + 1) * 129].hex()}
                if b['ref'][r * 129:(r + 1) * 129] != rs: mism_ref += 1
        res = {'rows': rows, 'returned': ok_rows, 'reverted': rows - ok_rows, 'motoko_mismatch': mism_mo, 'python_mismatch': mism_ref,
               'sha256': {s: h.hexdigest() for s, h in hs.items()}, 'first_motoko_mismatch': first}
        res['pass'] = mism_mo == 0 and mism_ref == 0 and rows >= RANDOM_N + EDGES_N and ok_rows >= 0.3 * rows
        all_ok &= res['pass']
        report['functions'][name] = res
        say(f'{name:28s} rows={rows} returned={ok_rows} motoko_mismatch={mism_mo} python_mismatch={mism_ref} pass={res["pass"]}')
    for kind, width in (('sqrt', 20), ('tick', 12)):
        hs = {s: hashlib.sha256() for s in ('sol', 'mo', 'ref')}
        n = 0; mism = {'mo': 0, 'ref': 0}
        for i in range(len(blocks)):
            b = {s: open(os.path.join(IO, 'sweep', f'{s}_{kind}_{i}.bin'), 'rb').read() for s in hs}
            for s in hs: hs[s].update(b[s])
            n += len(b['sol']) // width
            for s in ('mo', 'ref'):
                if b[s] != b['sol']:
                    mism[s] += sum(1 for r in range(len(b['sol']) // width) if b[s][r * width:(r + 1) * width] != b['sol'][r * width:(r + 1) * width])
        ok = mism['mo'] == 0 and mism['ref'] == 0 and n == 1774545
        all_ok &= ok
        report['sweep'][kind] = {'ticks': n, 'lookups': n * (3 if kind == 'tick' else 1), 'motoko_mismatch': mism['mo'], 'python_mismatch': mism['ref'],
                                 'sha256': {s: h.hexdigest() for s, h in hs.items()}, 'pass': ok}
        say(f'sweep {kind}: ticks={n} motoko_mismatch={mism["mo"]} python_mismatch={mism["ref"]} pass={ok}')
    report['tick_property_failures'] = props_bad
    report['pass'] = all_ok
    report['seconds'] = round(time.time() - t0)
    json.dump(report, open(os.path.join(run_dir, 'report.json'), 'w'), indent=1)
    say('GATE 2', 'PASS' if all_ok else 'FAIL')


def ref_sweep(i_b):
    i, s = i_b
    e = min(s + 100000 - 1, R.MAX_TICK)
    a = bytearray(); b = bytearray()
    for t in range(s, e + 1):
        p = R.getSqrtRatioAtTick(t)
        a += p.to_bytes(20, 'big')
        for q in (-1, 0, 1):
            try:
                tt = R.getTickAtSqrtRatio(p + q)
                b += b'\x01' + (tt % (1 << 24)).to_bytes(3, 'big')
            except R.Revert:
                b += bytes(4)
    open(os.path.join(IO, 'sweep', f'ref_sqrt_{i}.bin'), 'wb').write(bytes(a))
    open(os.path.join(IO, 'sweep', f'ref_tick_{i}.bin'), 'wb').write(bytes(b))


if __name__ == '__main__':
    main()
