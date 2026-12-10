"""The standing fee, computed by hand from the rule in: the reserve of an execution
of gross g is ceil(g x standingFeeBps / 10,000) when the rate is above 0, and 0 at rate 0; its input is x = g - reserve;
its fee is reserve - floor(reserve x returned / x), with returned = x - used. Every expected fee here is computed in
this file from that rule, never read back from the module.

  python3 test/py/standing_fee.py <case> <run_dir>      case: one_unit | free | by_hand"""
import os, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import standingx as SX
import v3ref as V

LP, U = who(7101), who(7102)


def ceil_div(a, b): return (a + b - 1) // b


# F3 and F4 (option B): a pool where one unit of token0 pays out (about 1,000 token1 per token0), so
# their smallest amounts reach an execution; the rounding under test depends on the gross, not on the price
TICK_PAYS = 69_060


def world(bps, tick=0):
    # ledger fee 0: the amounts here (1 to 10,001) test the standing fee's rounding, not the ledger fee floor, which
    # refuses amounts at or below the ledger fee at entry (tested on fee-bearing ledgers elsewhere)
    e = Env(2, [LP, U], fee=0)
    e.set_settings(standingFeeBps=bps)
    T = e.ledgers
    r = e.call(LP, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': T[0].to_str(), 'tokenB': T[1].to_str(), 'fee': 3000,
                                                                         'sqrtPriceX96': V.getSqrtRatioAtTick(tick)}],
                                                   'lower': -887220, 'upper': 887220, 'amount0': 10 ** 13, 'amount1': 10 ** 13,
                                                   'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
    assert 'ok' in r, r
    e.settle()
    pid = e.q(e.x, 'listPools')[0]['id']
    for _ in range(60):                       # an hour, so the pool's average exists before any order
        e.p.advance_time(60 * 10 ** 9); e.run(3)
    e.settle()
    return e, pid


def dao(e, tk):
    return dict((pstr(k), v) for k, v in e.q(e.x, 'daoBookView')).get(pstr(tk), 0)


def books_red(e):
    return [(t[:5], v[0], v[1]) for t, v in e.books_check().items() if v[0] != v[1]]


def run_until_ended(e, oids, limit=200):
    for _ in range(limit):
        if all(not SX.get(e, o)['state'].startswith('active') for o in oids): break
        e.p.advance_time(5 * 10 ** 9); e.run(3)
    e.settle()


# an amount whose output is 0 on the case's pool is refused at placement (F3: 1; F4: 2, and 3, which keeps 2 after
# its 1-unit reserve, and 2 units pay 0 on this pool at fee 3000)
REFUSED_AT_PLACEMENT = {'free': {1}, 'by_hand': {2, 3}}
BELOW_OUT = 'an output at or below the ledger fee cannot be paid'


def at_orders_ruled(e, pid, tin, amounts, refused):
    """at_orders with the amounts in `refused` expected refused at placement with the below-fee output message,
    nothing pulled and books equal; returns (placed, findings)"""
    due = e.now() + 120 * 10 ** 9
    out, bad = [], []
    for g in amounts:
        b0 = e.bal(tin, U)
        r = SX.place(e, U, pid, tin, g, SX.kind_at(due, 1000), keep=False)
        if g in refused:
            e.settle()
            if 'ok' in r: bad.append(f'{g}: accepted, expected refused at placement'); out.append((g, r['ok']['id']))
            elif BELOW_OUT not in str(r): bad.append(f'{g}: refused otherwise: {str(r)[:120]}')
            elif e.bal(tin, U) != b0 or books_red(e): bad.append(f'{g}: refused but balance or books moved')
            continue
        if 'ok' not in r: bad.append(f'{g}: refused at placement: {str(r)[:120]}'); continue
        out.append((g, r['ok']['id']))
    e.settle()
    return out, bad


def at_orders(e, pid, tin, amounts):
    due = e.now() + 120 * 10 ** 9
    out = []
    for g in amounts:
        r = SX.place(e, U, pid, tin, g, SX.kind_at(due, 1000), keep=False)
        assert 'ok' in r, r
        out.append((g, r['ok']['id']))
    e.settle()
    return out


def executions(e, oid):
    xs = []
    for rid in SX.get(e, oid)['rows']:
        x = e.q(e.x, 'standingExec', (Nat, rid))
        if x: xs.append((rid, x[0]))
    return xs


def one_unit_kinds(e, pid, t0, t1, due_sec):
    spot = e.pool(pid)['tick']
    sq = V.getSqrtRatioAtTick
    return [('limit', t1, SX.kind_limit(sq(spot - 120))), ('stop', t0, SX.kind_stop(sq(spot - 120), 300)),
            ('trailing', t0, SX.kind_trailing(50, 300)), ('at', t0, SX.kind_at(e.now() + due_sec * 10 ** 9, 1000))]


def one_unit(run_dir):
    """F2: a 1-unit order of each kind at 10 bps.
    (a) On this module: each is refused at placement with the below-fee output message, nothing pulled, books equal.
    (b) Placed on the previous release's module (XC_FROM), which accepted them, the exchange upgraded to this module
        (XC_WASM) before they fire: each closes "below the ledger fee" with its unit back, used 0, fees 0, no
        execution row; the DAO book and the user's balances unchanged; books equal."""
    res, bad = {}, []
    # (a) this module
    e, pid = world(10)
    p = e.pool(pid); t0, t1 = Principal.from_str(pstr(p['token0'])), Principal.from_str(pstr(p['token1']))
    for name, tin, k in one_unit_kinds(e, pid, t0, t1, 120):
        b0 = e.bal(tin, U)
        r = SX.place(e, U, pid, tin, 1, k)
        e.settle()
        res[f'(a) {name}'] = str(r)[:120]
        if 'ok' in r: bad.append(f'(a) {name}: accepted, expected refused at placement')
        elif BELOW_OUT not in str(r): bad.append(f'(a) {name}: refused otherwise')
        elif e.bal(tin, U) != b0 or books_red(e): bad.append(f'(a) {name}: refused but balance or books moved')
    # (b) carried across the upgrade from the previous release
    src = os.environ.get('XC_FROM')
    if not src:
        bad.append('(b) not run: set XC_FROM to the previous release\'s module (BUILD.md, VERIFICATION.md)')
        res['not as written'] = bad
        res['pass'] = False
        return res
    target = os.environ.get('XC_WASM') or os.path.join(ROOT, '.build/exchange.wasm')
    os.environ['XC_WASM'] = src
    try:
        e, pid = world(10)
    finally:
        os.environ['XC_WASM'] = target
    p = e.pool(pid); t0, t1 = Principal.from_str(pstr(p['token0'])), Principal.from_str(pstr(p['token1']))
    bal0 = {t.to_str(): e.bal(t, U) for t in (t0, t1)}
    placed = []
    for name, tin, k in one_unit_kinds(e, pid, t0, t1, 600):
        r = SX.place(e, U, pid, tin, 1, k)
        if 'ok' in r: placed.append((name, r['ok']['id']))
        else: bad.append(f'(b) {name}: refused on the previous release: {str(r)[:120]}')
    e.settle()
    d0 = {t.to_str(): dao(e, t) for t in (t0, t1)}
    res['(b) upgrade rounds'] = e.stop_upgrade_start(target)
    e.swap(LP, t1, 10 ** 11, [pid], t0); e.settle()                    # up: the trailing orders arm at the high
    for _ in range(30): e.p.advance_time(5 * 10 ** 9); e.run(3)
    e.swap(LP, t0, 4 * 10 ** 11, [pid], t1); e.settle()                # down past spot - 120
    for _ in range(200):
        if all(not SX.get(e, o)['state'].startswith('active') for _, o in placed): break
        e.p.advance_time(10 * 10 ** 9); e.run(3)
    e.settle()
    for name, oid in placed:
        v = SX.get(e, oid)
        xs = executions(e, oid)
        res[f'(b) {name}'] = {'state': v['state'], 'left': v['left'], 'used': v['used'], 'fees': v['fees'], 'returned': v['returned'],
                              'execution rows': [rid for rid, _ in xs]}
        if not ('below the ledger fee' in v['state'] and v['left'] == 0 and v['returned'] == 1 and v['used'] == 0 and v['fees'] == 0
                and not xs):
            bad.append(f'(b) {name}: not closed as written')
    res['(b) DAO book change'] = {k[:5]: dao(e, Principal.from_str(k)) - v for k, v in d0.items()}
    res['(b) user balance change'] = {k[:5]: e.bal(Principal.from_str(k), U) - v for k, v in bal0.items()}
    if len(placed) != 4: bad.append('(b) not all four placed on the previous release')
    if any(res['(b) DAO book change'].values()): bad.append('(b) the DAO book moved')
    if any(res['(b) user balance change'].values()): bad.append('(b) the user\'s balance changed')
    res['books not equal to the ledger'] = books_red(e)
    res['not as written'] = bad
    res['pass'] = not bad and not res['books not equal to the ledger']
    return res


def free(run_dir):
    """F3: at 0 bps every execution reserves 0 and pays 0; the DAO book does not move from standing fees"""
    e, pid = world(0)
    p = e.pool(pid); t0 = Principal.from_str(pstr(p['token0']))
    d0 = dao(e, t0)
    placed, placing = at_orders_ruled(e, pid, t0, [1, 3, 999, 10_001], REFUSED_AT_PLACEMENT['free'])
    run_until_ended(e, [o for _, o in placed])
    res, bad = {'executions': []}, []
    for g, oid in placed:
        for rid, x in executions(e, oid):
            res['executions'].append({'g': g, 'row': rid, 'reserve': x['reserve'], 'input': x['input'], 'used': x['used'], 'fee': x['fee']})
            if x['reserve'] != 0 or x['fee'] != 0 or x['input'] != x['gross']: bad.append(rid)
    used = sum(1 for x in res['executions'] if x['used'] > 0)
    res['DAO book change'] = dao(e, t0) - d0
    res['executions that used input'] = used
    res['books not equal to the ledger'] = books_red(e)
    res['placement'] = placing
    res['pass'] = not bad and not placing and res['DAO book change'] == 0 and used >= 2 and not res['books not equal to the ledger']
    return res


def by_hand(run_dir):
    """F4: at 10 and 100 bps each execution's reserve, input and fee equal the rule computed here"""
    res, ok = {}, True
    for bps in (10, 100):
        e, pid = world(bps)
        p = e.pool(pid); t0 = Principal.from_str(pstr(p['token0']))
        d0 = dao(e, t0)
        placed, placing = at_orders_ruled(e, pid, t0, [2, 3, 999, 1_000, 1_001, 10_001], REFUSED_AT_PLACEMENT['by_hand'])
        run_until_ended(e, [o for _, o in placed])
        rows, bad, fees, full = [], [], 0, 0
        for g, oid in placed:
            for rid, x in executions(e, oid):
                R = ceil_div(x['gross'] * bps, 10_000)
                xin = x['gross'] - R
                returned = xin - x['used']
                want = R - (R * returned) // xin if xin else R
                rows.append({'g': x['gross'], 'row': rid, 'reserve': x['reserve'], 'want reserve': R, 'input': x['input'], 'want input': xin,
                             'used': x['used'], 'fee': x['fee'], 'want fee': want})
                if (x['reserve'], x['input'], x['fee']) != (R, xin, want): bad.append(rid)
                fees += want
                if x['used'] == xin and xin > 0:
                    full += 1
                    if x['fee'] != R: bad.append(rid)
        dd = dao(e, t0) - d0
        res[f'{bps} bps'] = {'executions': rows, 'not as computed': bad, 'fully used': full, 'DAO book change': dd, 'fees computed': fees,
                             'books not equal to the ledger': books_red(e), 'placement': placing}
        ok = ok and not bad and not placing and full >= 4 and dd == fees and not res[f'{bps} bps']['books not equal to the ledger']
    res['pass'] = ok
    return res


if __name__ == '__main__':
    case, run_dir = sys.argv[1], sys.argv[2]
    os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    res = globals()[case](run_dir)
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, f'standing_fee-{case}.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, default=str)[:3000])
    print(f"RESULT {'PASS' if res['pass'] else 'FAIL'}: standing_fee {case}")
