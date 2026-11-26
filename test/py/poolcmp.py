"""Pool engine vs UniswapV3Pool (v3-core, unmodified) on random op sequences, row by row.

  python3 test/py/poolcmp.py <run_dir> <sequences> <ops_per_sequence> [seed]
"""
import os, sys, random, subprocess, hashlib, json, time
sys.path.insert(0, os.path.dirname(__file__))
import v3ref as R
from pic import Pic

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
M = 1 << 256
ROW = 769
CAP = 1 << 127


def w(v): return (v % M).to_bytes(32, 'big')


def gen(seed, n):
    rng = random.Random(seed)
    fee = rng.choice([500, 3000, 10000]); sp = {500: 10, 3000: 60, 10000: 200}[fee]
    t0 = rng.choice([0, 0, rng.randint(-50000, 50000), rng.randint(-200000, 200000), rng.randint(-800000, 800000)])
    price = R.getSqrtRatioAtTick(t0) + rng.randint(-10**6, 10**6) if rng.random() < .5 else R.getSqrtRatioAtTick(t0)
    dao = rng.choice([0, 4, 5, 6, 6, 6, 8, 10])
    ops = [(9, fee, 0, 0, 0, price, dao)]
    pos = {}   # id -> [lo, hi, L]
    used = set()
    lo_t, hi_t = (R.MIN_TICK // sp) * sp + (sp if R.MIN_TICK % sp else 0), (R.MAX_TICK // sp) * sp
    lo_t = -((-R.MIN_TICK) // sp) * sp
    center = t0
    for _ in range(n):
        k = rng.random()
        if k < 0.25 or not pos:
            if pos and rng.random() < 0.4:
                i = rng.choice(list(pos)); lo, hi = pos[i][0], pos[i][1]
            else:
                i = len(pos) + rng.randint(0, 3) * 1000
                while i in pos: i += 1
                c = rng.random()
                if c < 0.15: lo, hi = lo_t, hi_t
                else:
                    width = rng.choice([1, 2, 5, 20, 100, 1000]) * sp
                    base = center + rng.randint(-30, 30) * sp
                    lo = (base // sp) * sp; hi = lo + width
                    if rng.random() < 0.05: lo += 1          # misaligned: must revert
                lo = max(lo, lo_t - (sp if rng.random() < .02 else 0)); hi = min(hi, hi_t)
            L = R.u128(rng.getrandbits(rng.randint(1, 64))) or 1
            if rng.random() < 0.01: L = rng.choice([0, 1 << 127, (1 << 128) - 1])
            ops.append((0, i, lo, hi, L, 0, 0))
            if i not in pos: pos[i] = [lo, hi, 0]
            pos[i][2] += L; used.update((lo, hi))
        elif k < 0.40:
            i = rng.choice(list(pos)); lo, hi, L = pos[i]
            a = rng.choice([0, L, L // 2, rng.randint(0, max(L, 1)), L + 1])
            a = min(a, (1 << 128) - 1)   # uint128 domain of burn()
            ops.append((1, i, lo, hi, a, 0, 0)); pos[i][2] = max(0, L - a)
        elif k < 0.50:
            i = rng.choice(list(pos)); lo, hi, _ = pos[i]
            m0 = rng.choice([(1 << 128) - 1, rng.getrandbits(rng.randint(1, 100))])
            m1 = rng.choice([(1 << 128) - 1, rng.getrandbits(rng.randint(1, 100))])
            ops.append((2, i, lo, hi, 0, m0, m1))
        else:
            z = rng.random() < 0.5
            mag = rng.getrandbits(rng.randint(1, 80)) or 1
            amt = mag if rng.random() < 0.7 else -mag
            c = rng.random()
            if c < 0.3: lim = R.MIN_SQRT_RATIO + 1 if z else R.MAX_SQRT_RATIO - 1
            else: lim = R.getSqrtRatioAtTick(max(R.MIN_TICK, min(R.MAX_TICK, center + rng.randint(-3000, 3000)))) 
            tk = sorted(used)
            ta = rng.choice(tk) if tk else 0; tb = rng.choice(tk) if tk else 0
            ops.append((3, int(z), ta, tb, amt, lim, 0))
            center += rng.randint(-200, 200)
    return ops


def main():
    run_dir, nseq, nops = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    seed0 = int(sys.argv[4]) if len(sys.argv) > 4 else 1
    os.makedirs(run_dir, exist_ok=True)
    io = os.path.join(ROOT, '.tmp', 'oracle-io', 'pool'); os.makedirs(io, exist_ok=True)
    pic = Pic()
    wasm = os.path.join(ROOT, '.build/pool_harness.wasm')
    tot = okrows = bad = out_of_domain = 0; audits_bad = 0; first = None
    hs, hm = hashlib.sha256(), hashlib.sha256()
    t = time.time()
    for s in range(seed0, seed0 + nseq):
        ops = gen(s, nops)
        d = os.path.join(io, f's{s}'); os.makedirs(d, exist_ok=True)
        blob = b''.join(w(v) for op in ops for v in op)
        open(os.path.join(d, 'ops.bin'), 'wb').write(blob)
        p = subprocess.run([os.path.join(ROOT, 'oracle/foundry/bin/forge'), 'test', '--match-test', 'test_pool_ops', '-q', '--offline'],
                           cwd=os.path.join(ROOT, 'oracle'), env=dict(os.environ, POOL_DIR=d), capture_output=True, text=True)
        if p.returncode: raise SystemExit(p.stdout[-2000:] + p.stderr[-2000:])
        sol = open(os.path.join(d, 'sol.bin'), 'rb').read()
        cid = pic.install(wasm)
        mo = b''
        for k in range(0, len(ops), 100):
            from pic import leb
            chunk = blob[k * 224:(k + 100) * 224]
            r = pic.update(cid, 'runOps', b'DIDL\x01\x6d\x7b\x01\x00' + leb(len(chunk)) + chunk)
            from pic import ret_blob
            mo += ret_blob(r)
        hs.update(sol); hm.update(mo)
        for r in range(len(ops)):
            a, b = sol[r * ROW:(r + 1) * ROW], mo[r * ROW:(r + 1) * ROW]
            if max(int.from_bytes(a[1 + 32 * 22:33 + 32 * 22], 'big'), int.from_bytes(a[1 + 32 * 23:33 + 32 * 23], 'big')) >= CAP:
                out_of_domain += len(ops) - r; break   # the exchange refuses reserves >= 2^127 (Pool.RESERVE_CAP)
            tot += 1; okrows += a[0] == 1
            if a != b:
                bad += 1
                if first is None:
                    diffw = [k for k in range(24) if a[1 + 32 * k:33 + 32 * k] != b[1 + 32 * k:33 + 32 * k]]
                    first = {'seq': s, 'row': r, 'op': [str(x) for x in ops[r]], 'status': (a[0], b[0]), 'words_differ': diffw,
                             'sol': [int.from_bytes(a[1 + 32 * k:33 + 32 * k], 'big') for k in diffw],
                             'mo': [int.from_bytes(b[1 + 32 * k:33 + 32 * k], 'big') for k in diffw]}
        import ic
        from ic.candid import Types
        au = [v['value'] for v in ic.decode(bytes(pic.query(cid, 'audit', b'DIDL\x00\x00')))]
        if au[0] is not True: audits_bad += 1; print('audit failed', s, au)
        os.system(f'rm -rf {d}')
    res = {'sequences': nseq, 'ops': tot, 'ops_returned': okrows, 'mismatched_rows': bad, 'rows_out_of_domain': out_of_domain, 'audit_failures': audits_bad,
           'sha256_solidity': hs.hexdigest(), 'sha256_motoko': hm.hexdigest(), 'first_mismatch': first, 'seconds': round(time.time() - t)}
    json.dump(res, open(os.path.join(run_dir, f'poolcmp-{seed0}.json'), 'w'), indent=1)
    print(json.dumps(res, indent=1))


if __name__ == '__main__':
    main()
