"""The pools-page reads' own cases (docs/TESTS.md, lines 3-1 (c), 3-2, 3-4 and 3-5).

  XC_WASM=<exchange wasm> python3 test/py/pools_reads.py index    <run_dir> [ops=300] [seed=20261501]
  XC_WASM=<exchange wasm> python3 test/py/pools_reads.py paging   <run_dir>
  XC_WASM=<exchange wasm> python3 test/py/pools_reads.py activity <run_dir>
  XC_WASM=<exchange wasm> python3 test/py/pools_reads.py upgrade  <run_dir> <old wasm> [positions for the cost run]

index    5 seeds, each once with no faults and once with the gate 8 faults at 350 per 1,000: adds, partial and full
         removes, collects, small and large swaps on 3 pools at the three fee levels and 6 owners. The checks are
         test/py/pools_check.py's, after every call (3-1 proof 1 and 2, 3-3 proof 1) and at the end (3-3 proof 2).
paging   one owner with maxPositionsPerOwner positions; every cursor and take in {0, 1, 99, 100, 101} (3-2).
activity instant swaps and rounds on one pool over clock moves of 1 h, 24 h, 25 h, 30 d and 31 d (3-4).
upgrade  from <old wasm> with positions, an open round and a graduated launch, to XC_WASM, then to XC_WASM again (3-5);
         with a position count, the initializer's cost at that many positions."""
import json, os, random, re, sys, time
MODE, RUN = sys.argv[1], os.path.abspath(sys.argv[2])
os.makedirs(RUN, exist_ok=True)
if MODE in ('index', 'upgrade'): os.environ['XC_POOLS_CHECK'] = os.path.join(RUN, 'check')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc
import blockcheck as BC
import v3ref as R
import roundref as RR
from v3pool import PoolSim

# a row past its commit: 'committed', or 'done' once every leg is paid (Exchange.mo stageText)
COMMITTED = ('committed', 'done')

E = 10 ** 8
H, D = 3600 * 10 ** 9, 86400 * 10 ** 9
FEES = [(500, 10), (3000, 60), (10000, 200)]
MODES8 = [{'rejectBefore': None}, {'applyThenReject': None}, {'applyThenErr': None}, {'okWithoutApply': None}, {'dupLie': None},
          {'errBusy': None}, {'delay': 3}, {'errGeneric': None}, {'applyThenFalseErr': None}]
METHODS8 = ['icrc2_transfer_from', 'icrc1_transfer', 'icrc3_get_blocks']
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))


def open_full(e, lp, fee, sp, a=5000 * E):
    t0, t1 = e.ledgers[0], e.ledgers[1]
    hi = (887272 // sp) * sp
    return e.call(lp, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': t0.to_str(), 'tokenB': t1.to_str(), 'fee': fee, 'sqrtPriceX96': 2 ** 96}],
                                                       'lower': -hi, 'upper': hi, 'amount0': a, 'amount1': a, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))


def spacing_of(fee): return dict(FEES)[fee]


def quiet(e, most=400):
    """time passes (faults off) until nothing is open and no round is open"""
    for _ in range(most):
        w = e.q(e.x, 'openWork')
        rounds = any(e.q(e.x, 'getRound', (Nat, p['id'])) for p in e.q(e.x, 'listPools'))
        if w['pulls'] == 0 and w['legs'] == 0 and not rounds: return True
        e.p.advance_time(6 * 10 ** 9); e.run(3)
    return False


# ── index (3-1 (c), 3-3) ─────────────────────────────────────────────────────
def index_run(seed, ops, faulty):
    rng = random.Random(seed)
    lp = who(600); owners = [who(601 + i) for i in range(6)]
    e = Env(2, [lp] + owners)
    t0, t1 = e.ledgers
    for fee, sp in FEES:
        r = open_full(e, lp, fee, sp); assert 'ok' in r, r
    pools = {p['id']: p for p in e.q(e.x, 'listPools')}
    if faulty:
        for i, l in enumerate(e.ledgers): e.call(GOV, l, 'setRandomFaults', (Nat, seed + i), (Nat, 350), (Vec(Mode), MODES8), (Vec(Text), METHODS8))
    kinds = {}
    for k in range(ops):
        u = rng.choice(owners); x = rng.random()
        pid = rng.choice(list(pools)); fee = pools[pid]['fee']; sp = spacing_of(fee)
        mine = sorted(xc.POOLS_HOOK.st.model.get(u.to_str(), set()))
        if x < 0.35 or not mine and x < 0.6:
            tick = e.pool(pid)['tick']; c = tick // sp
            y = rng.random()
            if y < 0.2: lo, hi = -(887272 // sp) * sp, (887272 // sp) * sp
            elif y < 0.6: lo, hi = (c - rng.randint(1, 40)) * sp, (c + rng.randint(1, 40)) * sp
            elif y < 0.8: lo, hi = (c + rng.randint(2, 30)) * sp, (c + rng.randint(31, 60)) * sp          # above the price: token0 only
            else: lo, hi = (c - rng.randint(31, 60)) * sp, (c - rng.randint(2, 30)) * sp                  # below: token1 only
            e.add(u, pid, lo, hi, rng.randint(1, 300) * E, rng.randint(1, 300) * E); kind = 'add'
        elif x < 0.5:
            p = rng.choice(mine); v = e.position(p)
            liq = None if (v is None or rng.random() < 0.5) else max(1, v['liquidity'] * rng.randint(1, 99) // 100)
            e.remove(u, p, liq); kind = 'remove'
        elif x < 0.6:
            p = rng.choice(mine) if mine else None
            if p is not None: e.collect(u, p)
            kind = 'collect'
        elif x < 0.9:
            z = rng.random() < 0.5
            e.swap(u, t0 if z else t1, rng.randint(1, 30) * E, [pid], t1 if z else t0); kind = 'swap'
        else:
            z = rng.random() < 0.5
            e.swap(u, t0 if z else t1, rng.randint(100, 400) * E, [pid], t1 if z else t0); kind = 'large'
        kinds[kind] = kinds.get(kind, 0) + 1
        if k % 10 == 9: e.p.advance_time(6 * 10 ** 9); e.run(3)
    if faulty:
        for l in e.ledgers: e.call(GOV, l, 'setRandomFaults', (Nat, 0), (Nat, 0), (Vec(Mode), []), (Vec(Text), []))
    done = quiet(e)
    st = xc.POOLS_HOOK.st
    n_pos = len(st.owner_of)
    xc.POOLS_HOOK.leave()
    p1 = [] if done else [f'work still open after the run: {e.q(e.x, "openWork")}']
    if not e.books_ok(): p1.append(f'books differ {e.books_check()}')
    return {'seed': seed, 'faults': faulty, 'ops': kinds, 'positions_seen': n_pos, 'proof1': p1}


def mode_index(ops, seed, nseeds=5):
    rep = []
    for i in range(nseeds):
        for faulty in (False, True):
            t = time.time()
            r = index_run(seed + i, ops, faulty); r['s'] = round(time.time() - t)
            rep.append(r); print(json.dumps(r, default=str), flush=True)
    H_ = xc.POOLS_HOOK
    p1 = [x for r in rep for x in r['proof1']] + [x for x in H_.findings if 'proof 2' not in x]
    p2 = [x for x in H_.findings if 'proof 2' in x]     # each checker finding names the proof it comes from
    c = H_.counts
    if c['owner_checks'] == 0 or c['position_checks'] == 0 or c['proof2_positions'] == 0: p1.append(f'the checks did not run: {c}')
    return {'runs': rep, 'counts': c, 'findings': H_.findings[:200]}, p1, p2


# ── paging (3-2) ──────────────────────────────────────────────────────────────
def mode_paging():
    from load11 import calibrate
    lp, u = who(620), who(621)
    e = Env(2, [lp, u])
    open_full(e, lp, 3000, 60, 10 ** 6 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    cap = e.q(e.x, 'getSettings')['maxPositionsPerOwner']
    ids = []
    for i in range(cap):
        c = (i % 200) - 100
        r = e.add(u, pid, (c - 1 - i % 7) * 60, (c + 1 + i % 5) * 60, 10 * E, 10 * E)
        n = pos_id(r['ok']) if 'ok' in r else None
        if n is None: return {'made': len(ids)}, [f'add {i} gave no position: {str(r)[:160]}'], []
        ids.append(n)
    over = e.add(u, pid, -600, 600, 10 * E, 10 * E)
    p1, p2 = [], []
    over_txt = str(over)[:200]
    if 'too many positions' not in over_txt: p1.append(f'add past maxPositionsPerOwner ({cap}): {over_txt}')
    cursors = [None] + ids + [x + 1 for x in ids] + [0, ids[-1] + 10 ** 6]
    checked = 0
    for after in cursors:
        for take in (0, 1, 99, 100, 101):
            got = e.q(e.x, 'myPositions', (Prin, u.to_str()), (Opt(Nat), [] if after is None else [after]), (Nat, take))
            g = [v['id'] for v in got]
            want = [x for x in ids if after is None or x > after][:min(take, 100)]
            checked += 1
            if g != want: p1.append(f'after {after} take {take}: {g[:5]}… ({len(g)}) != {want[:5]}… ({len(want)})')
            if len(g) > 100: p2.append(f'after {after} take {take}: {len(g)} > 100')
    price, _ = calibrate(e)
    e.p.set_anonymous_sender()
    caller = e.pic.install(os.path.join(ROOT, '.build/caller.wasm'), enc())
    raw = enc((Prin, u.to_str()), (Opt(Nat), []), (Nat, 101))
    e.settle(); c0 = e.p.get_cycles_balance(e.x)
    r = e.call(u, caller, 'forward', (Prin, e.x.to_str()), (Text, 'myPositions'), (Blob, raw))
    ins = (c0 - e.p.get_cycles_balance(e.x)) / price
    if ins > 2 * 10 ** 8: p2.append(f'myPositions take 101: {ins:.3e} instructions > 2e8')
    return {'positions': len(ids), 'cap': cap, 'over_cap_reply': over_txt, 'queries_checked': checked,
            'instructions_take_101': ins, 'price_cycles_per_instruction': price, 'forward_reply': str(r)[:120]}, p1, p2


# ── activity (3-4) ────────────────────────────────────────────────────────────
def addfees_lp(amt, den, L):
    """the owners' part of a fee paid into the pool by addFees: amt - amt / den, 0 when the growth step is 0"""
    if amt == 0: return 0
    lp = amt - (amt // den if den > 0 else 0)
    return lp if L > 0 and (lp << 128) // L > 0 else 0


def lp_counters(e, pid):
    """the engine's own lifetime counters (lpFeesPaid0, lpFeesPaid1), from stateText's pool tuple"""
    s = e.state_text()
    tup = s[s.index('(') + 1:s.index(')')]
    parts = [x.strip().replace('_', '') for x in tup.split(',')]
    return int(parts[12]), int(parts[13])


def mode_activity():
    lp = who(640); us = [who(641 + i) for i in range(8)]
    e = Env(2, [lp] + us)
    t0, t1 = e.ledgers
    open_full(e, lp, 3000, 60, 10000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    created = e.now()
    st_ = e.q(e.x, 'getSettings'); den, cap = st_['daoFeeDen'], st_['tickCap']
    fees = {l.to_str(): e.q(l, 'icrc1_fee') for l in e.ledgers}
    trades = []        # {t, in0, in1, lp0, lp1 (model), elp0, elp1 (engine), bin0, bin1 (blocks), rows}
    p1, p2 = [], []
    rng = random.Random(20261502)

    def instant(u, z, amt):
        sim = PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))
        q = sim.swap(z, amt, R.MIN_SQRT_RATIO + 1 if z else R.MAX_SQRT_RATIO - 1, cap)
        l0 = lp_counters(e, pid)
        r = e.swap(u, t0 if z else t1, amt, [pid], t1 if z else t0)
        if 'ok' not in r or r['ok']['stage'] not in COMMITTED: p1.append(f'instant swap not committed: {str(r)[:160]}'); return
        l1 = lp_counters(e, pid)
        row = r['ok']
        used = amt - sum(g['amount'] for g in row['legs'] if g['why'] in ('unfilled part', 'refund'))
        if used != q['inp']: p1.append(f'row {row["row"]}: input used {used} != v3pool {q["inp"]}')
        lpm = sum(fa - (fa // den if den else 0) for fa, L in q['steps'] if L > 0)
        trades.append({'t': e.now(), 'in0': used if z else 0, 'in1': 0 if z else used, 'lp0': lpm if z else 0, 'lp1': 0 if z else lpm,
                       'elp0': l1[0] - l0[0], 'elp1': l1[1] - l0[1], 'rows': [row['row']], 'z': {row['row']: z}})

    def a_round(n0, n1):
        orders = []
        sim = PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))
        k = 0
        for _ in range(n0 + n1):
            z = k < n0; k += 1
            u = us[k % len(us)]
            amt = rng.randint(150, 400) * E
            r = e.swap(u, t0 if z else t1, amt, [pid], t1 if z else t0)
            if 'ok' not in r or not r['ok']['stage'].startswith('in round'): p1.append(f'round order not in the round: {str(r)[:160]}'); continue
            orders.append({'id': r['ok']['row'], 'z': z, 'gross': amt, 'floor': 0})
        if not orders: return
        l0 = lp_counters(e, pid)
        due = e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt']
        e.p.set_time(max(e.now(), due) + 10 ** 9); e.run(4)
        if e.q(e.x, 'getRound', (Nat, pid)): p1.append('the round did not clear'); return
        l1 = lp_counters(e, pid)
        sol, removed = RR.clear(sim, orders, cap)
        if sol is None: p1.append('roundref clears nothing'); return
        in0 = in1 = 0; zs = {}
        for o in orders:
            row = e.q(e.x, 'getRow', (Nat, o['id']))[0]; zs[o['id']] = o['z']
            if o['id'] in removed: continue
            fl = next(f for f in sol['fills'] if f['id'] == o['id'])
            used_r = o['gross'] - sum(g['amount'] for g in row['legs'] if g['why'] in ('unfilled part', 'refund'))
            if used_r != fl['fee'] + fl['used']: p1.append(f'row {o["id"]}: input used {used_r} != roundref {fl["fee"] + fl["used"]}')
            if o['z']: in0 += used_r
            else: in1 += used_r
        L = sim.L
        a = addfees_lp(sol['feeA'], den, L) + addfees_lp(sol['dustA'], den, L)
        b = addfees_lp(sol['feeB'], den, L) + addfees_lp(sol['dustB'], den, L)
        lp0, lp1 = (a, b) if sol['zeroIn'] else (b, a)
        trades.append({'t': e.now(), 'in0': in0, 'in1': in1, 'lp0': lp0, 'lp1': lp1, 'elp0': l1[0] - l0[0], 'elp1': l1[1] - l0[1],
                       'rows': [o['id'] for o in orders if o['id'] not in removed], 'z': zs})

    def block_in(by):
        """in-volume per trade from ledger blocks: pull blocks less the blocks of the unfilled and refund legs"""
        for tr in trades:
            v = [0, 0]
            for rid in tr['rows']:
                side = 0 if tr['z'][rid] else 1
                tok = (t0 if side == 0 else t1).to_str()
                for q in e.q(e.x, 'getPulls', (Nat, rid)):
                    v[side] += sum(b['amt'] for b in by.get((q['token'].to_str(), BC.PULL, q['id']), []))
                for g in e.q(e.x, 'getRow', (Nat, rid))[0]['legs']:
                    if g['why'] in ('unfilled part', 'refund') and g['amount'] > 0:
                        bs = by.get((g['token'].to_str(), BC.PAY, g['id']), [])
                        v[side] -= sum(b['amt'] + fees[g['token'].to_str()] for b in bs) if bs else g['amount'] * 10 ** 30
            tr['bin0'], tr['bin1'] = v

    checks = []

    def check(label):
        quiet(e)
        by = {}
        for l in e.ledgers:
            for bl in BC.parse(e, l):
                m = bl['memo']
                if m and len(m) == 11 and m[:2] == b'MX': by.setdefault((l.to_str(), m[2], int.from_bytes(m[3:], 'big')), []).append(bl)
        block_in(by)
        t = e.now(); h, d = t // H, t // D
        inh = [tr for tr in trades if h - 23 <= tr['t'] // H <= h]
        ind = [tr for tr in trades if d - 29 <= tr['t'] // D <= d]
        got = e.q(e.x, 'poolActivity', (Nat, pid))[0]
        m1 = (sum(x['in0'] for x in inh), sum(x['in1'] for x in inh), sum(x['lp0'] for x in ind), sum(x['lp1'] for x in ind))
        m2 = (sum(x['bin0'] for x in inh), sum(x['bin1'] for x in inh), sum(x['elp0'] for x in ind), sum(x['elp1'] for x in ind))
        g = (got['in0_24h'], got['in1_24h'], got['lpFee0_30d'], got['lpFee1_30d'])
        if g != m1: p1.append(f'{label}: poolActivity {g} != receipts and models {m1}')
        if g != m2: p2.append(f'{label}: poolActivity {g} != blocks and engine counters {m2}')
        if got['since'] != (created // H) * H: p2.append(f'{label}: since {got["since"]} != the pool\'s first hour {(created // H) * H}')
        checks.append({'at': label, 'activity': g, 'model': m1, 'blocks_engine': m2, 'trades_24h': len(inh), 'trades_30d': len(ind)})
        print(json.dumps(checks[-1]), flush=True)

    def group(label):
        for _ in range(4): instant(rng.choice(us), rng.random() < 0.5, rng.randint(1, 20) * E)
        a_round(2, 2)
        a_round(3, 0)
        for _ in range(2): instant(rng.choice(us), rng.random() < 0.5, rng.randint(1, 20) * E)
        check(label)

    group('start')
    for label, dt in (('+1 h', H), ('+24 h', 24 * H), ('+25 h', 25 * H), ('+30 d', 30 * D), ('+31 d', 31 * D)):
        e.p.advance_time(dt); e.run(3)
        check(label + ' (before trades)')
        group(label)
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return {'trades': len(trades), 'checks': checks}, p1, p2


# ── upgrade (3-5) ─────────────────────────────────────────────────────────────
def add_launch(e, creator, buyer):
    """a launch on the exchange's first token as quote, run to graduation (the steps of test/py/upgrade_launch.py)"""
    import hashlib
    import launchx as LX
    LX.LEnv.set_settings_f(e, launchQuote=e.ledgers[0].to_str(), graduationTarget=10 ** 10, launchSupply=10 ** 17, openingSec=10, launchFee=E)
    w = open(LX.ME_WASM, 'rb').read()
    LX.LEnv.set_launch_wasm(e, w)
    r = LX.LEnv.launch(e, creator, 'Pool token', 'PLT', 10_000)
    assert 'ok' in r, r
    lid = r['ok']['id']
    for _ in range(200):
        if LX.LEnv.view(e, lid)['stage'] == 'opening round': break
        e.p.advance_time(3 * 10 ** 9); e.run(2)
    e.p.advance_time(11 * 10 ** 9); e.run(4)
    for _ in range(100):
        if LX.LEnv.view(e, lid)['stage'] == 'live': break
        e.p.advance_time(3 * 10 ** 9); e.run(2)
    r = LX.LEnv.buy(e, buyer, lid, 3 * 10 ** 10)
    for _ in range(200):
        if LX.LEnv.view(e, lid)['stage'] == 'graduated': break
        e.p.advance_time(3 * 10 ** 9); e.run(2)
    v = LX.LEnv.view(e, lid)
    return lid, v['stage'], str(r)[:160]


def mode_upgrade(old, nmany):
    from load11 import calibrate
    new = os.environ['XC_WASM']
    p1, p2 = [], []
    hook = xc.POOLS_HOOK
    xc.POOLS_HOOK = None                         # the old build has none of these reads: no checks until the upgrade
    lp = who(660); owners = [who(661), who(662), who(663)]
    e = Env(2, [lp] + owners, exchange_wasm=old)
    t0, t1 = e.ledgers
    r = open_full(e, lp, 3000, 60, 10 ** 5 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    made = {lp.to_str(): [pos_id(r['ok'])]}       # the pool's opening position is one of the old positions too
    for o, n in zip(owners, (1, 3, 40)):
        for i in range(n):
            r = e.add(o, pid, (-10 - i % 9) * 60, (10 + i % 7) * 60, 20 * E, 20 * E)
            made.setdefault(o.to_str(), []).append(pos_id(r['ok']))
    lid, lstage, lbuy = add_launch(e, owners[0], owners[1])
    if lstage != 'graduated': p1.append(f'the launch did not graduate before the upgrade: {lstage} ({lbuy})')
    e.set_settings(maxPositionsPerOwner=40)
    r = e.swap(owners[0], t0, 2000 * E, [pid], t1)
    round_open = r.get('ok', {}).get('stage', '').startswith('in round')
    if not round_open: p1.append(f'no open round before the upgrade: {str(r)[:120]}')
    tu0 = e.now()
    k = e.stop_upgrade_start(wasm=new)
    tu1 = e.now()
    xc.POOLS_HOOK = hook
    st = hook.env(e)
    for o, ids in made.items():
        st.model[o] = set(ids)
        for p in ids: st.owner_of[p] = o; st.old.add(p)
    hook.graduations(st)
    st.old |= st.grad
    if len(st.grad) == 0: p1.append('no graduation position seen after the upgrade')
    for o in list(made) + [e.x.to_str()]: hook.check_owner(st, o)
    for o, ids in made.items():
        for p in ids:
            v = e.position(p)
            if v is None or v['basis']: p1.append(f'old position {p}: basis {v and v["basis"]} (want null)')
    for pv in e.q(e.x, 'listPools'):
        act = e.q(e.x, 'poolActivity', (Nat, pv['id']))
        if not act: p1.append(f'poolActivity has no rings for old pool {pv["id"]}')
        elif not (tu0 // H) * H <= act[0]['since'] <= (tu1 // H) * H: p1.append(f'pool {pv["id"]}: since {act[0]["since"]} is not the upgrade\'s hour ({tu0}..{tu1})')
    # the limit, as positionCount kept it: the owner with 40 is refused, then accepted after one remove
    full = owners[2]
    r = e.add(full, pid, -600, 600, 20 * E, 20 * E)
    if 'too many positions' not in str(r): p2.append(f'owner at the limit not refused: {str(r)[:160]}')
    e.remove(full, made[full.to_str()][0])
    r = e.add(full, pid, -600, 600, 20 * E, 20 * E)
    n = pos_id(r['ok']) if 'ok' in r and r['ok']['stage'] in COMMITTED else None
    if n is None: p2.append(f'owner below the limit again not accepted: {str(r)[:160]}')
    if n is not None and not (e.position(n) or {}).get('basis'): p1.append(f'new position {n} has no basis')
    quiet(e)
    h0 = e.state_hash()
    e.stop_upgrade_start(wasm=new)
    if e.state_hash() != h0: p2.append('a second upgrade to the same build changed stateText')
    hook.full(hook.env(e))
    cost = None
    if nmany:
        xc.POOLS_HOOK = None                     # upgrade_cost runs on the old build first: its docstring's "hook off"
        try: cost = upgrade_cost(old, new, nmany, calibrate)
        finally: xc.POOLS_HOOK = hook
        if cost['instructions'] > 150 * 10 ** 9: p1.append(f'the upgrade at {nmany} positions took {cost["instructions"]:.3e} instructions > 1.5e11')
    p1 += [x for x in hook.findings if 'proof 2' not in x]
    p2 += [x for x in hook.findings if 'proof 2' in x]
    return {'old': old, 'new': new, 'positions': {o[:10]: len(v) for o, v in made.items()}, 'round_open': round_open, 'launch': lstage,
            'stop_rounds': k, 'cost': cost, 'checker': hook.counts}, p1, p2


def upgrade_cost(old, new, n, calibrate):
    """(with the hook off: the old build has none of these reads) n positions on the old build (from 20 owners, sent 500 at a time), then the upgrade; its instructions from the
    cycles it burns at the calibrated price"""
    owners = [who(700 + i) for i in range(max(1, -(-n // 5000)))]
    lp = who(699)
    e = Env(2, [lp] + owners, exchange_wasm=old)
    t0, t1 = e.ledgers
    open_full(e, lp, 3000, 60, 10 ** 5 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.set_settings(maxPositionsPerOwner=5000)
    price, _ = calibrate(e)
    msgs, made = [], 0
    for i in range(n):
        o = owners[i // 5000]
        msgs.append(e.submit(o, e.x, 'addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': (-10 - i % 50) * 60, 'upper': (10 + i % 40) * 60,
                                                                 'amount0': 10 ** 6, 'amount1': 10 ** 6, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []})))
        if len(msgs) == 500 or i == n - 1:
            for _ in range(2000):
                e.run(1)
                left = [m for m in msgs if e.status(m) is None]
                if not left: break
                msgs = left
            msgs = []
    e.settle()
    c0 = e.p.get_cycles_balance(e.x)
    e.p.set_anonymous_sender()
    e.pic.upgrade(e.x, new, e.install_arg())
    c1 = e.p.get_cycles_balance(e.x)
    counted = 0
    for o in owners:
        after = []
        while True:
            pg = e.q(e.x, 'myPositions', (Prin, o.to_str()), (Opt(Nat), after), (Nat, 100))
            counted += len(pg)
            if len(pg) < 100: break
            after = [pg[-1]['id']]
    return {'positions_sent': n, 'positions_indexed_after': counted, 'cycles': c0 - c1, 'instructions': (c0 - c1) / price, 'price': price}


if __name__ == '__main__':
    t = time.time()
    try:
        if MODE == 'index':
            info, p1, p2 = mode_index(int(sys.argv[3]) if len(sys.argv) > 3 else 300, int(sys.argv[4]) if len(sys.argv) > 4 else 20261501,
                                      int(sys.argv[5]) if len(sys.argv) > 5 else 5)
        elif MODE == 'paging': info, p1, p2 = mode_paging()
        elif MODE == 'activity': info, p1, p2 = mode_activity()
        elif MODE == 'upgrade': info, p1, p2 = mode_upgrade(os.path.abspath(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 0)
        else: raise SystemExit(f'unknown mode {MODE}')
    except Exception as ex:
        import traceback; traceback.print_exc()
        info, p1, p2 = {}, [f'exception {type(ex).__name__}: {str(ex)[:300]}'], ['not run']
    json.dump({'info': info, 'proof1': p1, 'proof2': p2}, open(os.path.join(RUN, f'pools-{MODE}.json'), 'w'), indent=1, default=str)
    for x in p1[:60]: print('PROOF1', x)
    for x in p2[:60]: print('PROOF2', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: pools {MODE}; proof1 findings {len(p1)}; proof2 findings {len(p2)}  ({time.time() - t:.0f}s)', flush=True)
