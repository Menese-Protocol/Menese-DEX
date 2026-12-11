"""Listing by a registered launcher (launcherListToken; function 1207 with canList; the money setting maxLaunchListingsPerDay).
Lines:
  1 a canList launcher lists a token whose module is on ledgerModules: the token's view and a journal row name the
    launcher; maxLaunchListingsPerDay is 10 by default;
  2 refused with nothing written (listTokens, getLaunchers and rowCount unchanged): (a) a launcher registered without
    canList, (b) a caller that is no launcher, (c) a ledger whose module is not on the list, (d) a ledger whose block
    log does not answer, (e) a token already listed, (f) a delisted token (relisting stays with governance);
  3 two launcherListToken calls for one ledger in the same round: one token record, one listing row, the other reply
    "already listed", and the token names the launcher whose call listed it;
  4 maxLaunchListingsPerDay: a money setting (the trading door refuses it; 0 and 101 refused), and once 2 is in force a
    launcher's third listing in 24 hours is refused with nothing written; 24 hours after the first it lists;
  5 governance keeps delisting, relisting and the smallest position of a token a launcher listed, and the token keeps
    naming the launcher; a removed launcher lists nothing more;
  6 an upgrade from the previous release (XC_FROM) keeps every token and launcher, and a launcher registered before
    reads as one that lists no tokens.
  XC_WASM=<module> XC_UPGRADE_WASM=<its steady twin> XC_FROM=<previous release> python3 test/py/a58_listing.py <run_dir>"""
import hashlib, json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc

for n in ('listedBy', 'listers', 'maxLaunchListingsPerDay', 'pendingMaxLaunchListingsPerDay', 'launchers', 'maxLauncherShareBps',
          'pending', 'ledger', 'symbol', 'minPosition', 'breaker', 'reason', 'delisted', 'decimals', 'stage', 'result', 'kind',
          'exit', 'position', 'what', 'at'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

LINES = {}
LauncherArg = Rec({'launcher': Prin, 'maxShareBps': Nat, 'canList': Opt(Bool)})
OldLauncherArg = Rec({'launcher': Prin, 'maxShareBps': Nat})
ListArgL = Rec({'ledger': Prin, 'minPosition': Nat})
Change = Rec({'maxLaunchListingsPerDay': Opt(Nat)})


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:600], flush=True)


def plain(x):
    if isinstance(x, dict): return {k: plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)): return [plain(v) for v in x]
    return x.to_str() if hasattr(x, 'to_str') else x


def ledger(e, sym, wasm=None):
    w = wasm or os.path.join(ROOT, '.build/fault_ledger.wasm')
    e.p.set_anonymous_sender()   # the canister's creator is its controller, and install_code is sent as the anonymous sender
    return e.pic.install(w, enc((LedgerInit, {'symbol': sym, 'decimals': 8, 'fee': 10_000, 'minter': MINTER.to_str(),
                                              'initial': [(u.to_str(), BIG) for u in e.users]})))


def alt_wasm():
    """the test ledger's module with one more custom section: the same code, a hash not on ledgerModules"""
    w = open(os.path.join(ROOT, '.build/fault_ledger.wasm'), 'rb').read()
    name = b'a58-other'; body = bytes([len(name)]) + name + b'\x00'
    ap = os.path.join(tempfile.gettempdir(), f'fault_ledger_a58_{os.getpid()}.wasm'); open(ap, 'wb').write(w + b'\x00' + bytes([len(body)]) + body)
    return ap


def snap(e):
    return (sorted(json.dumps(plain(t), sort_keys=True) for t in e.q(e.x, 'listTokens')),
            json.dumps(plain(e.q(e.x, 'getLaunchers')), sort_keys=True), e.q(e.x, 'rowCount'))


def lst(e, who_, led, minp=0):
    return e.call(who_, e.x, 'launcherListToken', (ListArgL, {'ledger': led.to_str(), 'minPosition': minp}))


def reg(e, l, can, bps=1_000):
    e.call(GOV, e.x, 'dao_register_launcher', (LauncherArg, {'launcher': l.to_str(), 'maxShareBps': bps, 'canList': [] if can is None else [can]}))


def token(e, led):
    t = [x for x in e.q(e.x, 'listTokens') if x['ledger'].to_str() == led.to_str()]
    return plain(t[0]) if t else None


def list_rows(e):
    out = []
    for rid in range(1, e.q(e.x, 'rowCount')):
        r = e.q(e.x, 'getRow', (Nat, rid))
        if r and plain(r[0])['result'].startswith('listed '): out.append(plain(r[0]))
    return out


def refused(e, who_, led, want, tag):
    before = snap(e)
    r = lst(e, who_, led)
    after = snap(e)
    ok = 'err' in r and want in r['err'] and before == after
    line(2, ok, f'{tag}: {str(r)[:220]}; unchanged {before == after}')
    return r


def main():
    users = [who(1100 + i) for i in range(6)]
    L1, L2, L3, S, U, _ = users
    e = Env(2, users)
    t0, t1 = e.ledgers
    # 1: a canList launcher lists; the view and the journal row name it
    lv = e.q(e.x, 'getLaunchers')
    line(1, lv['maxLaunchListingsPerDay'] == 10 and lv['listers'] == [], f'default maxLaunchListingsPerDay {lv["maxLaunchListingsPerDay"]}, listers {lv["listers"]}')
    reg(e, L1, True); reg(e, L2, True); reg(e, L3, None)
    a = ledger(e, 'A1')
    r = lst(e, L1, a, 7)
    tk = token(e, a)
    rows = list_rows(e)
    ok = 'ok' in r and tk and tk['listedBy'] == [L1.to_str()] and tk['minPosition'] == 7 and not tk['delisted'] and \
        plain(r['ok'])['listedBy'] == [L1.to_str()] and len(rows) == 1 and L1.to_str() in rows[0]['result'] and a.to_str() in rows[0]['result']
    line(1, ok, f'reply {str(plain(r))[:200]}; token {tk}; rows {rows}')
    line(1, sorted(e.q(e.x, 'getLaunchers')['listers'], key=str) == sorted([L1, L2], key=str) or
         sorted(pstr(x) for x in e.q(e.x, 'getLaunchers')['listers']) == sorted([L1.to_str(), L2.to_str()]), 'listers are L1 and L2')

    # 2: refusals, nothing written
    b = ledger(e, 'B1')
    refused(e, L3, b, 'only a launcher registered to list tokens', '(a) registered without canList')
    refused(e, S, b, 'only a launcher registered to list tokens', '(b) no launcher')
    other = ledger(e, 'OT', alt_wasm())
    refused(e, L1, other, 'is not one known to refuse a repeated transfer', '(c) module not on the list')
    nolog = ledger(e, 'NL')
    Mode = xc.Mode
    e.call(GOV, nolog, 'setFaults', (Text, 'icrc3_get_blocks'), (Vec(Mode), [{'rejectBefore': None}] * 8))
    refused(e, L1, nolog, 'block log did not answer', '(d) no block log')
    refused(e, L1, t0, 'already listed', '(e) listed by governance')
    refused(e, L2, a, 'already listed', '(e) listed by a launcher')
    e.list_token(t1, 0, delist=True)
    refused(e, L1, t1, 'only governance lists it again', '(f) delisted')

    # 3: two calls for one ledger in the same round
    c = ledger(e, 'C1')
    rows0 = len(list_rows(e))
    m1 = e.submit(L1, e.x, 'launcherListToken', (ListArgL, {'ledger': c.to_str(), 'minPosition': 0}))
    m2 = e.submit(L2, e.x, 'launcherListToken', (ListArgL, {'ledger': c.to_str(), 'minPosition': 0}))
    for _ in range(40):
        e.run(1)
        if e.status(m1) is not None and e.status(m2) is not None: break
    r1, r2 = e.status(m1), e.status(m2)
    oks = [x for x in (r1, r2) if x and 'ok' in x]
    errs = [x for x in (r1, r2) if x and 'err' in x]
    winner = L1 if r1 and 'ok' in r1 else L2
    recs = [x for x in e.q(e.x, 'listTokens') if x['ledger'].to_str() == c.to_str()]
    rows = list_rows(e)
    ok = len(oks) == 1 and len(errs) == 1 and 'already listed' in errs[0]['err'] and len(recs) == 1 and \
        token(e, c)['listedBy'] == [winner.to_str()] and len(rows) == rows0 + 1
    line(3, ok, f'replies {str(r1)[:120]} / {str(r2)[:120]}; records {len(recs)}; rows +{len(rows) - rows0}; listedBy {token(e, c)["listedBy"]}')

    # 4: the money setting and the cap
    try:
        e.call(GOV, e.x, 'dao_settings', (Change, {'maxLaunchListingsPerDay': [2]})); line(4, False, 'the trading door took it')
    except Exception as x:
        line(4, 'dao_fee_settings' in str(x), f'trading door: {str(x)[:160]}')
    for bad in (0, 101):
        v = e.call(GOV, e.x, 'validate_dao_fee_settings', (Change, {'maxLaunchListingsPerDay': [bad]}))
        line(4, 'Err' in v and '1..100' in v['Err'], f'bound {bad}: {v}')
    v = e.call(GOV, e.x, 'validate_dao_fee_settings', (Change, {'maxLaunchListingsPerDay': [2]}))
    line(4, 'Ok' in v and 'maxLaunchListingsPerDay 10 -> 2' in v['Ok'], f'validator: {str(v)[:200]}')
    e.call(GOV, e.x, 'dao_fee_settings', (Change, {'maxLaunchListingsPerDay': [2]}))
    pend = e.q(e.x, 'getPendingSettings')
    e.p.set_time(max(e.now(), pend[0]['at']) + 10 ** 9); e.run(2); e.call(GOV, e.x, 'activateSettings')
    line(4, e.q(e.x, 'getLaunchers')['maxLaunchListingsPerDay'] == 2, f'in force: {e.q(e.x, "getLaunchers")["maxLaunchListingsPerDay"]}')
    # L1's listing of A1 is more than 24 hours old now (the settings delay): its window is empty
    d1, d2, d3 = ledger(e, 'D1'), ledger(e, 'D2'), ledger(e, 'D3')
    first_at = e.now()
    r1 = lst(e, L1, d1); e.p.advance_time(3600 * 10 ** 9); e.run(1)
    r2 = lst(e, L1, d2)
    line(4, 'ok' in r1 and 'ok' in r2, f'two listings in 24 hours: {str(r1)[:80]} / {str(r2)[:80]}')
    r3 = refused(e, L1, d3, 'too many', '(cap) the third in 24 hours')
    line(4, 'err' in r3 and r3['err'].startswith('E_LIMIT'), f'code {str(r3)[:80]}')
    e.p.set_time(first_at + 86_400 * 10 ** 9 + 10 ** 9); e.run(1)
    r4 = lst(e, L1, d3)
    line(4, 'ok' in r4, f'24 hours after the first: {str(r4)[:120]}')

    # 5: governance keeps the rest; a removed launcher lists nothing
    e.list_token(d1, 0, delist=True)
    rr = lst(e, L1, d1)
    line(5, 'err' in rr and 'only governance lists it again' in rr['err'], f'relist by the launcher: {str(rr)[:160]}')
    e.list_token(d1, 55)
    tk = token(e, d1)
    line(5, tk['minPosition'] == 55 and not tk['delisted'] and tk['listedBy'] == [L1.to_str()], f'governance relists, sets 55: {tk}')
    e.call(GOV, e.x, 'dao_remove_launcher', (Prin, L2.to_str()))
    f = ledger(e, 'F1')
    refused(e, L2, f, 'only a launcher registered to list tokens', '(a) a removed launcher')
    line(5, L2.to_str() not in [pstr(x) for x in e.q(e.x, 'getLaunchers')['listers']], 'removed launcher not a lister')
    line(5, e.books_ok(), 'books equal the ledgers')

    # 6: upgrade from the previous release
    frm = os.environ.get('XC_FROM')
    if not frm:
        line(6, False, 'XC_FROM not set')
    else:
        e2 = Env(2, users, exchange_wasm=frm)
        e2.call(GOV, e2.x, 'dao_register_launcher', (OldLauncherArg, {'launcher': L1.to_str(), 'maxShareBps': 1_000}))
        e2.call(GOV, e2.x, 'dao_register_launcher', (OldLauncherArg, {'launcher': L2.to_str(), 'maxShareBps': 2_000}))
        e2.list_token(e2.ledgers[1], 0, delist=True)
        old_fields = set(plain(e2.q(e2.x, 'listTokens')[0]))   # the fields the previous release answers with
        def keep(x):
            return (sorted(json.dumps({k: v for k, v in plain(t).items() if k in old_fields}, sort_keys=True) for t in e2.q(e2.x, 'listTokens')),
                    sorted(json.dumps(plain(p)) for p in e2.q(e2.x, 'getLaunchers')['launchers']))
        before = keep(e2)
        e2.stop_upgrade_start()
        after = keep(e2)
        lv = e2.q(e2.x, 'getLaunchers')
        nl = [plain(t)['listedBy'] for t in e2.q(e2.x, 'listTokens')]
        r = lst(e2, L1, ledger(e2, 'G1'))
        line(6, before == after and lv['listers'] == [] and all(x == [] for x in nl) and 'err' in r and 'only a launcher registered' in r['err'],
             f'tokens and launchers kept {before == after}; listers {lv["listers"]}; listedBy {nl}; listing after {str(r)[:120]}')
        line(6, e2.books_ok(), 'books after the upgrade')

    os.makedirs(sys.argv[1], exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(sys.argv[1], 'a58_listing.json'), 'w'))
    print('a58_listing:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 6 else 1)


if __name__ == '__main__':
    main()
