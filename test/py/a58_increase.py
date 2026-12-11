"""increaseLiquidity: add to an existing position, as v3's mint to the same position key.
Lines:
  1 differential against v3-core (oracle/, unmodified UniswapV3Pool, the gate 2 tools): the exchange runs a pool with
    two positions, swaps, and increases of both; the same ops run on v3-core with one holder per position (v3 keys a
    position by owner and range). After every op the pool's sqrtPrice, tick, liquidity, fee growth and DAO part are
    equal; at each increase the amounts used are v3's mint amounts, and the position's liquidity and fees owed (the
    fees earned up to the add, credited to it) are v3's;
  2 the position's basis grows by what was used; no new position is made; an owner at its position cap still increases;
    the same opId replies the same receipt with one row;
  3 under an owner lock the increase works; refused with nothing pulled (balances and rowCount unchanged): a stranger,
    a launch's locked position, deposits paused, a delisted token, a stopped pool;
  4 an upgrade from the previous release (XC_FROM): a position made before it is increased after it; the books equal
    the ledgers.
  XC_WASM=<module> XC_UPGRADE_WASM=<its steady twin> XC_FROM=<previous release> python3 test/py/a58_increase.py <run_dir>"""
import json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gate_g import *
import gate7 as G7
import v3ref as R

for n in ('basis', 'put0', 'put1', 'owed0', 'owed1', 'earned0', 'earned1', 'liquidity', 'used0', 'used1', 'added', 'swapped',
          'amountIn', 'amountOut', 'outcome', 'lock', 'owner', 'fg0', 'fg1', 'dao0', 'dao1', 'tick', 'sqrtPriceX96', 'position'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

E = 10 ** 8
LINES = {}
M = 1 << 256
ROW = 769
IncT = Rec({'position': Nat, 'amount0': Nat, 'amount1': Nat, 'minLiquidity': Nat, 'deadlineSec': Opt(Nat),
            'fromSubaccount': Opt(Blob), 'opId': Opt(Blob)})
BreakerArg = Rec({'ledger': Prin, 'on': Bool, 'reason': Text, 'pool': Opt(Nat), 'launch': Opt(Nat)})


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:700], flush=True)


def wd(v): return (v % M).to_bytes(32, 'big')


def inc(e, u, pos, a0, a1, op=None):
    return e.call(u, e.x, 'increaseLiquidity', (IncT, {'position': pos, 'amount0': a0, 'amount1': a1, 'minLiquidity': 0, 'deadlineSec': [],
                                                       'fromSubaccount': [], 'opId': [] if op is None else [op]}))


def outcome(e, rid):
    o = e.q(e.x, 'getRow', (Nat, rid))[0]['outcome']
    return o[0] if o else None


def v3_run(ops):
    """the ops on v3-core (oracle/test/PoolOracle.t.sol test_pool_ops); one 769-byte row per op"""
    d = os.path.join(ROOT, '.tmp', 'oracle-io', f'a58inc-{os.getpid()}'); os.makedirs(d, exist_ok=True)
    open(os.path.join(d, 'ops.bin'), 'wb').write(b''.join(wd(v) for op in ops for v in op))
    p = subprocess.run([os.path.join(ROOT, 'oracle/foundry/bin/forge'), 'test', '--match-test', 'test_pool_ops', '-q', '--offline'],
                       cwd=os.path.join(ROOT, 'oracle'), env=dict(os.environ, POOL_DIR=d), capture_output=True, text=True)
    if p.returncode: raise SystemExit('forge: ' + p.stdout[-1500:] + p.stderr[-1500:])
    sol = open(os.path.join(d, 'sol.bin'), 'rb').read()
    subprocess.run(['rm', '-rf', d])
    return [sol[r * ROW:(r + 1) * ROW] for r in range(len(ops))]


def word(row, k, signed=False):
    v = int.from_bytes(row[1 + 32 * k:33 + 32 * k], 'big')
    return v - M if signed and v >= M // 2 else v


def snap_pool(e, pid):
    p = e.pool(pid)
    return {'sqrtP': p['sqrtPriceX96'], 'tick': p['tick'], 'liquidity': p['liquidity'], 'fg0': p['fg0'], 'fg1': p['fg1'], 'dao0': p['dao0'], 'dao1': p['dao1']}


def v3_pool(row):
    return {'sqrtP': word(row, 2), 'tick': word(row, 3, True), 'liquidity': word(row, 4), 'fg0': word(row, 5), 'fg1': word(row, 6),
            'dao0': word(row, 7), 'dao1': word(row, 8)}


def sec(e): return e.now() // 10 ** 9


def differential(e, users, t0, t1):
    A, B, T = users[0], users[1], users[2]
    LO, HI, lo, hi = -887220, 887220, -600, 600
    ops, ex = [], []   # v3 ops; after each, what the exchange shows (pool, and for mints the position and amounts)
    r = e.open_pool(A, 3000, 2 ** 96, LO, HI, 1_000 * E, 1_000 * E); e.settle(30, hold=False)
    pa = pos_id(r['ok']); pid = e.q(e.x, 'listPools')[0]['id']
    oc = outcome(e, r['ok']['row'])['added']
    ops.append((9, 3000, 0, 0, 0, 2 ** 96, e.q(e.x, 'getSettings')['daoFeeDen'])); ex.append(('init', None))
    ops.append((0, 1, LO, HI, oc['liquidity'], 0, 0)); ex.append(('mint', (snap_pool(e, pid), e.position(pa), oc)))
    rb = e.add(B, pid, lo, hi, 100 * E, 100 * E); e.settle(30, hold=False)
    pb = pos_id(rb['ok']); oc = outcome(e, rb['ok']['row'])['added']
    ops.append((0, 2, lo, hi, oc['liquidity'], 0, 0)); ex.append(('mint', (snap_pool(e, pid), e.position(pb), oc)))

    def swaps(n):
        for k in range(n):
            z = k % 2 == 0
            tin, tout = (t0, t1) if z else (t1, t0)
            s = e.swap(T, tin, (3 + k) * E, [pid], tout); e.settle(30, hold=False)
            o = outcome(e, s['ok']['row'])
            if not o or 'swapped' not in o: raise SystemExit(f'swap without an outcome: {s}')
            lim = R.MIN_SQRT_RATIO + 1 if z else R.MAX_SQRT_RATIO - 1
            ops.append((3, int(z), lo, hi, o['swapped']['amountIn'], lim, 0)); ex.append(('swap', (snap_pool(e, pid), None, o['swapped'])))

    def increase(u, pos, hid, rng, a0, a1):
        before = e.position(pos)
        ri = inc(e, u, pos, a0, a1); e.settle(30, hold=False)
        if 'ok' not in ri: raise SystemExit(f'increase refused: {ri}')
        o = outcome(e, ri['ok']['row'])['added']
        ops.append((0, hid, rng[0], rng[1], o['liquidity'], 0, 0)); ex.append(('inc', (snap_pool(e, pid), e.position(pos), o, before, ri)))

    swaps(6)
    increase(A, pa, 1, (LO, HI), 50 * E, 50 * E)
    swaps(4)
    lk = e.call(B, e.x, 'lockPosition', (Nat, pb), (Opt(Nat64), [sec(e) + 86_400]), (Opt(Blob), []))
    line(3, 'ok' in lk, f'owner lock on B: {str(lk)[:120]}')
    increase(B, pb, 2, (lo, hi), 20 * E, 20 * E)
    swaps(4)
    increase(A, pa, 1, (LO, HI), 7 * E, 3 * E)
    swaps(2)

    # A58_INC_RANDOM=<n> (the freeze run): n more ops from a fixed seed, each a swap either way of 1 to 40 tokens or an
    # increase of either position by 1 to 60 of each token, checked against v3-core after every op as above
    import random
    rng_ = random.Random(int(os.environ.get('A58_INC_SEED', '20261211')))
    for _ in range(int(os.environ.get('A58_INC_RANDOM', '0'))):
        if rng_.random() < 0.3:
            who_, pos, hid, rr = (A, pa, 1, (LO, HI)) if rng_.random() < 0.5 else (B, pb, 2, (lo, hi))
            increase(who_, pos, hid, rr, rng_.randint(1, 60) * E + rng_.randint(0, E), rng_.randint(1, 60) * E + rng_.randint(0, E))
        else:
            z = rng_.random() < 0.5
            tin, tout = (t0, t1) if z else (t1, t0)
            s = e.swap(T, tin, rng_.randint(1, 40) * E + rng_.randint(0, E), [pid], tout); e.settle(30, hold=False)
            o = outcome(e, s['ok']['row'])
            if not o or 'swapped' not in o: raise SystemExit(f'swap without an outcome: {s}')
            ops.append((3, int(z), lo, hi, o['swapped']['amountIn'], R.MIN_SQRT_RATIO + 1 if z else R.MAX_SQRT_RATIO - 1, 0))
            ex.append(('swap', (snap_pool(e, pid), None, o['swapped'])))

    sol = v3_run(ops)
    bad = []
    for i, (op, (kind, got), row) in enumerate(zip(ops, ex, sol)):
        if row[0] != 1: bad.append(f'op {i} {kind}: v3 reverted'); continue
        if kind == 'init': continue
        pool = got[0]
        if pool != v3_pool(row): bad.append(f'op {i} {kind}: pool {pool} v3 {v3_pool(row)}')
        if kind in ('mint', 'inc'):
            pv, o = got[1], got[2]
            if (o['used0'], o['used1']) != (word(row, 0), word(row, 1)): bad.append(f'op {i} {kind}: used {o["used0"], o["used1"]} v3 {word(row, 0), word(row, 1)}')
            if pv['liquidity'] != word(row, 9): bad.append(f'op {i} {kind}: liquidity {pv["liquidity"]} v3 {word(row, 9)}')
            if (pv['owed0'], pv['owed1']) != (word(row, 12), word(row, 13)): bad.append(f'op {i} {kind}: owed {pv["owed0"], pv["owed1"]} v3 {word(row, 12), word(row, 13)}')
        if kind == 'swap':
            sw = got[2]
            if sw['amountIn'] != op[4]: bad.append(f'op {i}: amountIn')
    incs = [g for k, g in ex if k == 'inc']
    credited = [(g[1]['owed0'], g[1]['owed1']) for g in incs]
    line(1, not bad and len(incs) >= 3 and all(c0 > 0 or c1 > 0 for c0, c1 in credited),
         f'{len(ops)} ops, {len(bad)} differ{": " + "; ".join(bad[:3]) if bad else ""}; fees credited at the increases {credited}')
    # 2: basis grows by what was used; one position each
    for g in incs:
        pv, o, before = g[1], g[2], g[3]
        b0, b1 = before['basis'][0], pv['basis'][0]
        line(2, b1['put0'] == b0['put0'] + o['used0'] and b1['put1'] == b0['put1'] + o['used1'] and pv['id'] == before['id'],
             f'basis {b0["put0"], b0["put1"]} + used {o["used0"], o["used1"]} -> {b1["put0"], b1["put1"]}')
    return pa, pb, pid


def refused(e, u, pos, want, tag, leds):
    b0, rc0 = [e.bal(l, u) for l in leds], e.q(e.x, 'rowCount')
    r = inc(e, u, pos, E, E)
    ok = 'err' in r and want in r['err'] and [e.bal(l, u) for l in leds] == b0 and e.q(e.x, 'rowCount') == rc0
    line(3, ok, f'{tag}: {str(r)[:200]}')


def main(run_dir):
    users = [who(1300 + i) for i in range(8)]
    A, B, T, S, creator, up, buyer, _ = users
    e = GEnv(users, ntokens=2)
    t0, t1 = e.ledgers
    e.activate()
    pa, pb, pid = differential(e, users, t0, t1)

    # 2: no new position; an owner at its cap increases; the opId replay
    na = len(e.q(e.x, 'myPositions', (Prin, A.to_str()), (Opt(Nat), []), (Nat, 100)))
    e.set_settings(maxPositionsPerOwner=1)
    ra = e.add(A, pid, -6000, 6000, E, E)
    ri = inc(e, A, pa, E, E, b'a58-inc-1'); e.settle(30, hold=False)
    rows = e.q(e.x, 'rowCount')
    rr = inc(e, A, pa, E, E, b'a58-inc-1')
    line(2, na == 1 and 'err' in ra and 'too many positions' in ra['err'] and 'ok' in ri and
         len(e.q(e.x, 'myPositions', (Prin, A.to_str()), (Opt(Nat), []), (Nat, 100))) == 1,
         f'positions {na}; a new add at the cap {str(ra)[:100]}; the increase {str(ri)[:100]}')
    line(2, 'ok' in rr and rr['ok']['row'] == ri['ok']['row'] and e.q(e.x, 'rowCount') == rows, f'opId replay row {rr.get("ok", {}).get("row")} vs {ri["ok"]["row"]}')
    e.set_settings(maxPositionsPerOwner=500)

    # 3: refusals, nothing pulled
    leds = [t0, t1]
    refused(e, S, pa, 'not your position', 'a stranger', leds)
    launch_module(e, up)
    lr = e.launch(creator, 'Inc token', 'INC', 10_000)
    lid = lr['ok']['id']
    e.built(lid)
    e.p.advance_time((G7.OPEN_SEC + 1) * 10 ** 9); e.run(4)
    e.buy(buyer, lid, 3 * G7.TARGET, 0)
    e.settle()
    v = e.view(lid)
    if v['stage'] == 'graduated':
        lpos = v['position'][0]
        for u, tag in ((creator, 'the launch creator'), (e.x, 'the exchange itself')):
            if u == e.x: continue
            refused(e, u, lpos, 'not your position', f"a launch's locked position, by {tag}", leds)
        line(3, e.position(lpos)['lock'] == [{'launch': None}], 'the launch position is launch-locked')
    else:
        line(3, False, f'launch did not graduate: {v["stage"]}')
    e.call(GOV, e.x, 'dao_pause', (Bool, True))
    refused(e, A, pa, 'paused', 'deposits paused', leds)
    e.call(GOV, e.x, 'dao_pause', (Bool, False))
    e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': t0.to_str(), 'on': True, 'reason': 'test', 'pool': [pid], 'launch': []}))
    refused(e, A, pa, 'pool stopped', 'a stopped pool', leds)
    e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': t0.to_str(), 'on': False, 'reason': '', 'pool': [pid], 'launch': []}))
    e.list_token(t1, 0, delist=True)
    refused(e, A, pa, 'delisted', 'a delisted token', leds)
    e.list_token(t1, 0)
    line(3, e.books_ok(), 'books equal the ledgers')

    # 4: upgrade from the previous release
    frm = os.environ.get('XC_FROM')
    if not frm:
        line(4, False, 'XC_FROM not set')
    else:
        e2 = Env(2, users, exchange_wasm=frm)
        r = e2.open_pool(A, 3000, 2 ** 96, -887220, 887220, 100 * E, 100 * E); e2.settle(30, hold=False)
        p2 = pos_id(r['ok'])
        e2.stop_upgrade_start()
        before = e2.position(p2)
        ri = inc(e2, A, p2, 10 * E, 10 * E); e2.settle(30, hold=False)
        after = e2.position(p2)
        line(4, 'ok' in ri and after['liquidity'] > before['liquidity'] and after['basis'][0]['put0'] > before['basis'][0]['put0'] and e2.books_ok(),
             f'liquidity {before["liquidity"]} -> {after["liquidity"]}; reply {str(ri)[:100]}; books {e2.books_ok()}')

    os.makedirs(run_dir, exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(run_dir, 'a58_increase.json'), 'w'))
    print('a58_increase:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 4 else 1)


if __name__ == '__main__':
    main(sys.argv[1])
