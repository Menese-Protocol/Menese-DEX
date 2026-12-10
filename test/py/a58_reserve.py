"""Reservations of a new token's first pools (per token; maxReserveSec; launcherListToken reserves for the launcher; a DAO
listing names, shortens or ends one; releaseReservation).
Lines:
  1 while a reservation holds: a stranger's opening of a pool containing the token is refused at entry with nothing
    pulled (balances and rowCount unchanged), at every fee level, against the launch quote token and against another
    token; the holder opens all three fee levels; a stranger joins a pool the holder opened;
  2 a reservation made after the entry check (the payment held at the ledger, a DAO listing reserves meanwhile): the
    commit refuses the opening, the deposit comes back in full, no pool is made, the books equal the ledgers;
  3 after a release by the holder, and after the end of a reservation, a stranger opens; a release by another caller,
    and with no reservation, is refused;
  4 maxReserveSec: a money setting (the trading door refuses it; 3599 and 2592001 refused); a launcher's listing reserves
    for maxReserveSec; a DAO reservation above it is refused; a reservation is never lengthened nor given to another
    holder, it is shortened, and seconds = 0 ends it;
  5 an upgrade from the previous release (XC_FROM) keeps every pool and the books.
  XC_WASM=<module> XC_UPGRADE_WASM=<its steady twin> XC_FROM=<previous release> python3 test/py/a58_reserve.py <run_dir>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc

for n in ('listedBy', 'reservation', 'holder', 'until', 'listers', 'maxLaunchListingsPerDay', 'maxReserveSec', 'pendingMaxReserveSec',
          'ledger', 'symbol', 'minPosition', 'delisted', 'result', 'stage', 'row', 'legs', 'amount', 'state', 'why', 'token', 'at'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

LINES = {}
E = 10 ** 8
LauncherArg = Rec({'launcher': Prin, 'maxShareBps': Nat, 'canList': Opt(Bool)})
ListArgL = Rec({'ledger': Prin, 'minPosition': Nat})
RF = Rec({'holder': Prin, 'seconds': Nat})
ListArgR = Rec({'ledger': Prin, 'minPosition': Nat, 'delist': Bool, 'reserveFor': Opt(RF)})
Change = Rec({'maxReserveSec': Opt(Nat)})
OpenT = Rec({'tokenA': Prin, 'tokenB': Prin, 'fee': Nat, 'sqrtPriceX96': Nat, 'share': Opt(Rec({'to': Account, 'bps': Nat}))})
AddT = Rec({'pool': Opt(Nat), 'open': Opt(OpenT), 'lower': Int, 'upper': Int, 'amount0': Nat, 'amount1': Nat,
            'minLiquidity': Nat, 'deadlineSec': Opt(Nat), 'fromSubaccount': Opt(Blob), 'opId': Opt(Blob)})
SPACING = {500: 10, 3000: 60, 10000: 200}


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:600], flush=True)


def plain(x):
    if isinstance(x, dict): return {k: plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)): return [plain(v) for v in x]
    return x.to_str() if hasattr(x, 'to_str') else x


def ledger(e, sym):
    e.p.set_anonymous_sender()   # the canister's creator is its controller, and install_code is sent as the anonymous sender
    led = e.pic.install(os.path.join(ROOT, '.build/fault_ledger.wasm'), enc((LedgerInit, {'symbol': sym, 'decimals': 8, 'fee': 10_000,
                        'minter': MINTER.to_str(), 'initial': [(u.to_str(), BIG) for u in e.users]})))
    for u in e.users:
        e.call(u, led, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(e.x), 'amount': BIG, 'expected_allowance': [],
                                                       'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
    return led


def open_args(a, b, fee, amt=10 * E):
    x, y = sorted([a, b], key=lambda p: p.bytes)
    w = 887272 // SPACING[fee] * SPACING[fee]
    return (AddT, {'pool': [], 'open': [{'tokenA': x.to_str(), 'tokenB': y.to_str(), 'fee': fee, 'sqrtPriceX96': 2 ** 96, 'share': []}],
                   'lower': -w, 'upper': w, 'amount0': amt, 'amount1': amt, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': [], 'opId': []})


def join_args(pid, fee, amt=E):
    w = 887272 // SPACING[fee] * SPACING[fee]
    return (AddT, {'pool': [pid], 'open': [], 'lower': -w, 'upper': w, 'amount0': amt, 'amount1': amt, 'minLiquidity': 0,
                   'deadlineSec': [], 'fromSubaccount': [], 'opId': []})


def opened(e, u, a, b, fee):
    r = e.call(u, e.x, 'addLiquidity', open_args(a, b, fee))
    if 'ok' not in r: return r
    e.settle(20, hold=False)
    return e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0]


def pool_of(e, a, b, fee):
    x, y = sorted([a, b], key=lambda p: p.bytes)
    r = e.q(e.x, 'poolFor', (Prin, x.to_str()), (Prin, y.to_str()), (Nat, fee))
    return r[0] if r else None


def bals(e, u, leds): return [e.bal(l, u) for l in leds]


def token(e, led):
    t = [x for x in e.q(e.x, 'listTokens') if x['ledger'].to_str() == led.to_str()]
    return plain(t[0]) if t else None


def secs(e): return e.now() // 10 ** 9


def dao_list(e, led, holder=None, seconds=None, minp=0):
    rf = [] if holder is None else [{'holder': holder.to_str(), 'seconds': seconds}]
    arg = (ListArgR, {'ledger': led.to_str(), 'minPosition': minp, 'delist': False, 'reserveFor': rf})
    v = e.call(GOV, e.x, 'validate_dao_list_token', arg)
    if 'Err' in v: return v
    e.call(GOV, e.x, 'dao_list_token', arg)
    return v


def main():
    users = [who(1200 + i) for i in range(6)]
    L, H, S, S2, _, _ = users
    e = Env(2, users)
    t0, t1 = e.ledgers
    e.set_settings(launchQuote=t0.to_str())
    e.call(GOV, e.x, 'dao_register_launcher', (LauncherArg, {'launcher': L.to_str(), 'maxShareBps': 1_000, 'canList': [True]}))

    # 1: the launcher lists X: X is reserved for it
    x = ledger(e, 'X')
    r = e.call(L, e.x, 'launcherListToken', (ListArgL, {'ledger': x.to_str(), 'minPosition': 0}))
    tk = token(e, x)
    mx = e.q(e.x, 'getLaunchers')['maxReserveSec']
    rv = tk['reservation'][0] if tk and tk['reservation'] else None
    line(4, 'ok' in r and rv and rv['holder'] == L.to_str() and abs(rv['until'] - (secs(e) + mx)) <= 2 and mx == 604_800,
         f'listing reserves for maxReserveSec {mx}: {tk}')
    leds = [t0, t1, x]
    for other in (t0, t1):
        for fee in (500, 3000, 10000):
            b0, rc0 = bals(e, S, leds), e.q(e.x, 'rowCount')
            rr = e.call(S, e.x, 'addLiquidity', open_args(x, other, fee))
            ok = 'err' in rr and 'reserved until second' in rr['err'] and bals(e, S, leds) == b0 and e.q(e.x, 'rowCount') == rc0
            line(1, ok, f'stranger opens X/{"quote" if other == t0 else "T1"} fee {fee}: {str(rr)[:160]}')
    for fee in (500, 3000, 10000):
        row = opened(e, L, x, t0, fee)
        line(1, isinstance(row, dict) and row.get('stage') == 'done' and pool_of(e, x, t0, fee) is not None, f'holder opens X/quote fee {fee}: {str(row)[:160]}')
    pid = pool_of(e, x, t0, 3000)
    rj = e.call(S, e.x, 'addLiquidity', join_args(pid, 3000))
    e.settle(20, hold=False)
    line(1, 'ok' in rj, f'stranger joins the holder\'s pool: {str(rj)[:160]}')

    # 2: a reservation that begins after the entry check: refused at commit, refunded in full
    y = ledger(e, 'Y')
    e.list_token(y, 0)
    Mode = xc.Mode
    e.call(GOV, y, 'setGate', (Text, 'h'), (Bool, False))
    e.call(GOV, y, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'hold': 'h'}]))
    b0 = bals(e, S, [t0, y])
    m = e.submit(S, e.x, 'addLiquidity', open_args(y, t0, 3000))
    for _ in range(10): e.run(1)
    v = dao_list(e, y, H, 3600)
    line(2, 'Ok' in v and token(e, y)['reservation'], f'reservation made while the pull is held: {str(v)[:160]}')
    e.call(GOV, y, 'setGate', (Text, 'h'), (Bool, True))
    for _ in range(40):
        e.run(1)
        if e.status(m) is not None: break
    e.settle(60, hold=False)
    st = e.status(m)
    row = e.q(e.x, 'getRow', (Nat, st['ok']['row']))[0] if st and 'ok' in st else None
    after = bals(e, S, [t0, y])
    # the deposit comes back: what left the account is at most the ledger fees of the pull and the refund (2 x 10,000)
    ok = row is not None and 'reserved until second' in str(plain(row)['status']) and pool_of(e, y, t0, 3000) is None and \
        all(0 <= b - a <= 2 * 10_000 for a, b in zip(after, b0))
    line(2, ok and e.books_ok(), f'commit: {str(plain(row))[:240]}; pool {pool_of(e, y, t0, 3000)}; balances {b0} -> {after}; books {e.books_ok()}')

    # 3: release and expiry
    rr = e.call(S, e.x, 'releaseReservation', (Prin, y.to_str()))
    line(3, 'err' in rr and 'only the reservation' in rr['err'], f'release by another caller: {rr}')
    rr = e.call(H, e.x, 'releaseReservation', (Prin, y.to_str()))
    line(3, 'ok' in rr and not token(e, y)['reservation'], f'release by the holder: {rr}')
    rr = e.call(H, e.x, 'releaseReservation', (Prin, y.to_str()))
    line(3, 'err' in rr and 'no reservation' in rr['err'], f'release with no reservation: {rr}')
    row = opened(e, S, y, t0, 3000)
    line(3, isinstance(row, dict) and row.get('stage') == 'done', f'stranger opens after the release: {str(row)[:160]}')
    z = ledger(e, 'Z')
    e.list_token(z, 0)
    v = dao_list(e, z, H, 3600)
    rr = e.call(S2, e.x, 'addLiquidity', open_args(z, t1, 500))
    line(3, 'Ok' in v and 'err' in rr and 'reserved' in rr['err'], f'held: {str(rr)[:120]}')
    e.p.advance_time(3601 * 10 ** 9); e.run(2)
    row = opened(e, S2, z, t1, 500)
    line(3, isinstance(row, dict) and row.get('stage') == 'done' and not token(e, z)['reservation'], f'stranger opens after the end: {str(row)[:160]}')

    # 4: bounds, never lengthened, shortened, ended
    w = ledger(e, 'W')
    e.list_token(w, 0)
    v = dao_list(e, w, H, mx + 1)
    line(4, 'Err' in v and 'at most maxReserveSec' in v['Err'], f'above maxReserveSec: {v}')
    v = dao_list(e, w, H, 7200)
    t_until = token(e, w)['reservation'][0]['until']
    v2 = dao_list(e, w, H, 7300)
    line(4, 'Err' in v2 and 'never lengthened' in v2['Err'], f'lengthen: {v2}')
    v3 = dao_list(e, w, S, 60)
    line(4, 'Err' in v3 and 'another holder' in v3['Err'], f'another holder: {v3}')
    v4 = dao_list(e, w, H, 600)
    u4 = token(e, w)['reservation'][0]['until']
    line(4, 'Ok' in v4 and 'reserves its first pools' in v4['Ok'] and u4 < t_until, f'shortened: {t_until} -> {u4}; {str(v4)[-160:]}')
    v5 = dao_list(e, w, H, 0)
    line(4, 'Ok' in v5 and 'ends the reservation' in v5['Ok'] and not token(e, w)['reservation'], f'ended: {str(v5)[-120:]}')
    v6 = dao_list(e, w, H, 0)
    line(4, 'Err' in v6 and 'nothing to end' in v6['Err'], f'ending none: {v6}')
    vd = e.call(GOV, e.x, 'validate_dao_list_token', (ListArgR, {'ledger': w.to_str(), 'minPosition': 0, 'delist': True, 'reserveFor': [{'holder': H.to_str(), 'seconds': 60}]}))
    line(4, 'Err' in vd and 'delisting names no reservation' in vd['Err'], f'delist with a reservation: {vd}')
    try:
        e.call(GOV, e.x, 'dao_settings', (Change, {'maxReserveSec': [7200]})); line(4, False, 'the trading door took it')
    except Exception as ex:
        line(4, 'dao_fee_settings' in str(ex), 'trading door refuses maxReserveSec')
    for bad in (3599, 2_592_001):
        vb = e.call(GOV, e.x, 'validate_dao_fee_settings', (Change, {'maxReserveSec': [bad]}))
        line(4, 'Err' in vb and '3600..2592000' in vb['Err'], f'bound {bad}: {vb}')
    vb = e.call(GOV, e.x, 'validate_dao_fee_settings', (Change, {'maxReserveSec': [86_400]}))
    line(4, 'Ok' in vb and 'maxReserveSec 604800 -> 86400' in vb['Ok'], f'validator: {str(vb)[:160]}')
    line(4, e.books_ok(), 'books')

    # 5: upgrade from the previous release
    frm = os.environ.get('XC_FROM')
    if not frm:
        line(5, False, 'XC_FROM not set')
    else:
        e2 = Env(2, users, exchange_wasm=frm)
        a0, a1 = e2.ledgers
        for fee in (500, 3000):
            e2.call(H, e2.x, 'addLiquidity', open_args(a0, a1, fee)); e2.settle(20, hold=False)
        before = json.dumps(plain(e2.q(e2.x, 'listPools')), sort_keys=True)
        e2.stop_upgrade_start()
        after = json.dumps(plain(e2.q(e2.x, 'listPools')), sort_keys=True)
        nres = [plain(t)['reservation'] for t in e2.q(e2.x, 'listTokens')]
        line(5, before == after and all(r == [] for r in nres) and e2.books_ok(), f'pools kept {before == after}; reservations {nres}; books {e2.books_ok()}')

    os.makedirs(sys.argv[1], exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(sys.argv[1], 'a58_reserve.json'), 'w'))
    print('a58_reserve:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 5 else 1)


if __name__ == '__main__':
    main()
