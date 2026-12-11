"""The notice before an upgrade, enforced by preupgrade: the wedge tests, all on PocketIC. Upgrades here go straight
to install_code (Pic.install_raw), not through the test worlds' normal path, so that a refusal is seen.
Lines:
  1 with no notice an upgrade is refused (install_code fails), the exchange answers as before with its state unchanged
    (module hash, getRow on known rows, books), and it is not wedged (line 2 then upgrades it); an upgrade from the
    previous release (XC_FROM), whose preupgrade has no notice rule, goes through without one;
  2 dao_announce_upgrade: the notice shows the module's SHA-256 and opensAt = now + upgradeNoticeSec; an upgrade one
    second before opensAt is refused; at opensAt it goes through, state kept; the notice is cleared, and the next
    upgrade without a new notice is refused;
  3 dao_open_upgrade_now: the upgrade goes through at once; the validator states the reason; the notice is cleared;
  4 the doors and the setting: a hash that is not 32 bytes and an empty reason refused by both validators; only
    governance calls the doors; upgradeNoticeSec refused below 3 days and above 14, a change to 3 days in force after
    the delay, and the next announcement opens 3 days on.
  XC_WASM=<module> XC_UPGRADE_WASM=<its steady twin> XC_FROM=<previous release> python3 test/py/a58_notice.py <run_dir>"""
import hashlib, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc

xc.ANNOUNCE_AT_START = False   # the cases give each notice themselves

SEC = 10 ** 9
LINES = {}
UArg = Rec({'moduleHash': Blob, 'reason': Text})
NoticeChange = Rec({'upgradeNoticeSec': Opt(Nat)})


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:600], flush=True)


def installed_hash(e, path): return hashlib.sha256(e.pic.as_installed(open(path, 'rb').read())).digest()


xc.NAMES[f'_{idl_hash("module_hash")}'] = 'module_hash'


def module_hash(e):
    """the exchange's module hash as the IC reports it (canister_status, sent by the controller)"""
    m = e.mgmt_submit('canister_status', e.x)
    for _ in range(20):
        st = e.status(m)
        if st is not None: return bytes(st['module_hash'][0]).hex()
        e.run(1)
    raise SystemExit('canister_status gave no reply')


def raw_upgrade(e, path):
    """stop, install_code (upgrade, memory kept), start, as SNS root does; True if install_code went through"""
    m = e.mgmt_submit('stop_canister', e.x)
    for _ in range(400):
        if e.status(m) is not None: break
        e.p.advance_time(2 * SEC); e.run(1)
    ok = True
    for _ in range(30):
        raw_upgrade.at = e.now() // SEC   # the second install_code runs in
        try:
            e.pic.install_raw(e.x, open(path, 'rb').read(), e.install_arg(), 'upgrade')
            ok = True
            break
        except Exception as x:
            ok = False
            raw_upgrade.last = str(x)
            # the subnet's limit on install_code instructions after an earlier install is transient: wait it out
            if 'rate limited' not in raw_upgrade.last: break
            e.p.advance_time(SEC); e.run(1)
    m2 = e.mgmt_submit('start_canister', e.x)
    for _ in range(20):
        if e.status(m2) is not None: break
        e.run(1)
    if ok: e.xw_now = path
    return ok


def snapshot(e, rows):
    # a row's outcome, which compaction keeps (the journal's retention compacts rows once retentionSec has passed)
    return (json.dumps([str(e.q(e.x, 'getRow', (Nat, r))[0]['outcome']) for r in rows]), e.books_ok(),
            json.dumps([str(p) for p in e.q(e.x, 'listPools')]), module_hash(e))


def notice(e):
    n = e.q(e.x, 'getUpgradeNotice')
    return n['notice'][0] if n['notice'] else None


def announce(e, path, door='dao_announce_upgrade', reason='a58 notice test'):
    e.call(GOV, e.x, door, (UArg, {'moduleHash': installed_hash(e, path), 'reason': reason}))
    return notice(e)


def main(run_dir):
    lp, u = who(1800), who(1801)
    up = os.environ['XC_UPGRADE_WASM']
    e = Env(2, [lp, u])
    t0, t1 = e.ledgers
    r = e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 100 * 10 ** 8, 100 * 10 ** 8); e.settle(30, hold=False)
    pid = e.q(e.x, 'listPools')[0]['id']
    s = e.swap(u, t0, 10 ** 8, [pid], t1); e.settle(30, hold=False)
    rows = [r['ok']['row'], s['ok']['row']]
    sec = lambda: e.now() // SEC

    # 1: no notice
    before = snapshot(e, rows)
    ok = raw_upgrade(e, up)
    after = snapshot(e, rows)
    line(1, not ok and 'no upgrade was announced' in getattr(raw_upgrade, 'last', '') and before == after and after[1],
         f'refused {not ok}: {getattr(raw_upgrade, "last", "")[-160:]}; state unchanged {before == after}')

    # 2: the announced path
    nsec = e.q(e.x, 'getUpgradeNotice')['upgradeNoticeSec']
    n = announce(e, up)
    line(2, n is not None and bytes(n['moduleHash']) == installed_hash(e, up) and n['opensAt'] == sec() + nsec and n['now'] is False,
         f'notice {n and (bytes(n["moduleHash"]).hex()[:16], n["opensAt"] - sec())} with upgradeNoticeSec {nsec}')
    e.p.advance_time((n['opensAt'] - sec() - 120) * SEC); e.run(1)   # stopping the canister moves the clock a few seconds
    early = raw_upgrade(e, up)
    line(2, not early and raw_upgrade.at < n['opensAt'] and 'may be installed from second' in getattr(raw_upgrade, 'last', ''),
         f'inside the window (install at second {raw_upgrade.at}, opens {n["opensAt"]}): refused {not early}')
    before = snapshot(e, rows)
    if sec() < n['opensAt']: e.p.advance_time((n['opensAt'] - sec()) * SEC); e.run(1)
    ok = raw_upgrade(e, up)
    after = snapshot(e, rows)
    if before[:3] != after[:3]:
        for i in range(3):
            if before[i] != after[i]: print(f'    differs at {i}: before {str(before[i])[:700]}\n    after  {str(after[i])[:700]}', flush=True)
    line(2, ok and before[:3] == after[:3] and after[1] and after[3] == installed_hash(e, up).hex() and notice(e) is None,
         f'at opensAt: upgraded {ok}; state kept {before[:3] == after[:3]}; module {after[3][:16]}; notice after {notice(e)}')
    again = raw_upgrade(e, up)
    line(2, not again and 'no upgrade was announced' in getattr(raw_upgrade, 'last', ''), f'the next upgrade needs its own notice: upgraded {again}; {getattr(raw_upgrade, "last", "")[:200]}')

    # 3: the emergency door
    v = e.call(GOV, e.x, 'validate_dao_open_upgrade_now', (UArg, {'moduleHash': installed_hash(e, up), 'reason': 'a ledger stopped answering'}))
    n = announce(e, up, 'dao_open_upgrade_now', 'a ledger stopped answering')
    before = snapshot(e, rows)
    ok = raw_upgrade(e, up)
    line(3, 'Ok' in v and 'a ledger stopped answering' in v['Ok'] and n['now'] is True and n['opensAt'] <= sec() and ok and before[:3] == snapshot(e, rows)[:3] and notice(e) is None,
         f'validator {str(v)[:120]}; upgraded at once {ok}; notice after {notice(e)}')

    # 4: the doors and the setting
    for door in ('validate_dao_announce_upgrade', 'validate_dao_open_upgrade_now'):
        b1 = e.call(GOV, e.x, door, (UArg, {'moduleHash': b'\x01' * 31, 'reason': 'x'}))
        b2 = e.call(GOV, e.x, door, (UArg, {'moduleHash': b'\x01' * 32, 'reason': ''}))
        line(4, 'Err' in b1 and '32-byte' in b1['Err'] and 'Err' in b2 and 'reason' in b2['Err'], f'{door}: {b1}; {b2}')
    for door in ('dao_announce_upgrade', 'dao_open_upgrade_now'):
        try:
            e.call(u, e.x, door, (UArg, {'moduleHash': b'\x01' * 32, 'reason': 'x'}))
            line(4, False, f'{door} took a call from a user')
        except Exception:
            line(4, notice(e) is None, f'{door}: a user is refused')
    for bad in (259_199, 1_209_601):
        v = e.call(GOV, e.x, 'validate_dao_fee_settings', (NoticeChange, {'upgradeNoticeSec': [bad]}))
        line(4, 'Err' in v and '259200..1209600' in v['Err'], f'upgradeNoticeSec {bad}: {v}')
    e.call(GOV, e.x, 'dao_fee_settings', (NoticeChange, {'upgradeNoticeSec': [259_200]}))
    e.p.advance_time((e.q(e.x, 'getSettings')['settingsDelaySec'] + 10) * SEC); e.run(4)
    e.call(lp, e.x, 'activateSettings')
    n = announce(e, up)
    line(4, e.q(e.x, 'getUpgradeNotice')['upgradeNoticeSec'] == 259_200 and n['opensAt'] == sec() + 259_200,
         f'in force {e.q(e.x, "getUpgradeNotice")["upgradeNoticeSec"]}; opens in {n["opensAt"] - sec()} s')
    e.p.advance_time(259_201 * SEC); e.run(2)
    line(4, raw_upgrade(e, up) and notice(e) is None and e.books_ok(), 'upgraded after 3 days')

    # 1: from the previous release, whose preupgrade has no notice rule
    frm = os.environ.get('XC_FROM')
    if not frm:
        line(1, False, 'XC_FROM not set')
    else:
        e2 = Env(2, [lp, u], exchange_wasm=frm)
        ok = raw_upgrade(e2, up)
        ok2 = raw_upgrade(e2, up)
        line(1, ok and not ok2 and e2.books_ok(), f'from the previous release without a notice: {ok}; the next one without: refused {not ok2}')

    os.makedirs(run_dir, exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(run_dir, 'a58_notice.json'), 'w'))
    print('a58_notice:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 4 else 1)


if __name__ == '__main__':
    main(sys.argv[1])
