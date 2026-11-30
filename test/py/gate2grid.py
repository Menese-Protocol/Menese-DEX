"""Part B step 2 (docs/TESTS.md): the math on a fixed grid of named edge
values, every combination, through the same three sides as gate 2: v3-core (oracle/test/Oracle.t.sol test_vectors,
under .tmp/oracle-io/grid), the Python reference (v3ref.py) and the Motoko math harness (MATH_WASM).

  python3 test/py/gate2grid.py <run_dir>          forge runs under ulimit -v 24 GB with /usr/bin/time -v

Rows whose inputs a function cannot take are not written, as gate 2 does not write them: a signed delta outside int128
for addDelta. Each function's row count is printed and checked against the grid's size less those rows.
Pass (S2): on every row the Motoko bytes (status byte and outputs) equal v3-core's, and so do the Python reference's."""
import hashlib, json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(__file__))
import v3ref as R

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
IO = os.path.join(ROOT, '.tmp', 'oracle-io', 'grid')
WASM = os.environ.get('MATH_WASM') or os.path.join(ROOT, '.build/math_harness.wasm')
CHUNK = 1000
CAP_KB = 25165824
M = 1 << 256


def w(v): return (v % M).to_bytes(32, 'big')


TICKS = [R.MIN_TICK, R.MIN_TICK + 1, -443636, -1, 0, 1, 443636, R.MAX_TICK - 1, R.MAX_TICK]
P = [R.getSqrtRatioAtTick(t) + d for t in TICKS for d in (-1, 0, 1)] + \
    [0, 1, R.MIN_SQRT_RATIO - 1, R.MAX_SQRT_RATIO + 1, 1 << 96, (1 << 160) - 1]
P5 = [R.getSqrtRatioAtTick(t) + d for t in (R.MIN_TICK, -1, 0, 1, R.MAX_TICK) for d in (-1, 0, 1)]
L = [0, 1, 2, (1 << 64) - 1, 1 << 64, 1 << 96, (1 << 127) - 1, 1 << 127, (1 << 128) - 2, (1 << 128) - 1]
L6 = [0, 1, 1 << 64, 1 << 96, 1 << 127, (1 << 128) - 1]
A = [0, 1, 2, 1 << 64, 1 << 96, (1 << 128) - 1, 1 << 128, (1 << 160) - 1, 1 << 160, (1 << 255) - 1, 1 << 255, M - 1]
S = [0, 1, -1, 1 << 64, -(1 << 64), (1 << 127) - 1, -((1 << 127) - 1), -(1 << 127), (1 << 127) - 2]
F = [0, 1, 100, 500, 3000, 10000, 999999, 1000000]
RM = [1, -1, 2, -2, 10 ** 6, -10 ** 6, 1 << 64, -(1 << 64), 1 << 128, -(1 << 128), 1 << 160, -(1 << 160),
      (1 << 255) - 1, -((1 << 255) - 1), 0, -(1 << 255)]
INT128 = lambda v: -(1 << 127) <= v < (1 << 127)


def grid():
    g = {fn: [] for fn in range(12)}
    expect = {}
    g[0] = [[t] for t in (R.MAX_TICK + 1, -(R.MAX_TICK + 1), R.MAX_TICK + 2, -(R.MAX_TICK + 2), (1 << 23) - 1, -(1 << 23))]
    g[1] = [[p] for p in P]
    for fn in (2, 3):
        g[fn] = [[a, b, d % M] for a in A for b in A
                 for d in (0, 1, 2, 1 << 96, 1 << 128, M - 1, (a * b >> 256) - 1, a * b >> 256, (a * b >> 256) + 1)]
    for fn in (4, 5): g[fn] = [[a, b, l, r] for a in P for b in P for l in L for r in (0, 1)]
    for fn in (6, 7): g[fn] = [[a, b, s] for a in P for b in P for s in S]
    for fn in (8, 9): g[fn] = [[p, l, a, z] for p in P for l in L for a in A for z in (1, 0)]
    g[10] = [[a, b, l, r, f] for a in P5 for b in P5 for l in L6 for r in RM for f in F]
    full11 = [[x, y] for x in L for y in S + [-x, -x - 1, (1 << 128) - 1 - x, (1 << 128) - x]]
    g[11] = [r for r in full11 if INT128(r[1])]
    sizes = {0: 6, 1: 33, 2: 12 * 12 * 9, 3: 12 * 12 * 9, 4: 33 * 33 * 10 * 2, 5: 33 * 33 * 10 * 2, 6: 33 * 33 * 9,
             7: 33 * 33 * 9, 8: 33 * 10 * 12 * 2, 9: 33 * 10 * 12 * 2, 10: 15 * 15 * 6 * 16 * 8, 11: 10 * 13}
    dropped = {fn: 0 for fn in range(12)}; dropped[11] = len(full11) - len(g[11])
    for fn in range(12):
        expect[fn] = sizes[fn] - dropped[fn]
        assert len(g[fn]) == expect[fn], (fn, len(g[fn]), expect[fn])
    return g, expect, dropped


def forge(env_extra, run_dir, fn):
    env = dict(os.environ, **env_extra)
    t = time.time()
    tf = os.path.join(run_dir, f'forge-f{fn}.time')
    cmd = f'ulimit -v {CAP_KB}; exec /usr/bin/time -v -o {tf} {os.path.join(ROOT, "oracle/foundry/bin/forge")} test --match-test test_vectors -q --offline'
    p = subprocess.run(['bash', '-c', cmd], cwd=os.path.join(ROOT, 'oracle'), env=env, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f'forge failed f{fn}:\n{p.stdout[-3000:]}\n{p.stderr[-3000:]}')
    peak = next((int(l.split(':')[1]) for l in open(tf) if 'Maximum resident' in l), None)
    return time.time() - t, peak


def main():
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    log = open(os.path.join(run_dir, 'run.log'), 'a')
    def say(*a):
        s = ' '.join(str(x) for x in a); print(s, flush=True); log.write(s + '\n'); log.flush()
    g, expect, dropped = grid()
    meta = {}
    for fn in range(12):
        d = os.path.join(IO, f'f{fn}'); os.makedirs(d, exist_ok=True)
        for f in os.listdir(d): os.remove(os.path.join(d, f))
        rows = g[fn]; k = 0
        for c in range(0, len(rows), CHUNK):
            open(os.path.join(d, f'in_{k}.bin'), 'wb').write(b''.join(w(v) for r in rows[c:c + CHUNK] for v in r)); k += 1
        meta[fn] = k
    say('grid', {R.FNS[f][0]: len(g[f]) for f in range(12)}, 'not encodable (dropped)', {R.FNS[f][0]: n for f, n in dropped.items() if n})

    peaks = {}
    for fn in range(12):
        dt, pk = forge({'ORACLE_FN': str(fn), 'ORACLE_DIR': f'grid/f{fn}', 'ORACLE_CHUNKS': str(meta[fn]), 'ORACLE_ARITY': str(R.FNS[fn][1])}, run_dir, fn)
        peaks[R.FNS[fn][0]] = pk
        say('solidity', R.FNS[fn][0], f'{dt:.0f}s', f'peak {pk} KB')
    for fn in range(12):
        for k in range(meta[fn]):
            d = os.path.join(IO, f'f{fn}')
            open(os.path.join(d, f'ref_{k}.bin'), 'wb').write(R.run_rows(fn, open(os.path.join(d, f'in_{k}.bin'), 'rb').read()))
    say('python reference done')
    from pic import Pic, arg_nat_blob, ret_blob
    say('math harness', WASM, hashlib.sha256(open(WASM, 'rb').read()).hexdigest())
    pic = Pic(); cid = pic.install(WASM)
    for fn in range(12):
        for k in range(meta[fn]):
            d = os.path.join(IO, f'f{fn}')
            data = open(os.path.join(d, f'in_{k}.bin'), 'rb').read()
            open(os.path.join(d, f'mo_{k}.bin'), 'wb').write(ret_blob(pic.query(cid, 'run', arg_nat_blob(fn, data))))
    say('motoko done')

    report = {'functions': {}, 'forge_peak_rss_kb': peaks, 'math_harness': hashlib.sha256(open(WASM, 'rb').read()).hexdigest()}
    all_ok = True
    for fn in range(12):
        name, ar = R.FNS[fn][0], R.FNS[fn][1]
        rows = ret = mm = mr = 0; first = None
        for k in range(meta[fn]):
            d = os.path.join(IO, f'f{fn}')
            b = {s: open(os.path.join(d, f'{s}_{k}.bin'), 'rb').read() for s in ('sol', 'mo', 'ref')}
            n = len(b['sol']) // 129
            if len(b['mo']) != len(b['sol']) or len(b['ref']) != len(b['sol']):
                mm += n; first = first or {'chunk': k, 'length': {s: len(v) for s, v in b.items()}}; continue
            inp = open(os.path.join(d, f'in_{k}.bin'), 'rb').read()
            for r in range(n):
                rs = b['sol'][r * 129:(r + 1) * 129]; rows += 1; ret += rs[0] == 1
                for side in ('mo', 'ref'):
                    if b[side][r * 129:(r + 1) * 129] != rs:
                        if side == 'mo': mm += 1
                        else: mr += 1
                        if first is None:
                            first = {'side': side, 'chunk': k, 'row': r,
                                     'input': [hex(int.from_bytes(inp[(r * ar + j) * 32:(r * ar + j + 1) * 32], 'big')) for j in range(ar)],
                                     'sol': rs.hex(), side: b[side][r * 129:(r + 1) * 129].hex()}
        ok = mm == 0 and mr == 0 and rows == expect[fn]
        all_ok &= ok
        report['functions'][name] = {'rows': rows, 'expected_rows': expect[fn], 'returned': ret, 'reverted': rows - ret,
                                     'motoko_mismatch': mm, 'python_mismatch': mr, 'first_mismatch': first, 'pass': ok}
        say(f'{name:28s} rows={rows} (grid {expect[fn]}) returned={ret} reverted={rows - ret} motoko_mismatch={mm} python_mismatch={mr} pass={ok}')
    report['pass'] = all_ok
    json.dump(report, open(os.path.join(run_dir, 'report.json'), 'w'), indent=1)
    say(f'RESULT {"PASS" if all_ok else "FAIL"}: gate 2 grid: {sum(v["rows"] for v in report["functions"].values())} rows; forge peak {max(p for p in peaks.values() if p)} KB')


if __name__ == '__main__':
    main()
