"""Lessons tests (pass lines: docs/TESTS.md, "Lessons tests").
Rows: the ML lines in docs/TESTS.md. One fresh PocketIC per test.

  python3 test/py/lessons.py <run_dir> <wasm> <test> [<test> ...]
  tests: april_lp april_sandwich blobs refused refused_pull fmt_id argbytes upload
         neg_ticks refusals limit_early inflight_trap (on a plant build)

Each test prints its proofs and one line `RESULT <test> PASS|FAIL ...`; the run ends with
`RESULT PASS|FAIL: k of n lessons tests`."""
import base64, gzip, hashlib, json, os, random, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
from ic.candid import Types, encode
import v3ref as R
import roundref as RR
from v3pool import PoolSim, extreme
from regress import holdings, gains, pos_id, pstr
from load11 import calibrate
import launchwasm as LW

E8 = 10 ** 8
Q96 = 2 ** 96
WasmArg = Rec({'sha256': Blob, 'size': Nat})
LaunchArgs = Rec({'name': Text, 'symbol': Text, 'tokenFee': Nat, 'fromSubaccount': Opt(Blob)})
BuyArgs = Rec({'launch': Nat, 'amountIn': Nat, 'minOut': Nat, 'deadlineSec': Opt(Nat), 'to': Opt(Account), 'fromSubaccount': Opt(Blob)})
SellArgs = Rec({'launch': Nat, 'amount': Nat, 'minOut': Nat, 'deadlineSec': Opt(Nat), 'to': Opt(Account), 'fromSubaccount': Opt(Blob)})
RTS = {'maxLive': '_840817809', 'heap': '_555875341', 'reclaimed': '_3814221704', 'memory': '_4069829730'}


def rts(e):
    e.p.set_anonymous_sender()   # the installer (anonymous on this PocketIC) is the controller
    v = named(decode(bytes(e.pic.query(e.x, '__motoko_runtime_information', enc())))[0]['value'])
    return {k: v.get(h, v.get(k + 'Size')) for k, h in RTS.items()}


def mem_size(e):
    e.p.set_anonymous_sender()
    arg = encode([{'type': Types.Record({'canister_id': Types.Principal}), 'value': {'canister_id': e.x.to_str()}}])
    raw = e.p.update_call_with_effective_principal(None, {'CanisterId': base64.b64encode(e.x.bytes).decode()}, 'canister_status', arg)
    v = named(decode(bytes(raw))[0]['value'])
    return v.get('memory_size', v.get('_1054895615'))


def rows_in(e):
    """ids consumed so far (rowCount = nextId): every row, pull and leg takes one, so an unchanged count
    means nothing was written to the journal"""
    return e.q(e.x, 'rowCount')


def ingress_fee(nbytes):
    """the IC's ingress induction fee on a 13-node subnet: 1.2 M cycles a message plus 2,000 a byte"""
    return 1_200_000 + 2_000 * nbytes


# ── ML-C3, ML-C5, ML-C10: the April LP shape ────────────────────────────────────────────────────

def sim_swap(sim, z, amount, dao_den, fg, dao):
    """exact-input swap with the v3 protocol rule (UniswapV3Pool.swap): the step fee's 1/dao_den leaves
    before fee growth; fee growth += mulDiv(fee, 2^128, L) when L > 0. Returns (res, steps, fg, dao)."""
    limit = extreme(z)
    rem, out = amount, 0
    sp, tick, L = sim.sqrtP, sim.tick, sim.L
    steps = 0
    while rem != 0 and sp != limit:
        tn, init = sim.next_init(tick, z)
        tn = max(R.MIN_TICK, min(R.MAX_TICK, tn))
        pn = R.getSqrtRatioAtTick(tn)
        target = (limit if pn < limit else pn) if z else (limit if pn > limit else pn)
        start = sp
        sp, a_in, a_out, fa = R.computeSwapStep(sp, target, L, rem, sim.fee)
        steps += 1
        rem -= a_in + fa
        out += a_out
        if dao_den > 0:
            d = fa // dao_den; fa -= d; dao[0 if z else 1] += d
        if L > 0:
            fg[0 if z else 1] = (fg[0 if z else 1] + fa * 2 ** 128 // L) % 2 ** 256
        if sp == pn:
            if init:
                n = sim.net[tn]
                L = R.addDelta(L, -n if z else n)
            tick = tn - 1 if z else tn
        elif sp != start:
            tick = R.getTickAtSqrtRatio(sp)
    res = {'inp': amount - rem, 'out': out, 'sqrtP': sp, 'tick': tick, 'L': L}
    return res, steps


def april_lp(e_wasm):
    A, B, C, T = who(800), who(801), who(802), who(803)
    e = Env(2, [A, B, C, T], exchange_wasm=e_wasm)
    e.instant_lane()
    t0, t1 = e.ledgers
    p1, p2, info = [], [], {}

    def books(where):
        e.settle()
        bad = {k: v for k, v in e.books_check().items() if v[0] != v[1]}
        if bad: p1.append(f'books != ledger after {where}: {bad}')

    r = e.open_pool(A, 3000, Q96, -1200, 1200, 50_000 * E8, 50_000 * E8)
    pid = e.q(e.x, 'listPools')[0]['id']
    pos = {A: pos_id(r['ok'])}
    books('open by A')
    for u, lo, hi, a in ((B, -600, 600, 20_000), (C, -60, 60, 5_000)):
        m = e.add(u, pid, lo, hi, a * E8, a * E8); pos[u] = pos_id(m['ok']); books(f'add {lo}..{hi}')
    view = e.pool(pid)
    dao_den = e.q(e.x, 'getSettings')['daoFeeDen']
    sim = PoolSim.from_exchange(view, e.q(e.x, 'poolTicks', (Nat, pid)))
    fg, dao = [view['fg0'], view['fg1']], [view['dao0'], view['dao1']]
    rng = random.Random(20261126)
    S, dirs = 0, [0, 0]
    for k in range(200):
        z = k % 2 == 0
        amt = rng.randint(100 * E8, 2_000 * E8)
        rc = e.swap(T, t0 if z else t1, amt, [pid], t1 if z else t0)
        if 'ok' not in rc: p1.append(f'swap {k} refused: {rc}'); continue
        res, steps = sim_swap(sim, z, amt, dao_den, fg, dao)
        sim.sqrtP, sim.tick, sim.L = res['sqrtP'], res['tick'], res['L']
        S += steps; dirs[0 if z else 1] += 1
        books(f'swap {k}')
        v = e.pool(pid)
        got = (v['sqrtPriceX96'], v['tick'], v['liquidity'], v['fg0'], v['fg1'], v['dao0'], v['dao1'])
        want = (res['sqrtP'], res['tick'], res['L'], fg[0], fg[1], dao[0], dao[1])
        if got != want: p2.append(f'swap {k}: exchange {got}, replay {want}')
    fees = {}
    for u in (A, B, C):   # fees first (collectFees), then all the liquidity (removeLiquidity pays principal and any fee left)
        h = holdings(e, u)
        rc = e.collect(u, pos[u]); e.settle()
        fees[pos[u]] = gains(h, holdings(e, u))
        books(f'collect of {pos[u]}')
        rr = e.remove(u, pos[u]); e.settle()
        if 'ok' not in rr: p1.append(f'remove of {pos[u]} refused: {rr}')
        books(f'removal of {pos[u]}')
        if e.q(e.x, 'myClaims', (Prin, u.to_str())): p1.append(f'claims left for the owner of {pos[u]}')
    w = e.q(e.x, 'openWork')
    if w['legs'] or w['pulls']: p1.append(f'open work after the exit: {w}')
    v = e.pool(pid)
    if v['liquidity'] != 0: p1.append(f'pool liquidity after the exit {v["liquidity"]}')
    P_, B_ = 3, 3
    bound = S * (P_ + 1) + 2 * B_
    resid = (v['reserve0'] - v['dao0'], v['reserve1'] - v['dao1'])
    for i, x in enumerate(resid):
        if not (0 <= x <= bound): p1.append(f'residual token{i} {x} outside [0, {bound}]')
    for k, g in fees.items():
        if g[0] <= 0 or g[1] <= 0: p1.append(f'position {k} collected no fee in a token: {g} (vacuous)')
    if min(dirs) < 90: p1.append(f'directions {dirs}: fewer than 90 swaps one way (vacuous)')
    info.update({'swaps': dirs, 'steps_S': S, 'bound': bound, 'residual': resid, 'dao_fees': (v['dao0'], v['dao1']),
                 'lp_fees': {str(k): x for k, x in fees.items()}})
    return p1, p2, info


# ── ML-C9: the April sandwich shape ─────────────────────────────────────────────────────────────

def april_sandwich(e_wasm):
    LP, X, V = who(810), who(811), who(812)
    e = Env(2, [LP, X, V], exchange_wasm=e_wasm)
    t0, t1 = e.ledgers
    p1, p2 = [], []
    e.open_pool(LP, 3000, Q96, -1200, 1200, 50_000 * E8, 50_000 * E8)
    pid = e.q(e.x, 'listPools')[0]['id']; e.settle()
    cap = e.q(e.x, 'getSettings')['tickCap']
    sim0 = PoolSim.from_exchange(e.pool(pid), e.q(e.x, 'poolTicks', (Nat, pid)))
    hx, hv = holdings(e, X), holdings(e, V)
    rf = e.swap(X, t0, 10_000 * E8, [pid], t1)
    rv = e.swap(V, t0, 5_000 * E8, [pid], t1)
    rx_id = rf['ok']['row'] if 'ok' in rf else None
    rv_id = rv['ok']['row'] if 'ok' in rv else None
    rd = e.q(e.x, 'getRound', (Nat, pid)) if e.has_rounds else []
    in_round = rd[0]['orders'] if rd else []
    try: waiting = e.q(e.x, 'getNextRound', (Nat, pid))['waiting'] if rd else []
    except Exception: waiting = []
    e.p.advance_time(16 * 10 ** 9); e.run(4)
    after1 = e.pool(pid)
    ticks1 = e.q(e.x, 'poolTicks', (Nat, pid))
    e.settle(120)
    got1 = e.bal(t1, X) - hx[1]
    rb = e.swap(X, t1, got1, [pid], t0) if got1 > 0 else {'err': 'front-run gave nothing'}
    e.settle(120)
    gx = gains(hx, holdings(e, X)); gv = gains(hv, holdings(e, V))
    value = gx[0] + gx[1]   # price 1 before the attack
    if value > 0: p1.append(f'attacker gain {value} units at the price before (token0 {gx[0]}, token1 {gx[1]})')
    # proof 2 as ruled 2026-11-26: the victim gets at least roundref's output for the round it was in, with
    # every order of that round in it (the one price for everyone in that round)
    vx = {'id': rx_id, 'z': True, 'gross': 10_000 * E8, 'floor': 0}
    vv = {'id': rv_id, 'z': True, 'gross': 5_000 * E8, 'floor': 0}
    where, expect = 'not in a round', None
    if rv_id is not None and rv_id in in_round:
        where = 'the round with the front-runner'
        sol, _ = RR.clear(sim0.copy(), [o for o in (vx, vv) if o['id'] in in_round], cap)
        expect = next((f['out'] for f in sol['fills'] if f['id'] == rv_id), 0) if sol else 0
    elif rv_id is not None and rv_id in waiting:
        where = 'the next round, opened at the first round\'s cleared price'
        sol1, _ = RR.clear(sim0.copy(), [o for o in (vx, vv) if o['id'] in in_round], cap)
        sp1 = sol1['leg']['sqrtP'] if sol1 and sol1['leg'] else sim0.sqrtP
        if after1['sqrtPriceX96'] != sp1: p2.append(f'the first round cleared at {after1["sqrtPriceX96"]}, roundref {sp1}')
        sim2 = PoolSim.from_exchange(after1, ticks1)
        sol2, _ = RR.clear(sim2, [vv], cap)
        expect = next((f['out'] for f in sol2['fills'] if f['id'] == rv_id), 0) if sol2 else 0
    # the round's output is the row's swap output leg (gate 6 compares the same); the ledger then delivers
    # it less one ledger fee, which is checked to the unit
    vrow = e.q(e.x, 'getRow', (Nat, rv_id))[0] if rv_id is not None else {'legs': []}
    outs = [g for g in vrow['legs'] if g['why'] == 'swap output']
    vout = sum(g['amount'] for g in outs)
    lfee = e.q(t1, 'icrc1_fee')
    if expect is None: p2.append(f'the victim was not in a round (reply {str(rv)[:120]})')
    elif vout < expect: p2.append(f'victim output {vout}, roundref for {where} gives {expect}')
    # one ledger transfer per output leg, each less one ledger fee (a carried order has one leg per round it fills in)
    # a carried order's output is paid once, in one transfer
    if len(outs) != 1: p2.append(f'victim output in {len(outs)} legs; a carried order is paid once')
    unpaid = [(g['amount'], g['state']) for g in outs if not str(g['state']).startswith('paid')]
    if unpaid: p2.append(f'victim output legs not paid: {unpaid}')
    if vout and gv[1] != vout - len(outs) * lfee:
        p2.append(f'victim received {gv[1]} on the ledger for an output of {vout} in {len(outs)} legs (ledger fee {lfee}; expected {vout - len(outs) * lfee})')
    # for information: the victim alone at the price before, less one fee
    sol0, _ = RR.clear(sim0.copy(), [{'id': 1, 'z': True, 'gross': 5_000 * E8, 'floor': 0}], cap)
    alone = sol0['fills'][0]['out'] if sol0 else 0
    need = alone - alone * 3000 // 1_000_000
    return p1, p2, {'attacker_gain_token0': gx[0], 'attacker_gain_token1': gx[1], 'attacker_value': value, 'victim_out': gv[1],
                    'victim_round': where, 'victim_expected_roundref': expect, 'victim_output_leg': vout,
                    'victim_output_legs': [(g['amount'], str(g['state'])) for g in outs],
                    'alone_less_one_fee': {'victim_alone_less_one_fee': need, 'met': gv[1] >= need}, 'victim_alone': alone, 'receipts': [str(x)[:200] for x in (rf, rv, rb)]}


# ── ML-04: caller-sized blobs ───────────────────────────────────────────────────────────────────

def blobs(e_wasm):
    LP, Z = who(820), who(821)
    e = Env(2, [LP], exchange_wasm=e_wasm)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    pid = e.q(e.x, 'listPools')[0]['id']; e.settle()
    big = list(bytes(1_500_000)); bigt = 'a' * 1_500_000
    sa = lambda: e.swap_args(Z, t0, 10 ** 6, [pid], t1)
    cases = {
        'swap fromSubaccount': lambda: e.call(Z, e.x, 'swap', (SwapArgs, {**sa(), 'fromSubaccount': [big]})),
        'swap to': lambda: e.call(Z, e.x, 'swap', (SwapArgs, {**sa(), 'to': [{'owner': Z.to_str(), 'subaccount': [big]}]})),
        'addLiquidity fromSubaccount': lambda: e.call(Z, e.x, 'addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': -600, 'upper': 600, 'amount0': 10 ** 6,
                                                                                         'amount1': 10 ** 6, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': [big]})),
        'removeLiquidity to': lambda: e.call(Z, e.x, 'removeLiquidity', (Nat, 0), (Opt(Nat), []), (Opt(Account), [{'owner': Z.to_str(), 'subaccount': [big]}])),
        'collectFees to': lambda: e.call(Z, e.x, 'collectFees', (Nat, 0), (Opt(Account), [{'owner': Z.to_str(), 'subaccount': [big]}])),
        'takeClaim to': lambda: e.call(Z, e.x, 'takeClaim', (Nat, 0), (Opt(Account), [{'owner': Z.to_str(), 'subaccount': [big]}])),
        'launch name': lambda: e.call(Z, e.x, 'launch', (LaunchArgs, {'name': bigt, 'symbol': 'ABC', 'tokenFee': 10_000, 'fromSubaccount': []})),
        'launch symbol': lambda: e.call(Z, e.x, 'launch', (LaunchArgs, {'name': 'Name', 'symbol': bigt, 'tokenFee': 10_000, 'fromSubaccount': []})),
        'launch fromSubaccount': lambda: e.call(Z, e.x, 'launch', (LaunchArgs, {'name': 'Name', 'symbol': 'ABC', 'tokenFee': 10_000, 'fromSubaccount': [big]})),
        'launchBuy fromSubaccount': lambda: e.call(Z, e.x, 'launchBuy', (BuyArgs, {'launch': 0, 'amountIn': 10 ** 6, 'minOut': 0, 'deadlineSec': [], 'to': [], 'fromSubaccount': [big]})),
        'launchSell fromSubaccount': lambda: e.call(Z, e.x, 'launchSell', (SellArgs, {'launch': 0, 'amount': 10 ** 6, 'minOut': 0, 'deadlineSec': [], 'to': [], 'fromSubaccount': [big]})),
    }
    p1, p2, info = [], [], {}
    r0, m0, n0 = rts(e), mem_size(e), rows_in(e)
    for name, f in cases.items():
        replies = set()
        for _ in range(20):
            try: r = f(); replies.add(('ok' if isinstance(r, dict) and 'ok' in r else 'refused') + ': ' + str(r)[:90])
            except Exception as x: replies.add('rejected: ' + str(x)[:90])
        e.settle(5)
        accepted = [x for x in replies if x.startswith('ok')]
        if accepted: p1.append(f'{name}: accepted ({accepted[0]})')
        info[name] = sorted(replies)[:2]
    r1, m1, n1 = rts(e), mem_size(e), rows_in(e)
    info.update({'rts_before': r0, 'rts_after': r1, 'memory_size': (m0, m1), 'rows': (n0, n1)})
    live = r1['maxLive'] - r0['maxLive'] if r1['reclaimed'] != r0['reclaimed'] else r1['heap'] - r0['heap']
    if live > 2 ** 20: p1.append(f'live heap grew {live} bytes (bound 1 MiB; ' + ('maxLive' if r1['reclaimed'] != r0['reclaimed'] else 'heapSize, no collection in the window') + ')')
    if n1 != n0: p1.append(f'rows {n0} -> {n1}')
    if m1 - m0 > 2 * 2 ** 20: p2.append(f'memory_size grew {m1 - m0} bytes (bound 2 MiB)')
    return p1, p2, info


# ── ML-37: refused requests from a caller with no allowance ─────────────────────────────────────

def refused(e_wasm, n=20_000, amount=1):
    LP = who(830)
    e = Env(2, [LP], exchange_wasm=e_wasm)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    pid = e.q(e.x, 'listPools')[0]['id']; e.settle()
    Z = who(831)
    for l in e.ledgers:   # tokens, no approval
        e.call(MINTER, l, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(Z), 'amount': 10 ** 12, 'fee': [], 'memo': [], 'created_at_time': []}))
    e.settle()
    r0, m0 = rts(e), mem_size(e)
    replies = {}
    t = time.time()
    for k in range(n):
        r = e.swap(Z, t0 if k % 2 else t1, amount, [pid], t1 if k % 2 else t0)
        key = ('ok ' + r['ok']['stage'][:40]) if 'ok' in r else ('err ' + r['err'][:40])
        replies[key] = replies.get(key, 0) + 1
        if k % 5000 == 4999: print(f'  {k + 1} refused requests ({time.time() - t:.0f}s)', flush=True)
    for _ in range(100):   # ten minutes of PocketIC time with the sweeper
        e.p.advance_time(6 * 10 ** 9); e.run(2)
    r1, m1 = rts(e), mem_size(e)
    p1, p2 = [], []
    gc = r1['reclaimed'] != r0['reclaimed']
    per = ((r1['maxLive'] - r0['maxLive']) if gc else (r1['heap'] - r0['heap'])) / n
    if per > 64: p1.append(f'live heap {per:.1f} bytes per refused request (bound 64; ' + ('maxLive' if gc else 'heapSize, no collection in the window') + ')')
    if m1 - m0 > 2 * 2 ** 20: p2.append(f'memory_size grew {m1 - m0} bytes (bound 2 MiB)')
    if not any(k.startswith('err') or 'refused' in k for k in replies): p1.append(f'no request was refused (vacuous): {replies}')
    return p1, p2, {'requests': n, 'amount': amount, 'replies': replies, 'rts_before': r0, 'rts_after': r1, 'memory_size': (m0, m1), 'bytes_per_request': per}


# ── ML-40 and ML-08: caller-sized nats, query tags, argument bytes ──────────────────────────────

def _cost(e, price, f):
    c0 = e.p.get_cycles_balance(e.x)
    try: r = f(); out = ('ok' if isinstance(r, dict) and 'ok' in r else 'refused') + ': ' + str(r)[:120]
    except Exception as x:
        m = str(x)
        out = ('refused by inspect: ' if 'canister_inspect_message explicitly refused' in m else 'rejected: ') + m[:160]
    return c0 - e.p.get_cycles_balance(e.x), out


def fmt_id(e_wasm):
    LP, U = who(840), who(841)
    e = Env(2, [LP, U], exchange_wasm=e_wasm)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12); e.settle()
    price, _ = calibrate(e)
    huge = 2 ** (8 * 200_000) - 1
    nbytes = len(enc((SwapArgs, e.swap_args(U, t0, 10 ** 6, [huge], t1))))
    burnt, out = _cost(e, price, lambda: e.swap(U, t0, 10 ** 6, [huge], t1))
    p1, p2 = [], []
    limit = 2 * 10 ** 9 * price + ingress_fee(nbytes)
    if not out.startswith('refused'): p1.append(f'swap: {out}')   # an #err reply, or refused by inspect before running
    if burnt > limit: p1.append(f'swap burned {burnt} cycles ({burnt / price:.3g} instructions); bound {limit:.4g}')
    try:
        q = e.q(e.x, 'quote', (Prin, t0.to_str()), (Nat, 10 ** 6), (Vec(Nat), [huge]), (Opt(Nat), []))
        qo = str(q)[:120]
        if not (isinstance(q, dict) and 'err' in q): p2.append(f'quote: {qo}')
    except Exception as x:
        qo = 'trap: ' + str(x)[:160]; p2.append(f'quote: {qo}')
    return p1, p2, {'price_cycles_per_instruction': price, 'swap_reply': out, 'swap_cycles': burnt, 'bound_cycles': limit, 'quote_reply': qo, 'arg_bytes': nbytes}


def argbytes(e_wasm):
    LP, U = who(850), who(851)
    e = Env(2, [LP, U], exchange_wasm=e_wasm)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    pid = e.q(e.x, 'listPools')[0]['id']; e.settle()
    price, _ = calibrate(e)
    p1, p2, info = [], [], {'price_cycles_per_instruction': price}
    # (a) a 40,000-byte nat
    big = 2 ** (8 * 40_000) - 1
    nb = len(enc((SwapArgs, e.swap_args(U, t0, big, [pid], t1))))
    c, out = _cost(e, price, lambda: e.swap(U, t0, big, [pid], t1))
    info['a'] = {'reply': out, 'cycles': c, 'arg_bytes': nb}
    if c > 2 * 10 ** 9 * price + ingress_fee(nb): p1.append(f'(a) 40 KB nat: {c} cycles ({c / price:.3g} instructions)')
    # (b) query methods as ingress updates from a non-controller
    for m in ('stateTextPage', 'listPools'):
        args = [(Nat, 0), (Opt(Nat), []), (Nat, 200)] if m == 'stateTextPage' else []
        c, out = _cost(e, price, lambda m=m, args=args: e.call(U, e.x, m, *args))
        info['b ' + m] = {'reply': out, 'cycles': c}
        if m == 'stateTextPage' and not out.startswith('refused by inspect'): p1.append(f'(b) {m} as an update was not refused by inspect: {out[:80]}')
        elif not (out.startswith('rejected') or out.startswith('refused by inspect')): p1.append(f'(b) {m} as an update ran: {out[:80]}')
        elif c > ingress_fee(8): p1.append(f'(b) {m}: {c} cycles before the refusal')
    # (c) a 1,900,000-byte argument
    args = {**e.swap_args(U, t0, 10 ** 6, [pid], t1), 'fromSubaccount': [list(bytes(1_900_000))]}
    nb = len(enc((SwapArgs, args)))
    c, out = _cost(e, price, lambda: e.call(U, e.x, 'swap', (SwapArgs, args)))
    info['c'] = {'reply': out, 'cycles': c, 'arg_bytes': nb}
    if not (out.startswith('rejected') or out.startswith('refused by inspect')): p2.append(f'(c) 1.9 MB argument decoded and answered: {out[:80]}')
    elif c > ingress_fee(nb): p2.append(f'(c) {c} cycles before the refusal (ingress fee {ingress_fee(nb)})')
    return p1, p2, info


# ── ML-30: the module upload against an open reset ──────────────────────────────────────────────

def upload(e_wasm):
    H, X = who(860), who(861)
    APPROVE_MODULES[:] = [hashlib.sha256(_module(30, 2_500_000)).digest(), hashlib.sha256(bytes(random.Random(7).getrandbits(8) for _ in range(3_000))).digest()]
    e = Env(2, [], exchange_wasm=e_wasm)
    APPROVE_MODULES[:] = []
    if LW.pieces_api(e): return upload_pieces(e, H, X)
    w = bytes(random.Random(7).getrandbits(8) for _ in range(3_000))
    sha = hashlib.sha256(w).digest()
    e.call(GOV, e.x, 'dao_launch_wasm', (WasmArg, {'sha256': list(sha), 'size': len(w)}))
    p1, p2, log = [], [], []
    pieces = [(0, w[:1000]), (1000, w[1000:2000]), (2000, w[2000:])]
    i, resends, sent = 0, 0, 0
    while i < len(pieces) and sent < len(pieces) + 3:
        e.call(X, e.x, 'resetLaunchWasmUpload')
        e.call(X, e.x, 'uploadLaunchWasm', (Nat, 0), (Blob, list(bytes(1000))))
        off, b = pieces[i]
        r = e.call(H, e.x, 'uploadLaunchWasm', (Nat, off), (Blob, list(b)))
        sent += 1
        log.append(str(r)[:100])
        if 'ok' in r: i += 1
        else:
            resends += 1
            if 'next piece starts at byte' in r['err']: i = 0   # the honest uploader restarts where the exchange says
    st = e.q(e.x, 'launchWasmUpload')
    ready = st['ready'] or (st['inUse'] and bytes(st['inUse'][0]) == sha)
    if not ready: p1.append(f'not ready after {sent} honest pieces ({resends} refused): {log[-3:]}')
    if st['inUse'] and bytes(st['inUse'][0]) != sha: p2.append('a module other than the approved one is in use')
    return p1, p2, {'honest_pieces_sent': sent, 'refused': resends, 'state': str(st)[:300], 'log': log}


def _module(seed, n):
    r = random.Random(seed)
    return bytes(r.getrandbits(8) for _ in range(n))


def upload_pieces(e, H, X):
    """ML-30 on the pieces interface (docs/TESTS.md, ML-30)."""
    w = _module(30, 2_500_000)
    sha, ps = hashlib.sha256(w).digest(), LW.cut(w)
    e.call(GOV, e.x, 'dao_launch_wasm', LW.arg_of(e, w))
    st0 = e.q(e.x, 'launchWasmUpload')
    p1, p2, log = [], [], []
    if not st0['approved'] or len(st0['held']) != 3: p1.append(f'approval not in force: {str(st0)[:200]}')
    rnd = random.Random(31)

    def attack(k, done=False):
        changed = bytearray(ps[k % 3]); changed[rnd.randrange(len(changed))] ^= 0x40
        for what, b in (('random', bytes(rnd.getrandbits(8) for _ in range(len(ps[k % 3])))), ('one byte changed', bytes(changed))):
            before = e.q(e.x, 'launchWasmUpload')['received']
            try:
                r = e.call(X, e.x, 'uploadLaunchWasm', (Blob, list(b)))
            except Exception as ex:   # refused by inspect before the method runs (E-09)
                if 'inspect' not in str(ex): raise
                r = {'err': 'refused by inspect'}
            after = e.q(e.x, 'launchWasmUpload')['received']
            log.append(f'attacker {what}: {str(r)[:90]}')
            # before completion the reason names the list; after it nothing is approved any more
            if 'err' not in r or (r['err'] != 'refused by inspect' and ('not in the approved module' if not done else 'no module is approved') not in r['err']): p2.append(f'unlisted piece ({what}) not refused: {str(r)[:120]}')
            if after != before: p2.append(f'unlisted piece ({what}) changed bytes held {before} -> {after}')
        held = [i for i, x in enumerate(e.q(e.x, 'launchWasmUpload')['held']) if x]
        if held:   # a listed piece again: "already held", nothing changes
            before = e.q(e.x, 'launchWasmUpload')
            r = e.call(X, e.x, 'uploadLaunchWasm', (Blob, list(ps[held[0]])))
            log.append(f'attacker listed piece {held[0] + 1} again: {str(r)[:90]}')
            if 'ok' not in r or 'already held' not in r['ok']: p2.append(f'a listed piece sent again: {str(r)[:120]}')
            if e.q(e.x, 'launchWasmUpload') != before: p2.append('a listed piece sent again changed the upload')

    honest_refused = 0
    for k, i in enumerate((2, 0, 1)):
        attack(k)
        r = e.call(H, e.x, 'uploadLaunchWasm', (Blob, list(ps[i])))
        log.append(f'honest piece {i + 1}: {str(r)[:90]}')
        if 'ok' not in r: honest_refused += 1
    st_ready = e.q(e.x, 'launchWasmUpload')
    attack(3, done=True)
    st = e.q(e.x, 'launchWasmUpload')
    ready = st_ready['ready'] or (st_ready['inUse'] and bytes(st_ready['inUse'][0]) == sha)
    if honest_refused or not ready: p1.append(f'not ready after the 3 honest pieces ({honest_refused} refused): {log[-4:]}')
    if not st['inUse'] or bytes(st['inUse'][0]) != sha: p1.append(f'inUse is not the approved hash: {str(st)[:200]}')
    return p1, p2, {'honest_refused': honest_refused, 'state': str(st)[:300], 'log': log}


def upload_orders(e_wasm):
    """Any order: each of the 6 orders of 3 pieces, on its own exchange, ends with the same module in use."""
    from itertools import permutations
    w = _module(32, 2_100_000)
    sha = hashlib.sha256(w).digest()
    p1, p2, info = [], [], {}
    for order in permutations(range(3)):
        APPROVE_MODULES[:] = [sha]
        e = Env(2, [], exchange_wasm=e_wasm)
        APPROVE_MODULES[:] = []
        if not LW.pieces_api(e): return ['not the pieces interface'], ['not run'], {}
        e.call(GOV, e.x, 'dao_launch_wasm', LW.arg_of(e, w))
        held, ps = [], LW.cut(w)
        for i in order:   # one piece at a time, reading what is held after each
            r = e.call(who(862), e.x, 'uploadLaunchWasm', (Blob, list(ps[i])))
            if 'ok' not in r: p1.append(f'order {order}: piece refused {str(r)[:100]}')
            held.append(e.q(e.x, 'launchWasmUpload')['held'])
        st = e.q(e.x, 'launchWasmUpload')
        info[str(order)] = {'held_after_each': held[:2], 'inUse': bytes(st['inUse'][0]).hex() if st['inUse'] else None}
        if not st['inUse'] or bytes(st['inUse'][0]) != sha: p1.append(f'order {order}: inUse {str(st)[:160]}')
        if e.q(e.x, 'getLaunchWasmHash') != [list(sha)] and e.q(e.x, 'getLaunchWasmHash') != [sha]: p2.append(f'order {order}: getLaunchWasmHash differs')
        if [sum(h) for h in held[:2]] != [1, 2]: p2.append(f'order {order}: held after each piece {held[:2]}')
    return p1, p2, info


def upload_whole_hash(e_wasm):
    """The whole-module check: the DAO lists module A's pieces under module B's SHA-256. After A's pieces the
    upload is refused at completion and no module is in use. (The plant pieces_skip_whole_hash.py must be red.)"""
    a, b = _module(33, 1_500_000), _module(34, 1_500_000)
    APPROVE_MODULES[:] = [hashlib.sha256(b).digest()]
    e = Env(2, [], exchange_wasm=e_wasm)
    APPROVE_MODULES[:] = []
    if not LW.pieces_api(e): return ['not the pieces interface'], ['not run'], {}
    e.call(GOV, e.x, 'dao_launch_wasm', LW.arg_of(e, a, sha=hashlib.sha256(b).digest()))
    rs = LW.upload(e, who(863), a)
    st = e.q(e.x, 'launchWasmUpload')
    p1, p2 = [], []
    last = rs[-1]
    if 'err' not in last or 'do not make the approved module' not in last['err']: p1.append(f'completion not refused: {str(last)[:160]}')
    if st['inUse']: p1.append(f'a module is in use: {bytes(st["inUse"][0]).hex()} (A is {hashlib.sha256(a).hexdigest()[:16]}, B is {hashlib.sha256(b).hexdigest()[:16]})')
    if st['approved'] or st['ready']: p2.append(f'the inconsistent approval is still in force: {str(st)[:200]}')
    return p1, p2, {'replies': [str(r)[:100] for r in rs], 'state': str(st)[:300]}


# ── batch 2 ─────────────────────────────────────────────────────────────────────────────────────

def _open(e, u, ta, tb, fee, sqrtP, lo, hi, a0, a1):
    return e.call(u, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': ta.to_str(), 'tokenB': tb.to_str(), 'fee': fee, 'sqrtPriceX96': sqrtP}],
                                                       'lower': lo, 'upper': hi, 'amount0': a0, 'amount1': a1, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))


def _out(rc):
    import re as _re
    m = _re.match(r'out (\d+)', rc.get('result', '')) if isinstance(rc, dict) else None
    return int(m.group(1)) if m else None


def neg_ticks(e_wasm):
    """ML-C4"""
    LP, T = who(870), who(871)
    e = Env(3, [LP, T], exchange_wasm=e_wasm)
    e.instant_lane()
    t0, t1, t2 = e.ledgers
    p1, p2 = [], []
    BIG_ = 10 ** 15
    _open(e, LP, t0, t1, 3000, R.getSqrtRatioAtTick(-15350), -30000, 30000, BIG_, BIG_)
    pa = [p for p in e.q(e.x, 'listPools')][0]['id']
    for lo, hi in ((-15420, -15300), (-15480, -15360), (-15360, -15240)):
        r = e.add(LP, pa, lo, hi, BIG_ // 1000, BIG_ // 1000)
        if 'ok' not in r: p1.append(f'add {lo}..{hi}: {r}')
    _open(e, LP, t0, t2, 3000, R.getSqrtRatioAtTick(-150), -30000, 30000, BIG_, BIG_)
    pb = [p['id'] for p in e.q(e.x, 'listPools') if p['id'] != pa][0]
    for lo, hi in ((-120, -60), (-60, 0)):
        r = e.add(LP, pb, lo, hi, BIG_ // 1000, BIG_ // 1000)
        if 'ok' not in r: p1.append(f'add {lo}..{hi}: {r}')
    e.settle()
    cap = e.q(e.x, 'getSettings')['tickCap']
    rng = random.Random(20261127)
    crossings = {}
    plan = [(pa, k % 2 == 0, rng.randint(-15540, -15490) if k % 2 == 0 else rng.randint(-15230, -15180)) for k in range(40)]
    plan += [(pb, False, 30), (pb, True, -150), (pb, False, 30), (pb, True, -150)]
    for k, (pid, z, target) in enumerate(plan):
        view = e.pool(pid)
        ticks = e.q(e.x, 'poolTicks', (Nat, pid))
        sim = PoolSim.from_exchange(view, ticks)
        tok_a, tok_b = (view['token0'], view['token1'])
        tin, tout = (tok_a, tok_b) if z else (tok_b, tok_a)
        limit = R.getSqrtRatioAtTick(target)
        amt = 10 ** 14
        want = sim.swap(z, amt, limit, cap)
        rc = e.swap(T, Principal.from_str(pstr(tin)), amt, [pid], Principal.from_str(pstr(tout)), limit=limit)
        e.settle(5)
        if 'ok' not in rc or want is None: p1.append(f'swap {k}: exchange {str(rc)[:120]}, replay {want}'); continue
        v = e.pool(pid)
        got = (v['sqrtPriceX96'], v['tick'], v['liquidity'], _out(rc['ok']))
        exp = (want['sqrtP'], want['tick'], want['L'], want['out'])
        if got != exp: p1.append(f'swap {k} on pool {pid}: exchange {got}, replay {exp}')
        a, b = view['tick'], v['tick']
        for t, _ in ticks:
            if t < 0 and t % (256 * 60) != 0 and ((z and b < t <= a) or ((not z) and a < t <= b)):
                crossings.setdefault(t, [0, 0])[0 if z else 1] += 1
    neg = [t for t, _ in e.q(e.x, 'poolTicks', (Nat, pa)) + e.q(e.x, 'poolTicks', (Nat, pb)) if t < 0 and t % (256 * 60) != 0 and t not in (-30000,)]
    for t in neg:
        c = crossings.get(t, [0, 0])
        if c[0] < 2 or c[1] < 2: p2.append(f'tick {t} crossed {c} (down, up): fewer than 2 each way')
    return p1, p2, {'swaps': len(plan), 'crossings': {str(k): v for k, v in sorted(crossings.items())}}


def _blocks_touching(e, x):
    """per ledger: blocks whose from or to account is owned by the exchange (decoded by blockcheck.parse)"""
    import blockcheck as BC
    xs = x.to_str()
    return {l.to_str(): sum(1 for b in BC.parse(e, l) if (b['from'] or ('',))[0] == xs or (b['to'] or ('',))[0] == xs) for l in e.ledgers}


def refusals(e_wasm):
    """ML-C6"""
    import regress as RG
    LP, U, Z, W = who(880), who(881), who(882), who(883)
    e = Env(3, [LP, U], exchange_wasm=e_wasm)
    e.instant_lane()
    t0, t1, t2 = e.ledgers
    pid = RG.base_pool(e, LP)
    # a second pool on (t1, t2) whose only position is removed again: it can fill nothing
    r = e.call(LP, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': t1.to_str(), 'tokenB': t2.to_str(), 'fee': 3000, 'sqrtPriceX96': Q96}],
                                                     'lower': -600, 'upper': 600, 'amount0': 10 ** 12, 'amount1': 10 ** 12, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
    p2id = [p['id'] for p in e.q(e.x, 'listPools') if p['id'] != pid][0]
    e.remove(LP, pos_id(r['ok'])); e.settle()
    for u in (Z, W):
        for l in e.ledgers:
            e.call(MINTER, l, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(u), 'amount': 10 ** 14, 'fee': [], 'memo': [], 'created_at_time': []}))
    e.call(W, t0, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(e.x), 'amount': BIG, 'expected_allowance': [], 'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
    e.settle()
    fee = 10_000
    p1, p2, info = [], [], {}

    def snap(u):
        return e.state_hash(), e.q(e.x, 'rowCount'), holdings(e, u), _blocks_touching(e, e.x)

    # (a) entry refusals
    h0, n0, b0, k0 = snap(U)
    q = e.q(e.x, 'quote', (Prin, t0.to_str()), (Nat, 10 ** 10), (Vec(Nat), [pid]), (Opt(Nat), []))
    qo = q['ok']['out'] if 'ok' in q else 0
    cases = {'minOut above the quote': lambda: e.swap(U, t0, 10 ** 10, [pid], t1, min_out=qo + 1),
             'route does not connect': lambda: e.swap(U, t2, 10 ** 10, [pid], t1),
             'zero amount': lambda: e.swap(U, t0, 0, [pid], t1)}
    for name, f in cases.items():
        rc = f()
        info['a ' + name] = str(rc)[:120]
        if 'ok' in rc: p1.append(f'(a) {name}: accepted {str(rc)[:100]}')
    e.settle()
    h1, n1, b1, k1 = snap(U)
    if (h1, n1, b1) != (h0, n0, b0): p1.append(f'(a) state changed: hash same {h1 == h0}, rowCount {n0}->{n1}, balances {gains(b0, b1)}')
    if k1 != k0: p2.append(f'(a) ledger blocks touching the exchange {k0} -> {k1}')
    # (a') the deadline passes while the pull is in flight
    h0, n0, b0, k0 = snap(U)
    # one subnet finishes the pull and the commit in one round, so the pull is held at the ledger (its
    # #hold gate, as gate 4 does) while the clock passes the deadline
    e.call(GOV, t0, 'setGate', (Text, 'd5'), (Bool, False))
    e.call(GOV, t0, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'hold': 'd5'}]))
    m = e.submit(U, e.x, 'swap', (SwapArgs, e.swap_args(U, t0, 10 ** 10, [pid], t1, deadline=5)))
    e.run(3)
    e.p.advance_time(10 * 10 ** 9)
    e.call(GOV, t0, 'setGate', (Text, 'd5'), (Bool, True))
    for _ in range(200):
        if e.status(m) is not None: break
        e.run(1)
    e.call(GOV, t0, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), []))
    rc = e.status(m)
    e.settle()
    h1, n1, b1, k1 = snap(U)
    info["a' reply"] = str(rc)[:200]
    row = e.q(e.x, 'getRow', (Nat, rc['ok']['row'])) if isinstance(rc, dict) and 'ok' in rc else None
    info["a' row"] = str(row)[:300]
    if not (isinstance(rc, dict) and 'ok' in rc and rc['ok']['stage'].startswith('refused: deadline passed')): p1.append(f"(a') not refused for its deadline: {str(rc)[:160]}")
    if h1 != h0: p1.append("(a') state hash changed")
    g = gains(b0, b1)
    if g != [-2 * fee, 0, 0]: p1.append(f"(a') caller change {g}; expected [-{2 * fee}, 0, 0]")
    extra = {k: k1[k] - k0[k] for k in k0}
    if extra.get(t0.to_str()) != 2 or extra.get(t1.to_str()) != 0 or extra.get(t2.to_str()) != 0: p2.append(f"(a') new blocks touching the exchange {extra}; expected 2 on the input token only")
    # (b) a refused pull, proven failed
    h0, n0, b0, k0 = snap(Z)
    rc = e.swap(Z, t0, 10 ** 10, [pid], t1)
    info['b reply'] = str(rc)[:160]
    for _ in range(200):
        if e.q(e.x, 'openWork')['pulls'] == 0: break
        e.p.advance_time(6 * 10 ** 9); e.run(3)
    e.settle()
    h1, n1, b1, k1 = snap(Z)
    if 'ok' in rc and e.q(e.x, 'getRow', (Nat, rc['ok']['row'])): info['b row after'] = str(e.q(e.x, 'getRow', (Nat, rc['ok']['row'])))[:200]
    if h1 != h0 or b1 != b0: p1.append(f'(b) state hash same {h1 == h0}; balances {gains(b0, b1)}')
    if k1 != k0: p2.append(f'(b) ledger blocks touching the exchange {k0} -> {k1}')
    # (c) a two-pool route whose second pool can fill nothing
    h0, n0, b0, k0 = snap(U)
    rc = e.swap(U, t0, 10 ** 10, [pid, p2id], t2)
    info['c reply'] = str(rc)[:160]
    if 'ok' in rc: p1.append(f'(c) accepted: {str(rc)[:100]}')
    e.settle()
    h1, n1, b1, k1 = snap(U)
    if (h1, n1, b1) != (h0, n0, b0): p1.append(f'(c) state changed: hash same {h1 == h0}, rowCount {n0}->{n1}, balances {gains(b0, b1)}')
    if k1 != k0: p2.append(f'(c) ledger blocks touching the exchange {k0} -> {k1}')
    # (d) an add whose second pull is refused
    entry3b = os.environ.get('ML37W_ENTRY') == '1'
    if entry3b:
        # under 3b an add without an allowance on its second token is refused at entry, so the allowance is there at
        # entry and set to 0 while the first pull is held at the ledger: the second pull is refused by the ledger
        e.call(W, t1, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(e.x), 'amount': BIG, 'expected_allowance': [], 'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
        e.settle()
    h0, n0, b0, k0 = snap(W)
    k0_len1 = None
    if entry3b:
        import blockcheck as BC
        k0_len1 = len(e.blocks(t1))
        e.call(GOV, t0, 'setGate', (Text, 'd6'), (Bool, False))
        e.call(GOV, t0, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'hold': 'd6'}]))
        md = e.submit(W, e.x, 'addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': -600, 'upper': 600, 'amount0': 10 ** 10, 'amount1': 10 ** 10,
                                                        'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
        e.run(3)
        e.call(W, t1, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(e.x), 'amount': 0, 'expected_allowance': [], 'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
        info['d allowance on token1 while held'] = e.q(t1, 'icrc2_allowance', (Rec({'account': Account, 'spender': Account}), {'account': acct(W), 'spender': acct(e.x)}))['allowance']
        e.call(GOV, t0, 'setGate', (Text, 'd6'), (Bool, True))
        for _ in range(200):
            if e.status(md) is not None: break
            e.run(1)
        e.call(GOV, t0, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), []))
        rc = e.status(md)
    else:
        rc = e.add(W, pid, -600, 600, 10 ** 10, 10 ** 10)
    info['d reply'] = str(rc)[:200]
    for _ in range(200):
        if pl_open(e.q(e.x, 'openWork')) == (0, 0): break
        e.p.advance_time(6 * 10 ** 9); e.run(3)
    e.settle()
    h1, n1, b1, k1 = snap(W)
    g = gains(b0, b1)
    if h1 != h0: p1.append('(d) state hash changed')
    if not entry3b and (g[0] != -2 * fee or g[1] != 0 or g[2] != 0): p1.append(f'(d) caller change {g}; expected [-{2 * fee}, 0, 0]')
    if entry3b:
        import blockcheck as BC
        if g != [-2 * fee, -fee, 0]: p1.append(f'(d) caller change {g}; expected [-{2 * fee}, -{fee}, 0] (the token1 fee is for the approve the caller sent)')
        xs = e.x.to_str()
        t1_new = [BC.val(b['block']) for b in e.blocks(t1)][k0_len1:]
        def owner(a): return (BC.acct_of(a) or ('',))[0] if a is not None else ''
        own = [v for v in t1_new if v.get('btype') == '2approve' and owner(v.get('tx', {}).get('from')) == W.to_str()
               and owner(v.get('tx', {}).get('spender')) == xs and owner(v.get('tx', {}).get('to')) != xs]
        info['d token1 blocks after the snapshot'] = str(t1_new)[:300]
        if len(t1_new) != 1 or len(own) != 1: p1.append(f'(d) token1 blocks after the snapshot: {str(t1_new)[:200]}; expected one approve by the caller with the exchange as spender')
        drow = e.q(e.x, 'getRow', (Nat, rc['ok']['row'])) if isinstance(rc, dict) and 'ok' in rc else []
        dpulls = e.q(e.x, 'getPulls', (Nat, rc['ok']['row'])) if drow else []
        info['d row'] = str(drow)[:300]; info['d pulls'] = str(dpulls)[:300]
        if not drow: p1.append(f'(d) did not pass entry: {str(rc)[:160]}')
        else:
            if not any(pstr(x['token']) == t1.to_str() and x['state'].startswith('failed') for x in dpulls): p1.append(f'(d) the token1 pull did not fail: {str(dpulls)[:200]}')
            if not drow[0]['stage'].startswith('refused'): p1.append(f"(d) row stage {drow[0]['stage']}")
        if pl_open(e.q(e.x, 'openWork')) != (0, 0): p1.append(f"(d) open work left {pl_open(e.q(e.x, 'openWork'))}")
    extra = {k: k1[k] - k0[k] for k in k0}
    if extra.get(t0.to_str()) != 2 or extra.get(t1.to_str()) != 0 or extra.get(t2.to_str()) != 0: p2.append(f'(d) new blocks touching the exchange {extra}; expected 2 on token0 only')
    info['d change'] = g
    return p1, p2, info


def limit_early(e_wasm):
    """ML-C8"""
    LP, U = who(890), who(891)
    e = Env(2, [LP, U], exchange_wasm=e_wasm)
    e.instant_lane()
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -1200, 1200, 50_000 * E8, 50_000 * E8)
    pid = e.q(e.x, 'listPools')[0]['id']; e.settle()
    cap = e.q(e.x, 'getSettings')['tickCap']
    v0 = e.pool(pid)
    sim = PoolSim.from_exchange(v0, e.q(e.x, 'poolTicks', (Nat, pid)))
    limit = R.getSqrtRatioAtTick(-10)   # about 430 x 10^8 of input reaches it
    amt = 1_000 * E8
    want = sim.swap(True, amt, limit, cap)
    rc = e.swap(U, t0, amt, [pid], t1, limit=limit)
    p1, p2 = [], []
    if 'ok' not in rc: return [f'refused: {rc}'], ['not run'], {}
    r = rc['ok']
    v1 = e.pool(pid)
    used = v1['reserve0'] - v0['reserve0']
    ret = sum(g['amount'] for g in r['legs'] if pstr(g['token']) == t0.to_str())
    pulled = sum(x['amount'] for x in e.q(e.x, 'getPulls', (Nat, r['row'])))
    if r['stage'] not in ('committed', 'done'): p1.append(f'stage {r["stage"]}')
    if pulled != amt: p1.append(f'pulled {pulled} != amountIn {amt}')
    if used + ret != amt: p1.append(f'used {used} + returned {ret} != amountIn {amt}')
    if ret == 0: p1.append('nothing returned: the limit was not reached early (vacuous)')
    if str(ret) not in r['result']: p1.append(f'the receipt does not name the amount returned: "{r["result"]}"')
    if v1['sqrtPriceX96'] != limit: p1.append(f'price after {v1["sqrtPriceX96"]} != limit {limit}')
    if want is None or (want['inp'], want['out']) != (used, _out(r)): p2.append(f'replay used/out {None if want is None else (want["inp"], want["out"])}, exchange {(used, _out(r))}')
    return p1, p2, {'receipt': str(r)[:400], 'used': used, 'returned': ret}


def inflight_trap(e_wasm):
    """ML-21: run on a plant build (test/plants/ml21_trap_after_pull.py)"""
    LP, U = who(895), who(896)
    e = Env(2, [LP, U], exchange_wasm=e_wasm)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    pid = e.q(e.x, 'listPools')[0]['id']; e.settle()
    before = e.q(e.x, 'tokenState', (Prin, t0.to_str()))[0]['inFlight']
    try: rc = str(e.swap(U, t0, 777, [pid], t1))[:200]
    except Exception as x: rc = 'rejected: ' + str(x)[:200]
    for _ in range(20):
        e.p.advance_time(6 * 10 ** 9); e.run(3)
    after = e.q(e.x, 'tokenState', (Prin, t0.to_str()))[0]['inFlight']
    p1 = [] if after == before else [f'inFlight {before} -> {after} after the trapped continuation']
    return p1, [], {'reply': rc, 'inFlight_before': before, 'inFlight_after': after}


def xcall_decode(e_wasm):
    """ML-42: a canister caller's argument is decoded by the exchange, outside inspect"""
    LP, U = who(905), who(906)
    e = Env(2, [LP, U], exchange_wasm=e_wasm)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    pid = e.q(e.x, 'listPools')[0]['id']; e.settle()
    price, _ = calibrate(e)
    e.p.set_anonymous_sender()   # calibrate leaves another sender set; the installer is the anonymous controller
    caller = e.pic.install(os.path.join(ROOT, '.build/caller.wasm'), enc())
    big = 2 ** (8 * 60_000) - 1
    def args(m, amt):
        if m == 'swap': return enc((SwapArgs, e.swap_args(U, t0, amt, [pid], t1)))
        return enc((Prin, t0.to_str()), (Nat, amt), (Vec(Nat), [pid]), (Opt(Nat), []))
    def hit(m, amt):
        raw = args(m, amt)
        e.settle(); c0 = e.p.get_cycles_balance(e.x)
        r = e.call(U, caller, 'forward', (Prin, e.x.to_str()), (Text, m), (Blob, raw))
        r = {('reply' if k == f'_{idl_hash("reply")}' else 'reject' if k == f'_{idl_hash("reject")}' else k): v for k, v in r.items()}
        ins = (c0 - e.p.get_cycles_balance(e.x)) / price
        return ins, ('reject: ' + r['reject'][:120]) if 'reject' in r else ('reply: ' + str([named(x['value']) for x in decode(bytes(r['reply']))])[:120]), len(raw)
    p1, p2, info = [], [], {'price_cycles_per_instruction': price}
    for m in ('swap', 'quote'):
        ci, cr, _ = hit(m, 10 ** 6)
        h0, n0 = e.state_hash(), e.q(e.x, 'rowCount')
        bi, br, size = hit(m, big)
        h1, n1 = e.state_hash(), e.q(e.x, 'rowCount')
        info[m] = {'control_instructions': ci, 'control': cr, 'big_instructions': bi, 'big': br, 'arg_bytes': size}
        if bi > 100 * ci + 10 ** 8: p1.append(f'{m}: {bi:.3e} instructions for a {size}-byte argument (bound {100 * ci + 10 ** 8:.3e}; control {ci:.3e})')
        told_err = br.startswith('reject') or "'err'" in br or '"err"' in br
        if not told_err: p2.append(f'{m}: the caller was not told an error: {br}')
        if (h1, n1) != (h0, n0): p2.append(f'{m}: state changed (hash same {h1 == h0}, rowCount {n0}->{n1})')
    return p1, p2, info


def refused_windows(e_wasm, amount=1, n=20_000, windows=3):
    """ML-37w"""
    LP = who(832)
    e = Env(2, [LP], exchange_wasm=e_wasm)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    pid = e.q(e.x, 'listPools')[0]['id']; e.settle()
    Z = who(833)
    for l in e.ledgers:
        e.call(MINTER, l, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(Z), 'amount': 10 ** 15, 'fee': [], 'memo': [], 'created_at_time': []}))
    e.settle()
    h0, c0 = e.state_hash(), e.q(e.x, 'rowCount')
    try: j0 = e.q(e.x, 'getJournal')     # builds with journal retention; earlier builds have no getJournal
    except Exception: j0 = None
    rows, ends, replies = [], [], {}
    t = time.time()
    for w in range(windows):
        for k in range(n):
            r = e.swap(Z, t0 if k % 2 else t1, amount, [pid], t1 if k % 2 else t0)
            key = ('ok ' + r['ok']['stage'][:40]) if 'ok' in r else ('err ' + r['err'][:40])
            replies[key] = replies.get(key, 0) + 1
            if 'ok' in r: rows.append(r['ok']['row'])
        for _ in range(100):
            e.p.advance_time(6 * 10 ** 9); e.run(2)
        ends.append({'memory_size': mem_size(e), 'rts': rts(e), 'rowCount': e.q(e.x, 'rowCount'), 'open': e.q(e.x, 'openWork')})
        print(f'  window {w + 1}: {ends[-1]} ({time.time() - t:.0f}s)', flush=True)
    p1, p2, info = [], [], {'amount': amount, 'replies': replies, 'windows': ends}
    if amount == 1:
        if (e.state_hash(), e.q(e.x, 'rowCount')) != (h0, c0): p1.append(f'state changed: rowCount {c0} -> {e.q(e.x, "rowCount")}')
        if set(replies) != {'err nothing to fill at this price'}: p1.append(f'not every request was refused at entry: {replies}')
    elif os.environ.get('ML37W_ENTRY') == '1':
        # under the payability check (docs/TESTS.md, ML-37w): the caller with a balance and no allowance is refused at entry,
        # before anything is written
        bad = {r: c for r, c in replies.items() if not r.startswith('err allowance on ')}
        if bad: p1.append(f'not every request was refused at entry for its allowance: {bad}')
        if (e.state_hash(), e.q(e.x, 'rowCount')) != (h0, c0): p1.append(f'state changed: rowCount {c0} -> {e.q(e.x, "rowCount")}')
        if j0 is not None:
            j1 = e.q(e.x, 'getJournal')
            info['journal'] = {'before': {k: j0[k] for k in ('rows', 'pulls', 'legs', 'forgotten')}, 'after': {k: j1[k] for k in ('rows', 'pulls', 'legs', 'forgotten')}}
            if info['journal']['before'] != info['journal']['after']: p1.append(f'journal changed: {info["journal"]}')
        if e.q(e.x, 'openWork')['pulls'] != 0: p1.append(f'pulls open: {e.q(e.x, "openWork")}')
    else:
        k = 0
        while e.q(e.x, 'openWork')['pulls'] > 0 and k < 2000:
            e.p.advance_time(6 * 10 ** 9); e.run(2); k += 1
        info['sweep_rounds'] = k
        if len(rows) != windows * n: p1.append(f'{len(rows)} rows of {windows * n} accepted: {replies}')
        sample = random.Random(20261128).sample(rows, min(600, len(rows)))
        if j0 is None:
            bad = [(i, (e.q(e.x, 'getRow', (Nat, i)) or [{}])[0].get('stage')) for i in sample]
            bad = [b for b in bad if b[1] != 'refused: payment did not arrive']
            if bad: p1.append(f'{len(bad)} of {len(sample)} sampled rows not refused for payment: {bad[:5]}')
        else:
            # with journal retention (docs/TESTS.md, ML-37w): a request that moved no money leaves nothing
            j1 = e.q(e.x, 'getJournal')
            info['journal'] = {'before': {k: j0[k] for k in ('rows', 'pulls', 'legs', 'forgotten')}, 'after': {k: j1[k] for k in ('rows', 'pulls', 'legs', 'forgotten')}}
            live = [i for i in sample if e.q(e.x, 'getRow', (Nat, i))]
            if live: p1.append(f'{len(live)} of {len(sample)} sampled rows still answer: {live[:5]}')
            if j1['forgotten'] - j0['forgotten'] != windows * n: p1.append(f'forgotten grew by {j1["forgotten"] - j0["forgotten"]}, not {windows * n}')
            if (j1['rows'], j1['pulls']) != (j0['rows'], j0['pulls']): p1.append(f'journal rows/pulls {j0["rows"]}/{j0["pulls"]} -> {j1["rows"]}/{j1["pulls"]}')
        if e.q(e.x, 'openWork')['pulls'] != 0: p1.append(f'pulls still open after {k} rounds: {e.q(e.x, "openWork")}')
    grow = ends[-1]['memory_size'] - ends[0]['memory_size']
    if grow > 2 * 2 ** 20: p2.append(f'memory_size grew {grow} bytes from the end of window 1 to the end of window {windows} (bound 2 MiB)')
    if j0 is not None and amount != 1:
        # the same bound under 3b: a request refused at entry keeps nothing
        per = (ends[-1]['rts']['heap'] - ends[0]['rts']['heap']) / ((windows - 1) * n)
        info['heap_bytes_per_request'] = round(per, 2)
        if per > 64: p2.append(f'heap grew {per:.1f} bytes per request from the end of window 1 to the end of window {windows} (bound 64)')
    return p1, p2, info


def trap_in_clear(e_wasm):
    """ML-10: run on the plant build (test/plants/ml10_trap_in_clear.py): the fee-500 pool's clear traps"""
    import gate_g as GG
    from load11 import open_pair, pool_of
    users = [who(920 + i) for i in range(10)]
    lp, up, creator, buyer = users[:4]
    traders = users[4:]
    os.environ['XC_WASM'] = e_wasm
    e = GG.GEnv(users, ntokens=3)
    t0, t1, t2 = e.ledgers
    for (a, b, fee, w) in ((t0, t1, 3000, 887220), (t0, t1, 500, 887270), (t1, t2, 3000, 887220), (t0, t2, 3000, 887220)):
        r = open_pair(e, lp, a, b, fee, -w, w, 10_000 * E8, 10_000 * E8)
        if 'ok' not in r: return [f'open {fee}: {r}'], ['not run'], {}
    pools = {(p['fee'], pstr(p['token0']), pstr(p['token1'])): p['id'] for p in e.q(e.x, 'listPools')}
    trapped = [pid for (fee, _, _), pid in pools.items() if fee == 500][0]
    e.settle()
    GG.launch_module(e, up)
    lr = e.launch(creator, 'Trap test', 'TRAP', 10_000)
    if 'ok' not in lr: return [f'launch {lr}'], ['not run'], {}
    lid = lr['ok']['id']
    b = e.buy(buyer, lid, 5 * E8)
    orders = {}
    for (fee, a, bb), pid in pools.items():
        ta, tb = Principal.from_str(a), Principal.from_str(bb)
        for k in range(2):
            u = traders[(len(orders)) % len(traders)]
            r = e.swap(u, ta, 1_500 * E8, [pid], tb, deadline=86_400)
            orders.setdefault(pid, []).append((u, ta, r))
    p1, p2 = [], []
    info = {'trapped_pool': trapped, 'buy': str(b)[:160], 'order_replies': {pid: [str(r)[:100] for _, _, r in v] for pid, v in orders.items()}}
    for pid, v in orders.items():
        for _, _, r in v:
            if not (isinstance(r, dict) and 'ok' in r and r['ok']['stage'].startswith('in round')): p1.append(f'order on pool {pid} not in a round: {str(r)[:120]}')
    due0 = {pid: rd[0]['dueAt'] for pid, rd in ((pid, e.q(e.x, 'getRound', (Nat, pid))) for pid in pools.values()) if rd}
    due = max(list(due0.values()) + [e.now()])
    e.p.set_time(max(e.now(), due + 10 ** 9))
    for _ in range(3):
        e.p.advance_time(10 ** 9); e.run(1)
    # A round that was due is cleared when it is gone, or when the round open on its pool is a subsequent one: with
    # carry a large order's rest past the round's band carries into the pool's next round
    def still_due(pid):
        rd = e.q(e.x, 'getRound', (Nat, pid))
        return bool(rd) and pid in due0 and rd[0]['dueAt'] == due0[pid]
    left = {pid: still_due(pid) for pid in pools.values()}
    info['next_rounds'] = {pid: [r['dueAt'] for r in e.q(e.x, 'getRound', (Nat, pid))] for pid in pools.values()}
    stage = e.view(lid)['stage']
    info.update({'rounds_left_after_3_ticks': left, 'launch_stage': stage})
    for pid, open_ in left.items():
        if pid != trapped and open_: p1.append(f'round of pool {pid} not cleared within 3 ticks')
    if stage.startswith('opening'): p1.append(f'opening not settled within 3 ticks: {stage}')
    if not left[trapped]: p2.append('the trapped round is gone (the plant did not hold it)')
    if not e.books_ok(): p2.append(f'books {e.books_check()}')
    # the cancel is immediate once the trapped round is a full
    # round period past its due time; the clock is moved there first
    rs_ = e.q(e.x, 'getSettings')['roundSec']
    rd_ = e.q(e.x, 'getRound', (Nat, trapped))
    if rd_: e.p.set_time(max(e.now(), rd_[0]['dueAt'] + (rs_ + 2) * 10 ** 9)); e.run(3)
    for u, ta, r in orders[trapped]:
        if not (isinstance(r, dict) and 'ok' in r): continue
        c = e.call(u, e.x, 'cancelOrder', (Nat, r['ok']['row']))
        back = sum(g['amount'] for g in c.get('ok', {}).get('legs', []) if pstr(g['token']) == ta.to_str()) if isinstance(c, dict) else 0
        if back != 1_500 * E8: p2.append(f'cancel of row {r["ok"]["row"]}: input back {back}, reply {str(c)[:120]}')
    return p1, p2, info


TESTS = {'april_lp': april_lp, 'april_sandwich': april_sandwich, 'blobs': blobs, 'refused': refused, 'fmt_id': fmt_id,
         'refused_pull': lambda w: refused(w, amount=10 ** 6), 'argbytes': argbytes, 'upload': upload, 'upload_orders': upload_orders, 'upload_whole_hash': upload_whole_hash,
         'neg_ticks': neg_ticks, 'refusals': refusals, 'limit_early': limit_early, 'inflight_trap': inflight_trap,
         'xcall_decode': xcall_decode, 'refused_windows': refused_windows,
         'refused_pull_windows': lambda w: refused_windows(w, amount=10 ** 6), 'trap_in_clear': trap_in_clear}

if __name__ == '__main__':
    run_dir, wasm, names = sys.argv[1], sys.argv[2], sys.argv[3:]
    os.makedirs(run_dir, exist_ok=True)
    out, ok = {}, 0
    for n in names:
        t = time.time()
        try: p1, p2, info = TESTS[n](wasm)
        except Exception as x:
            import traceback; p1, p2, info = [f'harness error: {x}'], ['not run'], {'trace': traceback.format_exc()[-1500:]}
        good = not p1 and not p2
        ok += good
        out[n] = {'pass': good, 'proof1': p1, 'proof2': p2, 'info': info, 'seconds': round(time.time() - t, 1)}
        print(f'RESULT {n} {"PASS" if good else "FAIL"} ({time.time() - t:.0f}s) proof1 {p1[:3]} proof2 {p2[:3]}', flush=True)
        json.dump(out, open(os.path.join(run_dir, 'lessons.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if ok == len(names) else "FAIL"}: {ok} of {len(names)} lessons tests')
    sys.exit(0 if ok == len(names) else 1)
