"""The module each token's ledger was last read as (tokenModule, TokenView.moduleHash), and the removal rule of
ledgerModules: a module still the last read of a token's ledger stays on the list.
Lines:
  1 a listing records its ledger's module (TokenView.moduleHash = the module's SHA-256); a later read records the
    module the ledger runs then (the ledger upgraded to another module on the list, then listed again);
  2 a ledgerModules change that leaves out a module a token's ledger was last read as is refused, by the validator
    and by the door, naming the module and the token; a delisted token's module stays too (its exits still pay); a
    module no token, launch or launch-module setting uses is removed (validator Ok, in force after the delay);
  3 the record survives an upgrade to the steady twin;
  4 an upgrade from the previous release (XC_FROM): tokens listed before have no record; the first ledgerModules
    change judged after the upgrade reads their modules, and from then the removal rule holds for them.
  XC_WASM=<module> XC_UPGRADE_WASM=<its steady twin> XC_FROM=<previous release> python3 test/py/a58_modules.py <run_dir>"""
import hashlib, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc

for n in ('moduleHash', 'current', 'pending', 'hash', 'name', 'ledger', 'Ok', 'Err', 'symbol', 'delisted'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

SEC = 10 ** 9
LINES = {}
LM = Rec({'hash': Blob, 'name': Text})
ModChange = Rec({'ledgerModules': Opt(Vec(LM))})
OTHER = os.path.join(ROOT, '.build/ledger-applies-repeat.wasm')   # another module with the test ledger's interface


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:600], flush=True)


def mh(e, led):
    t = [x for x in e.q(e.x, 'listTokens') if x['ledger'].to_str() == led.to_str()]
    v = t[0].get('moduleHash') if t else None
    return bytes(v[0]).hex() if v else None


def cur(e): return [{'hash': bytes(x['hash']), 'name': x['name']} for x in e.q(e.x, 'getLedgerModules')['current']]
def vf(e, lst): return e.call(GOV, e.x, 'validate_dao_fee_settings', (ModChange, {'ledgerModules': [lst]}))


def adopt(e, lst):
    e.call(GOV, e.x, 'dao_fee_settings', (ModChange, {'ledgerModules': [lst]}))
    e.p.advance_time((e.q(e.x, 'getSettings')['settingsDelaySec'] + 10) * SEC); e.run(4)
    e.call(e.users[0], e.x, 'activateSettings')
    return [bytes(x['hash']).hex() for x in e.q(e.x, 'getLedgerModules')['current']]


def door_refuses(e, lst):
    try:
        e.call(GOV, e.x, 'dao_fee_settings', (ModChange, {'ledgerModules': [lst]}))
        return False
    except Exception:
        return e.q(e.x, 'getLedgerModules')['pending'] == []


def main(run_dir):
    lp, u = who(1700), who(1701)
    test_h = hashlib.sha256(open(os.path.join(ROOT, '.build/fault_ledger.wasm'), 'rb').read()).hexdigest()
    other_raw = open(OTHER, 'rb').read()
    other_h = hashlib.sha256(other_raw).hexdigest()
    e = Env(2, [lp, u])
    t0, t1 = e.ledgers

    # 1: the listing records the module
    line(1, mh(e, t0) == test_h and mh(e, t1) == test_h, f'listed: {mh(e, t0)}, {mh(e, t1)} (the test ledger {test_h[:16]})')

    # 2: a module in use stays; an unused one goes
    unused = {'hash': hashlib.sha256(b'a58 unused module').digest(), 'name': 'unused'}
    other = {'hash': bytes.fromhex(other_h), 'name': 'test ledger, other build'}
    now = adopt(e, cur(e) + [unused, other])
    line(2, unused['hash'].hex() in now and other_h in now, f'two entries added: {len(now)} entries')
    without_test = [m for m in cur(e) if m['hash'].hex() != test_h]
    v = vf(e, without_test)
    line(2, 'Err' in v and test_h in v['Err'] and 'the ledger of the token T' in v['Err'] and door_refuses(e, without_test),
         f'leaving out the module in use: {v}')
    without_unused = [m for m in cur(e) if m['hash'] != unused['hash']]
    v = vf(e, without_unused)
    now = adopt(e, without_unused) if 'Ok' in v else []
    line(2, 'Ok' in v and unused['hash'].hex() not in now and test_h in now, f'leaving out the unused one: {str(v)[:160]}; now {len(now)} entries')

    # 1: a later read records the module the ledger runs then
    e.p.set_anonymous_sender()
    arg = enc((LedgerInit, {'symbol': 'T1', 'decimals': 8, 'fee': 10_000, 'minter': MINTER.to_str(), 'initial': []}))
    e.pic.upgrade(t1, OTHER, arg)
    before = mh(e, t1)
    e.list_token(t1, 0)
    line(1, before == test_h and mh(e, t1) == other_h, f'after the ledger upgrade: {before[:16]} -> {(mh(e, t1) or "")[:16]} ({other_h[:16]})')
    without_other = [m for m in cur(e) if m['hash'].hex() != other_h]
    v = vf(e, without_other)
    line(2, 'Err' in v and other_h in v['Err'] and t1.to_str() in v['Err'], f'the module read last stays: {str(v)[:200]}')
    e.list_token(t1, 0, delist=True)
    v = vf(e, without_other)
    line(2, 'Err' in v and v['Err'].startswith('E_INVALID: ') and 'delisted' in v['Err'], f'a delisted token keeps its module: {str(v)[:200]}')
    e.list_token(t1, 0)

    # 3: across an upgrade to the steady twin
    e.stop_upgrade_start()
    line(3, mh(e, t0) == test_h and mh(e, t1) == other_h and 'Err' in vf(e, without_other), f'after the upgrade: {mh(e, t0)[:16]}, {(mh(e, t1) or "")[:16]}')
    line(2, e.books_ok(), 'books equal the ledgers')

    # 4: from the previous release
    frm = os.environ.get('XC_FROM')
    if not frm:
        line(4, False, 'XC_FROM not set')
    else:
        e2 = Env(2, [lp, u], exchange_wasm=frm)
        e2.stop_upgrade_start()
        none_before = mh(e2, e2.ledgers[0]) is None and mh(e2, e2.ledgers[1]) is None
        plus = cur(e2) + [unused]
        v1 = vf(e2, plus)
        filled = mh(e2, e2.ledgers[0]) == test_h and mh(e2, e2.ledgers[1]) == test_h
        v2 = vf(e2, [m for m in cur(e2) if m['hash'].hex() != test_h])
        line(4, none_before and 'Ok' in v1 and filled and 'Err' in v2 and test_h in v2['Err'],
             f'no record before {none_before}; a change judged {str(v1)[:60]}; filled {filled}; removal then {str(v2)[:120]}')

    os.makedirs(run_dir, exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(run_dir, 'a58_modules.json'), 'w'))
    print('a58_modules:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 4 else 1)


if __name__ == '__main__':
    main(sys.argv[1])
