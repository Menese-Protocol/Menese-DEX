"""G1 (docs/TESTS.md): no double payout even on a ledger that does not refuse a repeated transfer.

  python3 test/py/nodedup.py <run_dir>

Cases (each on its own PocketIC world, books and audits checked):
  G1-1 a payout the ledger applies, holding its reply past the call's timeout, with deduplication off: one block
  G1-2 the same for a pull (icrc2_transfer_from): one block, credited once
  G1-3 a payout whose first request is held before it applies and released after the repeat: the second block is
       found, the token's breaker trips, `duplicates` records both blocks and the shortfall
  G1-4 the same for a pull: the second transfer's amount goes back to the payer, books equal the ledger
  G1-5 listing: a module not on ledgerModules is refused (validator and target); a listed one is named; the
       setting's door and bounds
  G1-6 a ledger upgraded to a module not on the list: no repeat after doubt, the breaker trips naming it, and the
       item is settled from its blocks"""
import os, sys, json, hashlib, tempfile
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import blockcheck as BC

E = 10 ** 8
SEC = 10 ** 9
results = {}
import xc
for n in ('found', 'watching', 'shortfall', 'item', 'token', 'kind', 'first', 'second', 'amount', 'at', 'pull', 'leg',
          'current', 'pending', 'hash', 'name', 'ledgerModules', 'breaker', 'reason', 'delisted', 'inFlight', 'state', 'why'):
    xc.NAMES[f'_{idl_hash(n)}'] = n
LM = Rec({'hash': Blob, 'name': Text})
ModChange = Rec({'ledgerModules': Opt(Vec(LM))})


def check(name, ok, info):
    results[name] = {'pass': bool(ok), 'info': info}
    print(('PASS ' if ok else 'FAIL ') + name, info, flush=True)


def world(n):
    lp, tr = who(n), who(n + 1)
    e = Env(2, [lp, tr])
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 1000 * E, 1000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    return e, lp, tr, pid, t0, t1


def memo(kind, i): return b'MX' + bytes([kind]) + i.to_bytes(8, 'big')
def blocks_with(e, led, m): return [b for b in BC.parse(e, led) if b['memo'] == m]
def calls_with(e, led, m):
    return sum(n for k, n in e.q(led, 'callsByMemo') if bytes(k) == m)


def fault(e, led, method, modes): e.call(GOV, led, 'setFaults', (Text, method), (Vec(Mode), modes))
def gate(e, led, g, on): e.call(GOV, led, 'setGate', (Text, g), (Bool, on))


def timeout_s(e): return e.q(e.x, 'getSettings')['callTimeoutSec']


def swap_held(e, tr, t0, t1, pid, amt=2 * E):
    """submits the swap, lets it reach its held call, then moves the clock past the call's timeout"""
    m = e.submit(tr, e.x, 'swap', (SwapArgs, e.swap_args(tr, t0, amt, [pid], t1)))
    e.run(6)
    e.p.advance_time((timeout_s(e) + 10) * SEC); e.run(6)
    r = None
    for _ in range(100):
        r = e.status(m)
        if r is not None: break
        e.run(1)
    return r


def books_gap(e):
    """per token: ledger balance minus the books' total (0 when they agree)"""
    return {t: v[0] - v[1] for t, v in e.books_check().items()}


def leg_of(e, row, why='swap output'):
    return [g for g in e.q(e.x, 'getRow', (Nat, row))[0]['legs'] if g['why'] == why]


def alt_wasm():
    """the test ledger's wasm with one more custom section: a module hash not on ledgerModules, the same code"""
    w = open(os.path.join(ROOT, '.build/fault_ledger.wasm'), 'rb').read()
    assert w[:4] == b'\0asm', 'the test ledger wasm is not a raw module'
    name = b'g1-other'; body = bytes([len(name)]) + name + b'\x00'
    alt = w + b'\x00' + bytes([len(body)]) + body
    ap = os.path.join(os.environ.get('TMPDIR') or tempfile.gettempdir(), 'fault_ledger_alt.wasm'); open(ap, 'wb').write(alt)
    return ap, hashlib.sha256(alt).hexdigest()


def g1_payout_once():
    e, lp, tr, pid, t0, t1 = world(80)
    e.call(GOV, t1, 'setDedup', (Bool, False))
    gate(e, t1, 'g', False); fault(e, t1, 'icrc1_transfer', [{'applyThenHold': 'g'}])
    r = swap_held(e, tr, t0, t1, pid)
    if not r or 'ok' not in r: return check('G1-1 payout applied with its reply held, no deduplication: paid once', False, f'swap: {str(r)[:200]}')
    rid = r['ok']['row']
    lid = leg_of(e, rid)[0]['id']; m = memo(0x4C, lid)
    st_after_timeout = leg_of(e, rid)[0]['state']
    e.settle(120, hold=False)
    gate(e, t1, 'g', True); e.run(20); e.settle(60, hold=False)
    leg = leg_of(e, rid)[0]; bl = blocks_with(e, t1, m); calls = calls_with(e, t1, m)
    found, _ = BC.reconcile(e)
    d = e.q(e.x, 'duplicates')
    ok = (len(bl) == 1 and leg['state'] == f'paid {bl[0]["i"]}' and calls == 1 and not found and e.books_ok()
          and not d['found'] and not e.q(e.x, 'tokenState', (Prin, t1.to_str()))[0]['breaker'])
    check('G1-1 payout applied with its reply held, no deduplication: paid once', ok,
          f'after the timeout {st_after_timeout}; final {leg["state"]}; blocks {[b["i"] for b in bl]}; calls with the memo {calls}; '
          f'findings {found[:3]}; books {books_gap(e)}; duplicates {d}')


def g1_pull_once():
    e, lp, tr, pid, t0, t1 = world(82)
    e.call(GOV, t0, 'setDedup', (Bool, False))
    gate(e, t0, 'g', False); fault(e, t0, 'icrc2_transfer_from', [{'applyThenHold': 'g'}])
    r = swap_held(e, tr, t0, t1, pid)
    if not r or 'ok' not in r: return check('G1-2 pull applied with its reply held, no deduplication: credited once', False, f'swap: {str(r)[:200]}')
    rid = r['ok']['row']
    e.settle(120, hold=False)
    gate(e, t0, 'g', True); e.run(20); e.settle(60, hold=False)
    pl = e.q(e.x, 'getPulls', (Nat, rid))[0]; m = memo(0x50, pl['id'])
    bl = blocks_with(e, t0, m); calls = calls_with(e, t0, m)
    row = e.q(e.x, 'getRow', (Nat, rid))[0]
    found, _ = BC.reconcile(e)
    ok = (len(bl) == 1 and pl['state'] == f'credited {bl[0]["i"]}' and calls == 1 and row['stage'] == 'done'
          and not found and e.books_ok() and not e.q(e.x, 'duplicates')['found'])
    check('G1-2 pull applied with its reply held, no deduplication: credited once', ok,
          f'pull {pl["state"]}; row {row["stage"]}; blocks {[b["i"] for b in bl]}; calls with the memo {calls}; findings {found[:3]}; books {books_gap(e)}')


def g1_payout_detect():
    e, lp, tr, pid, t0, t1 = world(84)
    e.call(GOV, t1, 'setDedup', (Bool, False))
    gate(e, t1, 'h', False); fault(e, t1, 'icrc1_transfer', [{'hold': 'h'}])
    r = swap_held(e, tr, t0, t1, pid)
    if not r or 'ok' not in r: return check('G1-3 payout applied twice is detected', False, f'swap: {str(r)[:200]}')
    rid = r['ok']['row']
    g0 = leg_of(e, rid)[0]; lid = g0['id']; m = memo(0x4C, lid)
    e.settle(120, hold=False)                     # the search proves it absent; the repeat is sent and applied
    resent = blocks_with(e, t1, m)
    gate(e, t1, 'h', True); e.run(20)             # the held request is released and applies (no deduplication)
    sweeps = 0
    for sweeps in range(1, 21):
        e.p.advance_time(6 * SEC); e.run(4)
        if e.q(e.x, 'duplicates')['found']: break
    d = e.q(e.x, 'duplicates'); ts = e.q(e.x, 'tokenState', (Prin, t1.to_str()))[0]
    bl = blocks_with(e, t1, m); leg = leg_of(e, rid)[0]
    gap = books_gap(e); short = dict((p.to_str(), n) for p, n in d['shortfall'])
    rec = d['found'][0] if d['found'] else None
    ok = (len(resent) == 1 and len(bl) == 2 and ts['breaker'] and rec is not None and rec['item'] == lid
          and {rec['first'], rec['second']} == {b['i'] for b in bl} and 'leg' in rec['kind']
          and short.get(t1.to_str()) == g0['amount'] and gap[t1.to_str()] == -g0['amount'] and gap[t0.to_str()] == 0)
    check('G1-3 payout applied twice is detected: breaker, duplicates, shortfall', ok,
          f'blocks after the repeat {[b["i"] for b in resent]}; after the release {[b["i"] for b in bl]}; sweeps {sweeps}; '
          f'breaker {ts["breaker"]} ({ts["reason"][:140]}); record {rec}; shortfall {short}; books gap {gap}; leg {leg["state"]}')


def g1_pull_detect():
    e, lp, tr, pid, t0, t1 = world(86)
    e.call(GOV, t0, 'setDedup', (Bool, False))
    gate(e, t0, 'h', False); fault(e, t0, 'icrc2_transfer_from', [{'hold': 'h'}])
    r = swap_held(e, tr, t0, t1, pid)
    if not r or 'ok' not in r: return check('G1-4 pull applied twice is detected', False, f'swap: {str(r)[:200]}')
    rid = r['ok']['row']
    e.settle(120, hold=False)
    pl = e.q(e.x, 'getPulls', (Nat, rid))[0]; m = memo(0x50, pl['id'])
    gate(e, t0, 'h', True); e.run(20)
    sweeps = 0
    for sweeps in range(1, 21):
        e.p.advance_time(6 * SEC); e.run(4)
        if e.q(e.x, 'duplicates')['found']: break
    e.settle(120, hold=False)
    d = e.q(e.x, 'duplicates'); ts = e.q(e.x, 'tokenState', (Prin, t0.to_str()))[0]
    bl = blocks_with(e, t0, m)
    back = leg_of(e, rid, 'returned: a second transfer of one pull')
    rec = d['found'][0] if d['found'] else None
    ok = (len(bl) == 2 and ts['breaker'] and rec is not None and rec['item'] == pl['id'] and 'pull' in rec['kind']
          and len(back) == 1 and back[0]['amount'] == pl['amount'] and back[0]['state'].startswith('paid')
          and not d['shortfall'] and e.books_ok())
    check('G1-4 pull applied twice is detected: breaker, the second transfer returned, books equal', ok,
          f'blocks {[b["i"] for b in bl]}; sweeps {sweeps}; breaker {ts["breaker"]} ({ts["reason"][:140]}); record {rec}; '
          f'returned {[(g["amount"], g["state"]) for g in back]}; books {books_gap(e)}')


def g1_listing():
    e, lp, tr, pid, t0, t1 = world(88)
    p1 = []
    # a module not on the list: the test ledger's code with one more custom section (another hash, the same behaviour)
    ap, bh = alt_wasm()
    other = e.pic.install(ap, enc((LedgerInit, {'symbol': 'OT', 'decimals': 8, 'fee': 10_000, 'minter': MINTER.to_str(), 'initial': []})))
    v = e.call(GOV, e.x, 'validate_dao_list_token', (ListArg, {'ledger': other.to_str(), 'minPosition': 0, 'delist': False}))
    if not ('Err' in v and bh in v['Err']): p1.append(f'validator on a module not on the list: {v}')
    before = [x['ledger'].to_str() for x in e.q(e.x, 'listTokens')]
    try:
        e.call(GOV, e.x, 'dao_list_token', (ListArg, {'ledger': other.to_str(), 'minPosition': 0, 'delist': False})); p1.append('dao_list_token listed it')
    except Exception as x:
        if bh not in str(x): p1.append(f'dao_list_token refused without naming the module: {str(x)[:200]}')
    if [x['ledger'].to_str() for x in e.q(e.x, 'listTokens')] != before: p1.append('listTokens changed')
    # a module on the list: named, with its hash
    th = hashlib.sha256(open(os.path.join(ROOT, '.build/fault_ledger.wasm'), 'rb').read()).hexdigest()
    v2 = e.call(GOV, e.x, 'validate_dao_list_token', (ListArg, {'ledger': t0.to_str(), 'minPosition': 0, 'delist': False}))
    if not ('Ok' in v2 and th in v2['Ok'] and 'test ledger' in v2['Ok']): p1.append(f'validator on a listed module: {v2}')
    # the door and the bounds
    cur = e.q(e.x, 'getLedgerModules')['current']
    def vf(lst, door='validate_dao_fee_settings'): return e.call(GOV, e.x, door, (ModChange, {'ledgerModules': [lst]}))
    plus = [{'hash': bytes(x['hash']), 'name': x['name']} for x in cur] + [{'hash': bytes.fromhex(bh), 'name': 'test ledger, other build'}]
    if 'Ok' not in vf(plus): p1.append(f'a valid change refused: {vf(plus)}')
    if 'Err' not in vf(plus, 'validate_dao_settings'): p1.append('the trading door took a ledgerModules change')
    many = [{'hash': hashlib.sha256(bytes([i])).digest(), 'name': f'm{i}'} for i in range(33)]
    for bad, why in ((many, '33 entries'), ([{'hash': b'\x01' * 31, 'name': 'x'}], 'a 31-byte hash'),
                     ([{'hash': b'\x02' * 32, 'name': ''}], 'an empty name'), ([{'hash': b'\x03' * 32, 'name': 'n' * 65}], 'a 65-character name'),
                     ([{'hash': b'\x04' * 32, 'name': 'a'}, {'hash': b'\x04' * 32, 'name': 'b'}], 'a repeated hash')):
        if 'Err' not in vf(bad): p1.append(f'bounds: {why} accepted')
        try:
            e.call(GOV, e.x, 'dao_fee_settings', (ModChange, {'ledgerModules': [bad]})); p1.append(f'setter took {why}')
        except Exception: pass
    # adopted: effective after the delay, then the other module lists
    e.call(GOV, e.x, 'dao_fee_settings', (ModChange, {'ledgerModules': [plus]}))
    pend = e.q(e.x, 'getLedgerModules')
    if not pend['pending']: p1.append('no pending change')
    e.p.advance_time((e.q(e.x, 'getSettings')['settingsDelaySec'] + 10) * SEC); e.run(4)
    e.call(GOV, e.x, 'activateSettings')   # governance: the inspect admits anyone else only while the exchange is behind
    now_mods = e.q(e.x, 'getLedgerModules')
    if len(now_mods['current']) != len(plus) or now_mods['pending']: p1.append(f'after the delay: {now_mods}')
    try: e.call(GOV, e.x, 'dao_list_token', (ListArg, {'ledger': other.to_str(), 'minPosition': 0, 'delist': False}))
    except Exception as x: p1.append(f'listing after the change refused: {str(x)[:200]}')
    if other.to_str() not in [x['ledger'].to_str() for x in e.q(e.x, 'listTokens')]: p1.append('not listed after the change')
    check('G1-5 listing checks the module; the ledgerModules door and bounds', not p1, f'findings {p1}; refused text {str(v)[:220]}; accepted text {str(v2)[:260]}')


def g1_module_changed():
    e, lp, tr, pid, t0, t1 = world(90)
    ap, ah = alt_wasm()
    arg = enc((LedgerInit, {'symbol': e.q(t1, 'icrc1_symbol'), 'decimals': 8, 'fee': 10_000, 'minter': MINTER.to_str(), 'initial': [(u.to_str(), BIG) for u in (lp, tr)]}))
    e.pic.upgrade(t1, ap, arg)
    gate(e, t1, 'h', False); fault(e, t1, 'icrc1_transfer', [{'hold': 'h'}])
    r = swap_held(e, tr, t0, t1, pid)
    if not r or 'ok' not in r: return check('G1-6 a module changed after listing gets no repeat', False, f'swap: {str(r)[:200]}')
    rid = r['ok']['row']; lid = leg_of(e, rid)[0]['id']; m = memo(0x4C, lid)
    # 6 minutes in 6-s steps while the ledger holds the payout: the release comes well inside the ledger's transaction
    # window (settle() would follow the exchange's next tries, which on a back-off reach past the window)
    for _ in range(60): e.p.advance_time(6 * SEC); e.run(3)
    ts = e.q(e.x, 'tokenState', (Prin, t1.to_str()))[0]; calls = calls_with(e, t1, m); st_mid = leg_of(e, rid)[0]['state']
    gate(e, t1, 'h', True); e.run(20); e.settle(120, hold=False)
    leg = leg_of(e, rid)[0]; bl = blocks_with(e, t1, m)
    ok = (ts['breaker'] and ah in ts['reason'] and calls == 1 and st_mid.startswith('unknown')
          and len(bl) == 1 and leg['state'] == f'paid {bl[0]["i"]}' and e.books_ok())
    check('G1-6 a module changed after listing: no repeat, breaker names it, settled from its blocks', ok,
          f'breaker {ts["breaker"]} ({ts["reason"][:200]}); calls with the memo before the release {calls}; leg then {st_mid}; '
          f'final {leg["state"]}; blocks {[b["i"] for b in bl]}; books {books_gap(e)}')


CASES = {'payout_once': g1_payout_once, 'pull_once': g1_pull_once, 'payout_detect': g1_payout_detect,
         'pull_detect': g1_pull_detect, 'listing': g1_listing, 'module_changed': g1_module_changed}

if __name__ == '__main__':
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    names = sys.argv[2:] or list(CASES)
    for n in names:
        try: CASES[n]()
        except Exception as x:
            import traceback; traceback.print_exc()
            check(f'G1 {n}', False, f'harness exception: {str(x)[:300]}')
    json.dump(results, open(os.path.join(out, 'nodedup.json'), 'w'), indent=1, default=str)
    failing = [k for k, v in results.items() if not v['pass']]
    print(f'RESULT {"PASS" if not failing else "FAIL"}: {len(results)} cases; failing {len(failing)}', flush=True)
