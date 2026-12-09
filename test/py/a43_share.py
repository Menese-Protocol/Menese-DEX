"""Launcher shares of the DAO's part. Two worlds run the same pool, position and swaps: world S
opens the pool with a launcher's share, world N without one.
Lines:
  1 DAO book change + share = the pool's DAO part at collection, to the unit; share = floor(part x bps / 10,000);
  2 every LP fee collected is equal in S and N (the share never touches the LPs' part);
  3 an unregistered caller's share is refused; bps over the launcher's cap or over maxLauncherShareBps refused;
  4 only the share's account moves it; registering the launcher again with a higher cap leaves the pool's bps unchanged;
  5 collectShare at or below the ledger fee is refused and leaves the share in place; it is an exit (taken while paused);
  6 books equal the ledgers in both worlds after every step; the share and what is owed read the same after an upgrade.
  python3 test/py/a43_share.py <run_dir>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from gate_g import *


def plain(x):
    """a decoded value with principals as text: decoded principals compare by identity, not by value"""
    if isinstance(x, dict): return {k: plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)): return [plain(v) for v in x]
    return x.to_str() if hasattr(x, 'to_str') else x


def my_shares(e, owner):
    """every entry of myShares(owner), page by page (start from each page's next), principals as text"""
    out, start = [], 0
    while True:
        r = e.q(e.x, 'myShares', (Prin, owner.to_str()), (Nat, start), (Nat, 100))
        out += plain(r['items'])
        if not r['next']: return out
        start = r['next'][0]

E = 10 ** 8
LINES = {}
BPS, CAP = 2_500, 3_000
ShareT = Rec({'to': Account, 'bps': Nat})
OpenS = Rec({'tokenA': Prin, 'tokenB': Prin, 'fee': Nat, 'sqrtPriceX96': Nat, 'share': Opt(ShareT)})
AddS = Rec({'pool': Opt(Nat), 'open': Opt(OpenS), 'lower': Int, 'upper': Int, 'amount0': Nat, 'amount1': Nat,
            'minLiquidity': Nat, 'deadlineSec': Opt(Nat), 'fromSubaccount': Opt(Blob)})
LauncherArg = Rec({'launcher': Prin, 'maxShareBps': Nat})


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    if not ok: print(f'  line {k} red: {why}', flush=True)


def ac(p, sub=None): return {'owner': p.to_str(), 'subaccount': [] if sub is None else [sub]}


def open_with(e, u, share):
    t0, t1 = e.ledgers[0], e.ledgers[1]
    return e.call(u, e.x, 'addLiquidity', (AddS, {'pool': [], 'open': [{'tokenA': t0.to_str(), 'tokenB': t1.to_str(), 'fee': 3000,
                  'sqrtPriceX96': 2 ** 96, 'share': [] if share is None else [share]}], 'lower': -887220, 'upper': 887220,
                  'amount0': 1_000 * E, 'amount1': 1_000 * E, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))


def dao_book(e):
    out = {}
    for x in e.q(e.x, 'daoBookView'):
        k, v = (x[0], x[1]) if isinstance(x, (list, tuple)) else (x['0'] if '0' in x else x[0], x['1'] if '1' in x else x[1])
        out[pstr(k)] = v
    return out


def collect_lp(e, u, pos):
    r = e.call(u, e.x, 'collectFees', (Nat, pos), (Opt(Account), []))
    return sorted((pstr(g['token']), g['amount']) for g in r['ok']['legs']) if 'ok' in r else r


def world(shared):
    users = [who(950 + i) for i in range(8)]
    e = GEnv(users, ntokens=2)
    L, A, U, T, S, A2, _, _ = users
    t0, t1 = e.ledgers
    e.activate()
    e.call(GOV, e.x, 'dao_register_launcher', (LauncherArg, {'launcher': L.to_str(), 'maxShareBps': CAP}))
    out = {'books': []}
    if shared:
        r = open_with(e, S, {'to': ac(A), 'bps': BPS})
        line(3, 'err' in r and 'registered launcher' in r['err'], f'unregistered share: {r}')
        r = open_with(e, L, {'to': ac(A), 'bps': CAP + 1})
        line(3, 'err' in r and "launcher's largest share" in r['err'], f'over the cap: {r}')
        e.set_settings(maxLauncherShareBps=2_000)
        r = open_with(e, L, {'to': ac(A), 'bps': BPS})
        line(3, 'err' in r and 'maxLauncherShareBps' in r['err'], f'over maxLauncherShareBps: {r}')
        e.set_settings(maxLauncherShareBps=5_000)
        line(3, e.q(e.x, 'getLaunchers')['maxLauncherShareBps'] == 5_000, 'setting not back at 5,000')
    r = open_with(e, L, {'to': ac(A), 'bps': BPS} if shared else None)
    assert 'ok' in r, r
    pid = e.q(e.x, 'listPools')[0]['id']
    pu = pos_id(e.add(U, pid, -6000, 6000, 300 * E, 300 * E)['ok'])
    pv = e.pool(pid)
    if shared: line(4, pv['share'] and pv['share'][0]['bps'] == BPS and pv['share'][0]['to']['owner'].to_str() == A.to_str(), f'pool view share {pv["share"]}')
    else: line(4, pv['share'] == [], 'share on an unshared pool')
    # one small swap: the share is below the ledger fee
    e.swap(T, t0, 2 * 10 ** 6, [pid], t1); e.settle()
    if shared:
        before = my_shares(e, A)
        rc = e.call(A, e.x, 'collectShare', (Prin, t0.to_str()), (Opt(Blob), []), (Opt(Account), []))
        line(5, 'err' in rc and 'below the ledger fee' in rc['err'], f'collect below fee: {rc}')
        after = my_shares(e, A)
        line(5, after == before, f'a refused collect moved the share: before {before}, after {after}')
    for _ in range(10):
        e.swap(T, t0, 40 * E, [pid], t1); e.swap(T, t1, 40 * E, [pid], t0)
    e.settle()
    out['books'].append(e.books_ok())
    out['lp'] = collect_lp(e, U, pu) + collect_lp(e, L, pos_id(r['ok']))
    e.settle()
    out['books'].append(e.books_ok())
    if shared:
        # 4: only A moves the account; a subsequently higher cap leaves bps
        line(4, 'err' in e.call(S, e.x, 'setShareAccount', (Nat, pid), (Account, ac(S))), 'a stranger moved the share')
        e.call(GOV, e.x, 'dao_register_launcher', (LauncherArg, {'launcher': L.to_str(), 'maxShareBps': 5_000}))
        line(4, e.pool(pid)['share'][0]['bps'] == BPS, 'bps changed by a new cap')
        # 1: exact split, per token, at collection; collect t0 normally and t1 while paused (5)
        for tk, paused in ((t0, False), (t1, True)):
            p = e.pool(pid); d = p['dao0'] if tk == t0 else p['dao1']
            db0 = dao_book(e).get(tk.to_str(), 0)
            if paused: e.call(GOV, e.x, 'dao_pause', (Bool, True))
            r = e.call(A, e.x, 'collectShare', (Prin, tk.to_str()), (Opt(Blob), []), (Opt(Account), []))
            if paused:
                line(5, 'ok' in r, f'collectShare refused while paused: {r}')
                e.call(GOV, e.x, 'dao_pause', (Bool, False))
            got = sum(g['amount'] for g in r['ok']['legs']) if 'ok' in r else -1
            ddao = dao_book(e).get(tk.to_str(), 0) - db0
            want = d * BPS // 10_000
            line(1, got == want and got + ddao == d and d > 0, f'{tk.to_str()[:5]}: part {d} share {got} (want {want}) dao book +{ddao}')
            e.settle()
            out['books'].append(e.books_ok())
        # the account moves; the next share goes to A2's subaccount
        r = e.call(A, e.x, 'setShareAccount', (Nat, pid), (Account, ac(A2, bytes([7]) * 32)))
        line(4, 'ok' in r, f'the share account could not move it: {r}')
        # myShares reads the owner index (sharePoolsByOwner): after the move the pool is listed for A2 only, once per token
        pa = [x for x in my_shares(e, A) if x['inPools'] or x['owed'] == 0]
        pb = [x for x in my_shares(e, A2) if x['owed'] == 0]
        line(4, not pa and len(pb) == 2 and {x['token'] for x in pb} == {t0.to_str(), t1.to_str()},
             f'the owner index after the move: A {pa}, A2 {pb}')
        for _ in range(4): e.swap(T, t0, 40 * E, [pid], t1)
        e.settle()
        before = (plain(e.pool(pid)['share']), my_shares(e, A2))
        e.stop_upgrade_start()
        after = (plain(e.pool(pid)['share']), my_shares(e, A2))
        line(6, after == before and before[1], f'share across the upgrade: before {before}, after {after}')
        r = e.call(A2, e.x, 'collectShare', (Prin, t0.to_str()), (Opt(Blob), [bytes([7]) * 32]), (Opt(Account), []))
        line(4, 'ok' in r, f'the moved account could not collect: {r}')
        e.settle()
        out['books'].append(e.books_ok())
    return out


def main(run_dir):
    try:
        S = world(True); N = world(False)
    except ValueError as ex:      # a call the exchange rejected (a trap): a finding, recorded, not a test error
        line('trap', False, f'a call was rejected by the exchange: {str(ex)[:300]}')
        S = N = {'lp': None, 'books': [False]}
    line(2, S['lp'] == N['lp'] and S['lp'], f'LP fees with a share {S["lp"]} without {N["lp"]}')
    line(6, all(S['books']) and all(N['books']), f'books {S["books"]} {N["books"]}')
    res = {'lines': LINES, 'pass': all(LINES.values()) and len(LINES) == 6, 'lp': S['lp']}
    json.dump(res, open(os.path.join(run_dir, 'a43_share.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if res["pass"] else "FAIL"}: launcher shares {LINES}')


if __name__ == '__main__':
    d = sys.argv[1]; os.makedirs(d, exist_ok=True)
    main(d)
