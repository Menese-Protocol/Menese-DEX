"""Gate 9, launch stages: pass line in docs/TESTS.md.

Each stage: a fresh exchange and launch, a request frozen at the stage, stop, upgrade keeping memory,
start, release; after that only time passes (timers finish everything).
  python3 test/py/upgrade_launch.py <run_dir>"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from launchx import *
from upgrade import hold, release
import blockcheck as BC
from xc import pl_open
import curveref as CR

E = 10 ** 8
TARGET, SUPPLY, OPEN_SEC, FEE = 10_000_000_000, 10 ** 17, 10, 10_000


def env():
    users = [who(900 + i) for i in range(6)]
    e = LEnv(users, graduationTarget=TARGET, launchSupply=SUPPLY, openingSec=OPEN_SEC, launchFee=E)
    return e, users


def idx(p): return int.from_bytes(p.bytes[:8], 'big')


def model(e, lid):
    v = e.view(lid)
    m = CR.Curve(v['q0'], v['t0'], v['s'], v['feeBps']); m.q, m.t, m.sold = v['q'], v['t'], v['sold']
    return m


def pass_time(e, done, rounds=300):
    for _ in range(rounds):
        if done(): return True
        e.p.advance_time(3 * 10 ** 9); e.run(2)
    return done()


def launch_open(e, creator):
    r = e.launch(creator, 'Stage token', 'STG', FEE)
    assert 'ok' in r, r
    lid = r['ok']['id']
    # launch() builds nothing; the sweep builds the ledger on its next passes (N-2)
    for _ in range(30):
        if e.view(lid)['stage'] not in ('paying', 'creating', 'installing', 'verifying', 'handing over'): break
        e.p.advance_time(5 * 10 ** 9); e.run(2)
    v = e.view(lid)
    assert v['stage'] == 'opening round', v['stage']
    e.launch_ledgers[v['ledger'][0]] = FEE
    return lid, v['ledger'][0]


def clear_opening(e, lid):
    e.p.advance_time((OPEN_SEC + 1) * 10 ** 9); e.run(4)
    assert e.view(lid)['stage'] == 'live'


def finish(e, name, lid, frozen, expect, extra=()):
    p1, p2 = list(extra), []
    if not frozen: p1.append('the request was not frozen at its stage when the upgrade ran')
    quiet = pass_time(e, lambda: pl_open(e.q(e.x, 'openWork')) == (0, 0) and expect())
    if not quiet: p1.append(f'not finished after the upgrade: work {e.q(e.x, "openWork")}, launch {e.view(lid)["stage"]}')
    v = e.view(lid)
    if v['ledger']:
        led = v['ledger'][0]
        e.launch_ledgers[led] = FEE
        c = e.p.create_canister()
        if idx(c) != idx(led) + 1: p1.append(f'another canister was made after the launch ledger (next id {idx(c)}, ledger {idx(led)})')
    else:
        p1.append('no launch ledger')
    dao = dict((pstr(t), x) for t, x in e.q(e.x, 'daoBookView'))
    if dao.get(e.quote.to_str(), 0) < E: p1.append(f'launch fee not in the DAO book: {dao}')
    if not e.books_ok(): p1.append(f'books differ from ledger balances {e.books_check()}')
    found, by_memo = BC.reconcile(e)
    p2 += found
    for k, bs in by_memo.items():
        if len(bs) > 1: p2.append(f'memo {k} in {len(bs)} blocks')
    return {'stage': name, 'proof1': p1, 'proof2': p2, 'frozen_before_upgrade': frozen}


def l1():
    """the launch fee pull held at the quote ledger"""
    e, us = env()
    hold(e, e.quote, 'icrc2_transfer_from', [{'hold': 'g'}])
    m = e.submit(us[0], e.x, 'launch', (LaunchArgs, {'name': 'Stage token', 'symbol': 'STG', 'tokenFee': FEE, 'fromSubaccount': []}))
    e.run(6)
    ls = e.q(e.x, 'listLaunches')
    lid = ls[0]['id'] if ls else None
    frozen = e.status(m) is None and lid is not None and e.view(lid)['stage'] == 'paying'
    e.stop_upgrade_start(); release(e)
    r = finish(e, 'L1 launch fee held', lid, frozen, lambda: e.view(lid)['stage'] in ('opening round', 'live'))
    dao = dict((pstr(t), x) for t, x in e.q(e.x, 'daoBookView'))
    if dao.get(e.quote.to_str(), 0) != E: r['proof1'].append(f'launch fee in the DAO book {dao.get(e.quote.to_str(), 0)}, expected exactly {E}')
    return r


def l2():
    """the launch call stopped while its ledger is being built"""
    e, us = env()
    m = e.submit(us[0], e.x, 'launch', (LaunchArgs, {'name': 'Stage token', 'symbol': 'STG', 'tokenFee': FEE, 'fromSubaccount': []}))
    seen, lid = None, None
    for _ in range(80):
        e.run(1)
        ls = e.q(e.x, 'listLaunches')
        if ls:
            lid = ls[0]['id']; seen = ls[0]['stage']
            if seen in ('creating', 'installing', 'verifying', 'handing over'): break
    # since N-2 the launch call returns once the fee is held and the sweep builds the ledger: the request is frozen
    # at its stage when the launch is mid-build at the upgrade
    frozen = seen in ('creating', 'installing', 'verifying', 'handing over') and e.view(lid)['stage'] == seen
    e.stop_upgrade_start()
    r = finish(e, 'L2 ledger being built', lid, frozen, lambda: e.view(lid)['stage'] in ('opening round', 'live'))
    r['stage_at_stop'] = seen
    dao = dict((pstr(t), x) for t, x in e.q(e.x, 'daoBookView'))
    if dao.get(e.quote.to_str(), 0) != E: r['proof1'].append(f'launch fee in the DAO book {dao.get(e.quote.to_str(), 0)}, expected exactly {E}')
    return r


def l3():
    """an opening round holding orders"""
    e, us = env()
    lid, led = launch_open(e, us[0])
    m = model(e, lid)
    orders = []
    for u, g in ((us[1], 3 * 10 ** 8), (us[2], 5 * 10 ** 8), (us[3], 10 ** 8)):
        r = e.buy(u, lid, g)
        orders.append((r['ok']['row'], g, 0))
    frozen = all(e.row(o[0])['stage'].startswith('in the opening round') for o in orders)
    e.stop_upgrade_start()
    fills, left, _, _ = opening_with_removal(m, orders)
    extra = []

    def done():
        return e.view(lid)['stage'] == 'live' and all(e.row(o[0])['stage'] == 'done' for o in orders)
    r = finish(e, 'L3 opening round with orders', lid, frozen, done)
    for rid, g, _ in orders:
        got = legs_by(e.row(rid), 'tokens bought')
        if got != fills[rid][0]: r['proof2'].append(f'opening fill {rid}: exchange {got}, second implementation {fills[rid][0]}')
    return r


def l4():
    """a live buy whose quote pull is held"""
    e, us = env()
    lid, led = launch_open(e, us[0]); clear_opening(e, lid)
    m = model(e, lid)
    want = m.buy(7 * 10 ** 8)
    hold(e, e.quote, 'icrc2_transfer_from', [{'hold': 'g'}])
    msg = e.submit(us[1], e.x, 'launchBuy', (BuyArgs, {'launch': lid, 'amountIn': 7 * 10 ** 8, 'minOut': 0, 'deadlineSec': [3600], 'to': [], 'fromSubaccount': []}))
    e.run(6)
    frozen = e.status(msg) is None
    e.stop_upgrade_start(); release(e)
    rows = lambda: [x for x in (e.row(i) for i in range(1, e.q(e.x, 'rowCount'))) if x and any(l['why'] == 'tokens bought' for l in x['legs'])]
    r = finish(e, 'L4 live buy, pull held', lid, frozen, lambda: len(rows()) == 1 and rows()[0]['stage'] == 'done')
    got = legs_by(rows()[0], 'tokens bought') if rows() else None
    if got != want[0]: r['proof2'].append(f'buy output exchange {got}, second implementation {want[0]}')
    return r


def l5():
    """a live sell whose quote payout is applied with its reply held"""
    e, us = env()
    lid, led = launch_open(e, us[0]); clear_opening(e, lid)
    r0 = e.buy(us[1], lid, 9 * 10 ** 8); e.settle()
    e.approve(us[1], led)
    n = e.bal(led, us[1]) // 2
    m = model(e, lid)
    want = m.sell(n)
    hold(e, e.quote, 'icrc1_transfer', [{'applyThenHold': 'g'}])
    msg = e.submit(us[1], e.x, 'launchSell', (SellArgs, {'launch': lid, 'amount': n, 'minOut': 0, 'deadlineSec': [3600], 'to': [], 'fromSubaccount': []}))
    e.run(8)
    frozen = e.status(msg) is None
    e.stop_upgrade_start(); release(e)
    rows = lambda: [x for x in (e.row(i) for i in range(1, e.q(e.x, 'rowCount'))) if x and any(l['why'] == 'sale proceeds' for l in x['legs'])]
    r = finish(e, 'L5 live sell, payout reply held', lid, frozen, lambda: len(rows()) == 1 and rows()[0]['stage'] == 'done')
    got = legs_by(rows()[0], 'sale proceeds') if rows() else None
    if got != want[0]: r['proof2'].append(f'sale proceeds exchange {got}, second implementation {want[0]}')
    return r


def leb(n):
    out = b''
    while True:
        b, n = n & 0x7f, n >> 7
        out += bytes([b | (0x80 if n else 0)])
        if not n: return out


def module_b():
    """Module A (ICRC-ME) with one custom section appended: valid wasm with another SHA-256."""
    name = b'menese:switch-stage'
    body = leb(len(name)) + name + b'B' * 64
    return open(ME_WASM, 'rb').read() + b'\x00' + leb(len(body)) + body


def in_use(e):
    st = e.q(e.x, 'launchWasmUpload')
    return st, (bytes(st['inUse'][0]) if st['inUse'] else None)


def l6():
    """a module switch while a launch is being built (held at "paying", which building() counts)"""
    import hashlib
    import launchwasm as LW
    import xc as XC
    XC.APPROVE_MODULES[:] = [hashlib.sha256(module_b()).digest()]
    e, us = env()
    XC.APPROVE_MODULES[:] = []
    a_sha = e.me_sha
    b = module_b(); b_sha = hashlib.sha256(b).digest()
    hold(e, e.quote, 'icrc2_transfer_from', [{'hold': 'g'}])
    m = e.submit(us[0], e.x, 'launch', (LaunchArgs, {'name': 'Stage token', 'symbol': 'STG', 'tokenFee': FEE, 'fromSubaccount': []}))
    e.run(6)
    ls = e.q(e.x, 'listLaunches')
    lid = ls[0]['id'] if ls else None
    approve = e.call(GOV, e.x, 'dao_launch_wasm', LW.arg_of(e, b))
    ups = LW.upload(e, who(950), b)
    st, cur = in_use(e)
    stage = e.view(lid)['stage'] if lid is not None else None
    frozen = e.status(m) is None and stage == 'paying' and st['ready'] and cur == a_sha
    extra = []
    if not frozen: extra.append(f'at the upgrade: stage {stage}, ready {st["ready"]}, in use A {cur == a_sha}, B {cur == b_sha}; approve {approve}; uploads {ups}')
    e.stop_upgrade_start(); release(e)
    r = finish(e, 'L6 module switch while a launch is being built', lid, frozen,
               lambda: e.view(lid)['stage'] in ('opening round', 'live'), extra)
    v = e.view(lid)
    led = v['ledger'][0] if v and v['ledger'] else None
    mh = e.status_of(GOV, led)['module_hash'] if led else None
    r['ledger_module'] = 'A' if mh == a_sha else 'B' if mh == b_sha else (mh.hex() if mh else None)
    if mh != a_sha: r['proof1'].append(f'the launch built across the switch runs {r["ledger_module"]}, not A (the module it started with)')
    switched = pass_time(e, lambda: in_use(e)[1] == b_sha and not in_use(e)[0]['ready'])
    st, cur = in_use(e)
    r['after'] = {'ready': st['ready'], 'inUse': 'A' if cur == a_sha else 'B' if cur == b_sha else cur}
    if not switched: r['proof1'].append(f'B not put in use after the launch ended: {r["after"]}')
    r2 = e.launch(us[1], 'Second token', 'SND', FEE)
    if 'ok' not in r2:
        r['proof1'].append(f'the second launch: {r2}')
    else:
        lid2 = r2['ok']['id']
        pass_time(e, lambda: e.view(lid2)['stage'] in ('opening round', 'live'))
        v2 = e.view(lid2)
        if v2['stage'] not in ('opening round', 'live'): r['proof1'].append(f'the second launch ends {v2["stage"]}')
        if v2['ledger']:
            e.launch_ledgers[v2['ledger'][0]] = FEE
            mh2 = e.status_of(GOV, v2['ledger'][0])['module_hash']
            r['second_ledger_module'] = 'A' if mh2 == a_sha else 'B' if mh2 == b_sha else (mh2.hex() if mh2 else None)
            if mh2 != b_sha: r['proof1'].append(f'the second launch runs {r["second_ledger_module"]}, not B')
        else:
            r['proof1'].append('the second launch has no ledger')
        if not e.books_ok(): r['proof1'].append(f'after the second launch, books differ from ledger balances {e.books_check()}')
        found, by_memo = BC.reconcile(e)
        r['proof2'] += [f'after the second launch: {x}' for x in found]
        for k, bs in by_memo.items():
            if len(bs) > 1: r['proof2'].append(f'after the second launch: memo {k} in {len(bs)} blocks')
    return r


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    rep = []
    for f in (l1, l2, l3, l4, l5, l6):
        try:
            r = f()
        except Exception as ex:
            import traceback; traceback.print_exc()
            r = {'stage': f.__name__, 'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': []}
        ok = not r['proof1'] and not r['proof2']
        print(f'{"PASS" if ok else "FAIL"} {r["stage"]}: {r["proof1"][:3]} {r["proof2"][:3]}', flush=True)
        rep.append(r)
    n = sum(1 for r in rep if not r['proof1'] and not r['proof2'])
    print(f'RESULT {n} of {len(rep)} launch stages  ({time.time() - t:.0f}s)')
    json.dump({'pass': n == len(rep), 'stages': rep}, open(os.path.join(run_dir, 'upgrade_launch.json'), 'w'), indent=1, default=str)
