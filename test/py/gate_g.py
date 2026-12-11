"""Governance gate, gate G (pass line in docs/TESTS.md).

Proof 1 on PocketIC: every DAO function through the package's own arguments, bounds,
the two settings functions kept apart, governance only, the launch module by hash and upload, DAO fees
forwarded to the fee splitter (built module, hash checked against its build record) with faults.
Proof 2 from the files and the ledgers: SNS governance's live interface parses every proposal, payload
bytes decode to the arguments, sizes and ids, the summary gate, and blockcheck.py over the ledgers.
  python3 test/py/gate_g.py <run_dir>"""
import glob, hashlib, json, os, re, subprocess, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from launchx import *
import blockcheck as BC
import gate7 as G7
from faults import MODES
import launchwasm as LW

E = 10 ** 8
# the built module's interface and its package. XC_DID names an interface file; without it, the interface is the
# candid:service section of the module under test (XC_WASM, as xc.Env installs it), so an argument is never encoded
# against another build's types (didc drops a field the given type lacks without an error). XC_PKG defaults to dao.
def _module_did():
    import tempfile
    w = os.environ.get('XC_WASM') or os.path.join(ROOT, '.build/exchange.wasm')
    fd, path = tempfile.mkstemp(suffix='.did', prefix='module-')
    with os.fdopen(fd, 'w') as f: f.write(LW.module_candid(w))
    return path


GDID = os.environ.get('XC_DID') or _module_did()
SNSDID = os.path.join(ROOT, '.build', 'sns', 'sns_governance.did')
PKG = os.environ.get('XC_PKG') or next((p for p in (os.path.join(ROOT, 'dao'), os.path.join(ROOT, 'dao')) if os.path.isdir(p)),
                                       os.path.join(ROOT, 'dao'))
SPLITTER = os.path.join(ROOT, '.build', 'splitter.wasm')
SPLITTER_SHA = 'daccbe9bfcaa4a8d9c2d86feeb1dddd692ab3af1884d7893b3c7681273f6b997'  # mpv-fee-splitter build/BUILD.md
for n in re.findall(r'([A-Za-z_][A-Za-z0-9_]*)\s*:', open(GDID).read()):
    xc.NAMES[f'_{idl_hash(n)}'] = n
for n in ('Ok', 'Err'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

P1, P2 = [], []


def f1(what): P1.append(what[:400]); print('  P1 FAIL', what[:300], flush=True)
def f2(what): P2.append(what[:400]); print('  P2 FAIL', what[:300], flush=True)


def didc_enc(t, v, did=GDID):
    out = subprocess.run(['didc', 'encode', '-d', did, '-t', t, v], capture_output=True, text=True)
    if out.returncode: raise ValueError(f'didc encode {t}: {out.stderr.strip()[:300]}')
    return bytes.fromhex(out.stdout.strip())


def didc_dec(t, b, did=GDID):
    out = subprocess.run(['didc', 'decode', '-d', did, '-t', t, b.hex()], capture_output=True, text=True)
    if out.returncode: raise ValueError(f'didc decode {t}: {out.stderr.strip()[:300]}')
    return out.stdout.strip()


def unblob(s):
    return bytes(int(h, 16) for h in re.findall(r'\\([0-9a-fA-F]{2})', s))


def blob(b): return ''.join(f'\\{x:02x}' for x in b)


# ── the package files ──

def package():
    out = []
    for f in sorted(glob.glob(os.path.join(PKG, '[0-9][0-9]-*.md'))):
        s = open(f).read()
        m = re.search(r'## Argument\n\n```candid-arg\n(\w+)\n(.*?)\n```', s, re.S)
        fid = re.search(r'function_id = (\d+) : nat64', s)
        reg = re.search(r'AddGenericNervousSystemFunction = record \{\n    id = (\d+) : nat64', s)
        pl = re.search(r'payload = blob "([^"]*)"', s)
        out.append({'file': os.path.basename(f), 'text': s, 'type': m.group(1) if m else None, 'arg': m.group(2) if m else None,
                    'fid': int(fid.group(1)) if fid else None, 'reg': int(reg.group(1)) if reg else None,
                    'blob': pl.group(1) if pl else None})
    return out


def fill(arg, subs):
    for k, v in subs.items(): arg = arg.replace(k, v)
    left = re.findall(r'<[^<>\n]{1,80}>', arg)
    if left: raise ValueError(f'no test value for {left}')
    return arg


def raw(e, sender, method, b):
    """an update call with raw argument bytes; ('ok', reply bytes) or ('reject', text)"""
    try:
        e.p.set_sender(sender)
        return 'ok', e.pic.update(e.x, method, b)
    except Exception as ex:
        return 'reject', str(ex)[:300]


def validation(e, method, b):
    st, r = raw(e, GOV, 'validate_' + method, b)
    if st != 'ok': return ('reject', r)
    v = dec(r)
    return ('Ok', v['Ok']) if 'Ok' in v else ('Err', v['Err'])


class GEnv(LEnv):
    """Two pool tokens (the first is the launch quote token), the gate's settings, no launch module yet."""

    def __init__(self, users, ntokens=2):
        Env.__init__(self, ntokens, users)
        self.quote = self.ledgers[0]
        self.set_settings_f(launchQuote=self.quote.to_str(), graduationTarget=G7.TARGET, launchSupply=G7.SUPPLY,
                            openingSec=G7.OPEN_SEC, launchFee=E)
        w = open(ME_WASM, 'rb').read()
        self.me_wasm, self.me_sha = w, hashlib.sha256(w).digest()
        # journal retention: rows are saved before time moves, so blockcheck can read the ones compacted afterwards
        self.saved, self.saved_at = {}, 0
        adv, st = self.p.advance_time, self.p.set_time
        def advance_time(ns): self.save_rows(self.now() + ns); return adv(ns)
        def set_time(t): self.save_rows(t); return st(t)
        self.p.advance_time, self.p.set_time = advance_time, set_time

    def save_rows(self, until):
        """the receipt and pulls of every row not yet compacted, when the move ends more than an hour after the last save"""
        if until <= self.saved_at + 3600 * 10 ** 9: return
        for rid in range(1, self.q(self.x, 'rowCount')):
            r = self.q(self.x, 'getRow', (Nat, rid))
            if r and r[0]['stage'] != 'compacted': self.saved[rid] = (r[0], self.q(self.x, 'getPulls', (Nat, rid)))
        self.saved_at = self.now()

    def extra_ledger(self, sym):
        lw = os.path.join(ROOT, '.build/fault_ledger.wasm')
        arg = enc((LedgerInit, {'symbol': sym, 'decimals': 8, 'fee': 10_000, 'minter': MINTER.to_str(), 'initial': [(u.to_str(), BIG) for u in self.users]}))
        return self.pic.install(lw, arg)

    def settle_time(self, steps=60, sec=6):
        for _ in range(steps):
            self.p.advance_time(sec * 10 ** 9); self.run(3)

    def activate(self):
        pend = self.q(self.x, 'getPendingSettings')
        if pend:
            self.p.set_time(max(self.now(), pend[0]['at']) + 10 ** 9); self.run(2)
            self.call(GOV, self.x, 'activateSettings')


def launch_module(e, uploader):
    """The module path: governance approves the ICRC-ME module by hash and size, anyone uploads it in pieces."""
    st, r = raw(e, GOV, 'dao_launch_wasm', didc_enc('(WasmArg)', LW.candid_arg(e, e.me_wasm)))
    if st != 'ok': raise AssertionError(f'dao_launch_wasm: {r}')
    for i, r in enumerate(LW.upload(e, uploader, e.me_wasm)):
        if 'ok' not in r: raise AssertionError(f'upload, piece {i + 1}: {r}')
    u = e.q(e.x, 'launchWasmUpload')
    if not u['inUse'] or bytes(u['inUse'][0]) != e.me_sha: raise AssertionError(f'module not in use: {u}')


def install_splitter(e, icp):
    w = open(SPLITTER, 'rb').read()
    if hashlib.sha256(w).hexdigest() != SPLITTER_SHA: raise AssertionError('splitter module differs from its build record')
    T = Rec({'icpLedger': Prin, 'cmc': Prin, 'snsWasm': Prin, 'menesLedger': Prin, 'menesPool': Prin, 'holderCanister': Prin,
             'ledgers': Vec(Rec({'zkLedger': Prin, 'token': Prin})),
             'config': Rec({'shares': Rec({'stakersBps': Nat, 'buybackBps': Nat, 'daoBps': Nat, 'votersBps': Nat}), 'periodSeconds': Nat,
                            'cycleFloor': Nat, 'cycleTarget': Nat, 'maxCyclesIcpPerPeriod': Nat, 'buyMinE8s': Nat, 'buyMaxE8s': Nat,
                            'buyDelayMinSeconds': Nat, 'buyDelayMaxSeconds': Nat, 'maxIcpE8sPerMenes': Nat, 'ballotReadSeconds': Nat})})
    other = who(990).to_str()
    arg = {'icpLedger': icp.to_str(), 'cmc': other, 'snsWasm': other, 'menesLedger': other, 'menesPool': other, 'holderCanister': other, 'ledgers': [],
           'config': {'shares': {'stakersBps': 6500, 'buybackBps': 2000, 'daoBps': 1000, 'votersBps': 500}, 'periodSeconds': 604_800,
                      'cycleFloor': 2_000_000_000_000, 'cycleTarget': 5_000_000_000_000, 'maxCyclesIcpPerPeriod': 1_000_000_000,
                      'buyMinE8s': 10_000_000, 'buyMaxE8s': 50_000_000, 'buyDelayMinSeconds': 3_600, 'buyDelayMaxSeconds': 43_200,
                      'maxIcpE8sPerMenes': 1_000_000, 'ballotReadSeconds': 3_600}}
    cid = e.pic.p.create_canister()
    e.pic.p.add_cycles(cid, 10 ** 15)
    e.pic.install_raw(cid, w, enc((T, arg)), 'install')
    return cid


def forward_legs(e):
    out = []
    for i in range(1, e.q(e.x, 'rowCount')):
        r = e.row(i)
        if r: out += [g for g in r['legs'] if g['why'] == 'DAO fees to the fee splitter']
    return out


# ── proof 1 ──

def proof1(e, users, splitter, pkg, subs, listing):
    lp, tr, stranger = users[0], users[1], users[2]
    t0, t1 = e.ledgers[0], e.ledgers[1]
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10_000 * E, 10_000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    for k in range(10):
        e.swap(tr, t0, 30 * E, [pid], t1); e.swap(tr, t1, 30 * E, [pid], t0)
    e.settle()

    # governance only: every target refuses another caller
    for p in pkg:
        if p['type']:
            st, _ = raw(e, stranger, p['file'] and method_of(p), didc_enc(f'({p["type"]})', fill(p['arg'], subs)))
            if st != 'reject': f1(f'{p["file"]}: a caller other than governance was not refused')

    # bounds and the two settings functions kept apart: Err from the validator, trap from the target, state unchanged
    bad = [('dao_settings', 'Change', '(record { roundSec = opt 1 })', 'roundSec'),
           ('dao_settings', 'Change', '(record { daoFeeDen = opt 6 })', 'dao_fee_settings'),
           ('dao_fee_settings', 'Change', '(record { roundSec = opt 30 })', 'dao_settings'),
           ('dao_fee_settings', 'Change', '(record { daoFeeDen = opt 3 })', 'daoFeeDen'),
           ('dao_settings', 'Change', '(record {})', 'nothing'),
           ('dao_list_token', 'ListArg', f'(record {{ ledger = principal "{t1.to_str()}"; minPosition = 0; delist = true }})', None),
           ('dao_breaker', 'BreakerArg', f'(record {{ ledger = principal "{t1.to_str()}"; on = true; reason = "" }})', 'reason'),
           *wasm_refusals(e),
           ('dao_pay', 'PayArg', f'(record {{ token = principal "{t0.to_str()}"; amount = {10 ** 20}; to = record {{ owner = principal "{lp.to_str()}"; subaccount = null }} }})', 'DAO holds'),
           ('dao_pause', 'bool', '(false)', 'not paused')]
    for method, t, arg, needle in bad:
        b = didc_enc(f'({t})', arg)
        if method == 'dao_list_token':  # delisting the launch quote token is refused; t1 is not the quote: use t0
            b = didc_enc(f'({t})', arg.replace(t1.to_str(), t0.to_str()))
        h0 = e.state_hash(); p0 = e.q(e.x, 'getPendingSettings')
        v = validation(e, method, b)
        st, r = raw(e, GOV, method, b)
        if v[0] != 'Err' or (needle and needle not in v[1]): f1(f'{method} {arg[:60]}: validator {v}')
        if st != 'reject': f1(f'{method} {arg[:60]}: target did not refuse')
        if e.state_hash() != h0 or e.q(e.x, 'getPendingSettings') != p0: f1(f'{method} {arg[:60]}: state changed by a refused call')

    # every package argument: Ok from the validator naming the values, then the target's effect
    by = {p['file']: p for p in pkg}
    def run(fname, check, pre=None):
        p = by[fname]
        b = didc_enc(f'({p["type"]})', fill(p['arg'], subs))
        if pre: pre()
        v = validation(e, method_of(p), b)
        if v[0] != 'Ok': f1(f'{fname}: validator {v}'); return
        for val in expected_words(fill(p['arg'], subs)):
            if val not in v[1]: f1(f'{fname}: validator text does not name {val}: {v[1][:200]}')
        st, r = raw(e, GOV, method_of(p), b)
        if st != 'ok': f1(f'{fname}: target refused: {r}'); return
        try: check()
        except AssertionError as ex: f1(f'{fname}: {ex}')

    def chk_money():
        pend = e.q(e.x, 'getPendingSettings')[0]['settings']
        assert pstr(pend['feeSplitter'][0]) == splitter.to_str() and pend['daoFeeDen'] == 6 and list(pend['feeTiers']) == [500, 3000, 10000], pend
        assert pend['graduationTarget'] == 100_000_000_000 and pend['curveFeeBps'] == 100 and pend['creatorFeeBps'] == 5000, pend
        assert pstr(pend['launchQuote']) == e.ledgers[0].to_str(), pend
        e.activate()
        s = e.q(e.x, 'getSettings')
        assert pstr(s['feeSplitter'][0]) == splitter.to_str() and s['curveFeeBps'] == 100 and s['creatorFeeBps'] == 5000, s
    run('11-money-settings.md', chk_money)

    def chk_round():
        assert e.q(e.x, 'getPendingSettings')[0]['settings']['roundSec'] == 30
        e.activate(); assert e.q(e.x, 'getSettings')['roundSec'] == 30
    run('17-template-change-round-length.md', chk_round)

    for fname, led in listing:
        def chk_list(led=led):
            t = [x for x in e.q(e.x, 'listTokens') if pstr(x['ledger']) == led.to_str()]
            assert t and t[0]['minPosition'] == 1000 and not t[0]['delisted'], t
        run(fname, chk_list)

    def chk_breaker():
        st_ = e.q(e.x, 'tokenState', (Prin, t1.to_str()))[0]
        assert st_['breaker'] and st_['reason'] == 'test', st_
        r = e.swap(tr, t0, 2 * E, [pid], t1)
        assert 'err' in r or r.get('ok', {}).get('stage', '').startswith('refused'), f'swap with the breaker on: {r}'
    run('18-template-token-breaker.md', chk_breaker)
    raw(e, GOV, 'dao_breaker', didc_enc('(BreakerArg)', f'(record {{ ledger = principal "{t1.to_str()}"; on = false; reason = "" }})'))

    def pause():
        st, r = raw(e, GOV, 'dao_pause', didc_enc('(bool)', '(true)'))
        if st != 'ok': f1(f'pause refused: {r}')
        r2 = e.swap(tr, t0, 2 * E, [pid], t1)
        if 'err' not in r2: f1(f'swap while paused: {r2}')
    def chk_resume():
        r = e.swap(tr, t0, 2 * E, [pid], t1)
        assert r.get('ok', {}).get('stage') in ('done', 'committed'), f'swap after resume: {r}'
    run('16-resume-trading.md', chk_resume, pre=pause)

    # DAO payout from the pools' DAO part (the book is empty: it is collected first)
    before = e.bal(t1, lp)
    def chk_pay():
        e.settle()
        got = e.bal(t1, lp) - before
        assert got == 1_000_000 - 10_000, f'paid {got}'
    run('19-template-pay-dao-fees.md', chk_pay)
    if not e.books_ok(): f1(f'books after the payout {e.books_check()}')

    # launch module: approved by hash, uploaded by a stranger in two pieces; a wrong piece is refused
    def chk_approved():
        u = e.q(e.x, 'launchWasmUpload')
        assert u['approved'] and bytes(u['approved'][0]['sha256']) == e.me_sha and not u['ready'] and not u['inUse'], u
    run('10-approve-launch-module.md', chk_approved)
    w = e.me_wasm
    if LW.pieces_api(e):
        # the pieces as listed: a piece with one byte changed is refused and changes nothing held
        ps = LW.cut(w)
        r = e.call(stranger, e.x, 'uploadLaunchWasm', (Blob, list(ps[0])))
        held = e.q(e.x, 'launchWasmUpload')['received']
        wrong = bytearray(ps[1]); wrong[100] ^= 1
        r2 = e.call(stranger, e.x, 'uploadLaunchWasm', (Blob, list(bytes(wrong))))
        u = e.q(e.x, 'launchWasmUpload')
        if 'ok' not in r or 'err' not in r2 or 'not in the approved module' not in r2['err'] or u['inUse'] or u['received'] != held or held != len(ps[0]):
            f1(f'wrong piece: first {r}, second {r2}, upload {u}')
        # a piece already held, sent again, is larger than any piece still missing: refused at ingress, nothing changed
        st3, r3 = raw(e, stranger, 'uploadLaunchWasm', enc((Blob, list(ps[0]))))
        if st3 != 'reject' or 'inspect' not in r3 or e.q(e.x, 'launchWasmUpload')['received'] != held:
            f1(f'held piece sent again: {st3} {r3}')
        r4 = e.call(stranger, e.x, 'uploadLaunchWasm', (Blob, list(ps[1])))
        u = e.q(e.x, 'launchWasmUpload')
        if 'ok' not in r4 or not u['inUse'] or bytes(u['inUse'][0]) != e.me_sha:
            f1(f'right pieces: {r4}, upload {u}')
    else:
        w = e.me_wasm; half = len(w) // 2
        e.p.set_sender(stranger)
        r = e.call(stranger, e.x, 'uploadLaunchWasm', (Nat, 0), (Blob, list(w[:half])))
        wrong = bytearray(w[half:]); wrong[100] ^= 1
        r2 = e.call(stranger, e.x, 'uploadLaunchWasm', (Nat, half), (Blob, list(bytes(wrong))))
        u = e.q(e.x, 'launchWasmUpload')
        if 'ok' not in r or 'err' not in r2 or 'match' not in r2['err'] or u['inUse'] or u['received'] != 0:
            f1(f'wrong piece: first {r}, second {r2}, upload {u}')
        r3 = e.call(stranger, e.x, 'uploadLaunchWasm', (Nat, 0), (Blob, list(w[:half])))
        r4 = e.call(stranger, e.x, 'uploadLaunchWasm', (Nat, half), (Blob, list(w[half:])))
        u = e.q(e.x, 'launchWasmUpload')
        if 'ok' not in r3 or 'ok' not in r4 or not u['inUse'] or bytes(u['inUse'][0]) != e.me_sha:
            f1(f'right pieces: {r3} {r4}, upload {u}')
    before_fails = len(G7.FAILS)
    lr = e.launch(users[3], 'Gate token', 'GATE', 10_000)
    if 'ok' not in lr: f1(f'launch with the uploaded module: {lr}')
    else:
        # the target in effect: the package's proposal 11 set the locked 100,000,000,000
        tgt = e.q(e.x, 'getSettings')['graduationTarget']
        if tgt != 100_000_000_000: f1(f'graduationTarget in effect {tgt}, the package sets 100000000000')
        G7.factory_checks(e, lr['ok']['id'], users[3], 10_000, target=tgt)
        for x in G7.FAILS[before_fails:]: f1(f'launch factory check: {x["what"]}')
    return pid


def wasm_refusals(e):
    """dao_launch_wasm arguments the validator refuses, with the word its reason names (docs/TESTS.md, gate G)."""
    if not LW.pieces_api(e): return [('dao_launch_wasm', 'WasmArg', '(record { sha256 = blob "\\00"; size = 5000 })', 'sha256')]
    h = 'blob "' + '\\ab' * 32 + '"'
    rec = lambda size, ps, sha=h: ('dao_launch_wasm', 'WasmArg', f'(record {{ sha256 = {sha}; size = {size}; pieces = vec {{ {"; ".join(ps)} }} }})')
    return [rec(5000, [h], 'blob "\\00"') + ('sha256',),
            rec(5000, []) + ('pieces',),                       # 0 pieces
            rec(3000000, [h] * 4) + ('pieces',),             # 4 pieces
            rec(5000, ['blob "' + '\\ab' * 31 + '"']) + ('32-byte',),   # a piece hash that is not 32 bytes
            rec(3000, [h, h]) + ('pieces',),                   # 3,000 bytes is 1 piece
            rec(2000001, [h, h]) + ('pieces',)]              # 2,000,001 bytes is 3 pieces


def method_of(p):
    m = re.search(r'target_method_name = opt "(\w+)"', p['text'])
    if m: return m.group(1)
    return {1200: 'dao_settings', 1201: 'dao_fee_settings', 1202: 'dao_list_token', 1203: 'dao_pause', 1204: 'dao_breaker',
            1205: 'dao_launch_wasm', 1206: 'dao_pay', 1207: 'dao_register_launcher', 1208: 'dao_remove_launcher',
            1209: 'dao_set_position_cap', 1210: 'dao_announce_upgrade', 1211: 'dao_open_upgrade_now'}[p['fid']]


def expected_words(arg):
    """values the validator must show: every principal and every number of 2 or more digits in the argument"""
    words = re.findall(r'principal "([a-z0-9-]+)"', arg)
    words += [n for n in re.findall(r'(?<![\\0-9a-f])(\d{2,})(?![0-9])', re.sub(r'blob "[^"]*"', '', arg))]
    return words


def forwarding(e, users, splitter, pid):
    """three forwards with faults on the quote ledger, then a forward refused for good returns to the DAO book"""
    lp, tr = users[0], users[1]
    t0, t1 = e.ledgers[0], e.ledgers[1]
    st, r = raw(e, GOV, 'dao_settings', didc_enc('(Change)', '(record { forwardSec = opt 3600; forwardMinFees = opt 10 })'))
    if st != 'ok': f1(f'forward settings: {r}')
    e.activate()
    sp_before = e.bal(t0, splitter); sp1_before = e.bal(t1, splitter)
    n_before = len(BC.parse(e, t0))
    for k in range(3):
        for _ in range(8): e.swap(tr, t0, 30 * E, [pid], t1); e.swap(tr, t1, 30 * E, [pid], t0)
        e.settle()
        for i, l in enumerate((t0,)):
            e.call(GOV, l, 'setRandomFaults', (Nat, 7000 + k), (Nat, 350), (Vec(Mode), MODES), (Vec(Text), ['icrc1_transfer', 'icrc3_get_blocks']))
        e.p.advance_time(3601 * 10 ** 9); e.settle_time(40)
        e.call(GOV, t0, 'setRandomFaults', (Nat, 0), (Nat, 0), (Vec(Mode), []), (Vec(Text), []))
        e.settle_time(60)
    legs = forward_legs(e)
    paid = [g for g in legs if g['state'].startswith('paid')]
    if len(legs) < 3: f1(f'{len(legs)} forwards in 3 periods')
    if any(pstr(g['token']) != t0.to_str() for g in legs): f1('a token the splitter does not list was forwarded')
    if e.bal(t1, splitter) != sp1_before: f1('the splitter received a token it does not list')
    sent = sum(g['amount'] - 10_000 for g in paid)
    # the splitter shares out what it receives, so its balance is no measure; the ledger's blocks are
    to_sp = (splitter.to_str(), b'')
    memos = {b'MX' + bytes([0x4C]) + g['id'].to_bytes(8, 'big') for g in paid}
    got = [b for b in BC.parse(e, t0) if b['to'] == to_sp and b['memo'] in memos]
    if sum(b['amt'] for b in got) != sent or len(got) != len(paid):
        f1(f'splitter blocks with forward memos: {len(got)} blocks, {sum(b["amt"] for b in got)} units; paid legs {len(paid)}, {sent} units')
    # and its balance rises by that sum, less only what the splitter itself sent on: after forwarding began,
    # every block into the splitter is a forward payout, and its ledger balance equals the balance its
    # blocks rebuild (in, less out and the fees it paid)
    bl0 = BC.parse(e, t0)
    stray = [b['i'] for b in bl0[n_before:] if b['to'] == to_sp and b['memo'] not in memos]
    if stray: f1(f'blocks into the splitter that are not forward payouts: {stray}')
    into = sum(b['amt'] for b in bl0 if b['to'] == to_sp)
    out_ = sum(b['amt'] + b['fee'] for b in bl0 if b['from'] == to_sp)
    if e.bal(t0, splitter) != into - out_:
        f1(f'splitter balance {e.bal(t0, splitter)}; from its blocks {into} in, {out_} out')
    if len(paid) != len(legs): f1(f'forward legs not all paid: {[g["state"] for g in legs]}')
    fees = e.q(e.x, 'daoFees')
    if not any(pstr(t) == t1.to_str() and n > 0 for t, n in fees['inPools']): f1(f'the unlisted token\'s DAO part left the pools: {fees}')

    # refused for good: errGeneric on every transfer, no automatic retries -> back to the DAO book, then sent again
    st, r = raw(e, GOV, 'dao_settings', didc_enc('(Change)', '(record { claimAutoRetries = opt 0 })'))
    if st != 'ok': f1(f'retry setting: {r}')
    e.activate(); e.settle_time(30)
    for _ in range(8): e.swap(tr, t0, 30 * E, [pid], t1); e.swap(tr, t1, 30 * E, [pid], t0)
    e.settle()
    e.call(GOV, t0, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'errGeneric': None}] * 40))
    e.p.advance_time(3601 * 10 ** 9); e.settle_time(30)
    back = [g for g in forward_legs(e) if g['state'].startswith('returned')]
    book = dict((pstr(t), n) for t, n in e.q(e.x, 'daoFees')['book'])
    if len(back) != 1: f1(f'refused forward: {[g["state"] for g in forward_legs(e)]}')
    elif book.get(t0.to_str(), 0) < back[0]['amount']: f1(f'refused forward not back in the DAO book: {book}, leg {back[0]["amount"]}')
    e.call(GOV, t0, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))
    e.p.advance_time(3601 * 10 ** 9); e.settle_time(30)
    legs = forward_legs(e)
    if not legs[-1]['state'].startswith('paid'): f1(f'the returned amount was not sent again: {legs[-1]["state"]}')
    if not e.books_ok(): f1(f'books after forwarding {e.books_check()}')
    if not all(a for _, a in e.q(e.x, 'audits')): f1('pool audit failed')
    return legs


# ── proof 2 ──

# The package's ids: 1200-1211, clear of the ranges other packages hold on the same governance.
FIRST_ID = 1200
N_FUNCS = 12
TAKEN = [(1000, 1016, 'the private-swaps package'), (1100, 1103, 'the fee splitter')]
LIVE_GOV = 'c7nfk-eiaaa-aaaaq-aafja-cai'


def live_function_ids():
    """(ids, reserved ids, error) on the live SNS governance: an anonymous query of list_nervous_system_functions"""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        try:
            out = subprocess.run(['dfx', 'canister', '--network', 'ic', 'call', '--identity', 'anonymous', '--query', '--candid', SNSDID,
                                  LIVE_GOV, 'list_nervous_system_functions', '()', '--output', 'json'], capture_output=True, text=True, timeout=180, cwd=d)
        except Exception as x: return [], [], str(x)
    t = out.stdout
    if out.returncode != 0 or '{' not in t: return [], [], (out.stderr or t)[-300:]
    v = json.loads(t[t.index('{'):])
    return [int(f['id']) for f in v['functions']], [int(i) for i in v.get('reserved_ids', [])], None

def proof2(e, pkg, subs, legs):
    ids = [p['reg'] for p in pkg if p['reg'] is not None]
    if len(ids) != len(set(ids)) or sorted(ids) != list(range(FIRST_ID, FIRST_ID + N_FUNCS)): f2(f'function ids {ids}')
    for lo, hi, who_ in TAKEN:
        if any(lo <= i <= hi for i in ids): f2(f'function ids {ids} overlap {lo}-{hi} ({who_})')
    live, reserved, err = live_function_ids()
    if err: f2(f'the live governance could not be read: {err}')
    else:
        used = sorted(set(ids) & (set(live) | set(reserved)))
        if used: f2(f'function ids {used} are already taken or reserved on the live governance')
        print(f'  live governance {LIVE_GOV}: {len(live)} functions, ids {min(live)}..{max(live)}, {len(reserved)} reserved; package ids {min(ids)}..{max(ids)} free', flush=True)
    for p in pkg:
        s = p['text']
        if p['type']:
            arg = fill(p['arg'], subs)
            b = didc_enc(f'({p["type"]})', arg)
            if len(b) > 70000: f2(f'{p["file"]}: payload {len(b)} bytes')
            back = didc_dec(f'({p["type"]})', b)
            if didc_enc(f'({p["type"]})', back) != b: f2(f'{p["file"]}: payload does not decode to its argument')
            if p['blob'] and not p['blob'].startswith('<'):
                if unblob(p['blob']) != didc_enc(f'({p["type"]})', p['arg']): f2(f'{p["file"]}: payload bytes are not the argument encoded')
                h = re.search(r'SHA-256 of the payload ([0-9a-f]{64})', s)
                if not h or h.group(1) != hashlib.sha256(unblob(p['blob'])).hexdigest(): f2(f'{p["file"]}: payload hash in the summary')
        # the whole Proposal record against SNS governance's live interface (00 holds reads, not a proposal)
        if '(not a proposal)' in s.splitlines()[0]: continue
        m = re.search(r'## Payload\n\n.*?```candid\n(.*?)\n```', s, re.S)
        if not m: f2(f'{p["file"]}: no payload block'); continue
        rec = m.group(1)
        rec = re.sub(r'\s*//[^\n]*', '', rec)
        title = re.search(r'## Title \(submitted\)\n\n```text\n(.*?)\n```', s, re.S).group(1)
        summ = re.search(r'## Summary \(submitted\)\n\n```text\n(.*?)\n```', s, re.S).group(1)
        q = lambda t: t.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
        # as submitted: the title and summary are filled first (the summary's reproduce line names this
        # file's own argument), then quoted into the record
        fsubs = dict(subs)
        if p['arg']: fsubs['<the argument above>'] = fill(p['arg'], subs)
        try:
            title, summ = fill(title, fsubs), fill(summ, fsubs)
        except ValueError as ex:
            f2(f'{p["file"]}: title or summary: {ex}'); continue
        rec = rec.replace('"<the title block>"', f'"{q(title)}"').replace('"<the summary block>"', f'"{q(summ)}"')
        if p['type']:
            new_pl = f'payload = blob "{blob(didc_enc("(" + p["type"] + ")", fill(p["arg"], subs)))}"'
            rec = re.sub(r'payload = blob "[^"]*"', lambda _m: new_pl, rec)
        rec = rec.replace('"<the gzipped module, gzip -n -9>"', '"\\00\\61\\73\\6d"')
        try:
            didc_enc('(Proposal)', '(' + fill(rec, subs) + ')', did=SNSDID)
        except ValueError as ex:
            f2(f'{p["file"]}: SNS governance does not parse it: {ex}')
    r = subprocess.run(['./check-summaries.sh', '--allow-unfilled'], cwd=PKG, capture_output=True, text=True)
    if r.returncode != 0: f2(f'check-summaries: {r.stdout[-400:]}')
    found, by_memo = BC.reconcile(e, saved=e.saved)
    for x in found: f2(f'blockcheck: {x}')
    for g in legs:
        if g['state'].startswith('paid'):
            k = (pstr(g['token']), 0x4C, g['id'])
            if len(by_memo.get(k, [])) != 1: f2(f'forward {g["id"]}: {len(by_memo.get(k, []))} blocks with its memo')


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    users = [who(800 + i) for i in range(6)]
    e = GEnv(users)
    splitter = install_splitter(e, e.ledgers[0])
    pkg = package()
    listing_ledgers = {}
    subs = {'<fee splitter id>': splitter.to_str(), '<decision 4: the DAO part of pool fees, as 1/n>': '6', '<decision 4: fee levels>': '3000; 10000',
            '<decision 10: launch quote ledger>': e.ledgers[0].to_str(), '<decision 10: graduation target>': str(G7.TARGET),
            '<decision 11: curve fee>': '100', '<decision 11: creator share>': '5000',
            '<launch module sha256, as \\\\xx bytes>': blob(e.me_sha), '<launch module size>': str(len(e.me_wasm)),
            '<launch module piece sha256s, in order, each as blob>': '; '.join(f'blob "{blob(hashlib.sha256(p).digest())}"' for p in LW.cut(e.me_wasm)),
            '<seconds, 3 to 300>': '30', '<token ledger>': e.ledgers[1].to_str(), '<reason>': 'test', '<amount>': str(1_000_000),
            '<account owner>': users[0].to_str(), '<exchange canister id>': e.x.to_str(), '<forum thread URL>': 'https://forum.dfinity.org/t/1',
            '<commit>': '0' * 40, '<public repository URL>': 'https://example.org/r', '<build command>': 'build',
            '<ICRC-ME public repository URL>': 'https://example.org/m', '<ICRC-ME commit>': '0' * 40, '<launch controller, decision 10>': GOV.to_str(),
            '<payload sha256>': '0' * 64,
            # the module that stands for the MENES ledger in this world: the test ledger module every listed ledger runs
            '<MENES ledger module hash, read from drgmr>': blob(e.modules[0][0])}
    listing = []
    for p in pkg:
        m = re.search(r'ledger = principal "([a-z0-9-]+)"; minPosition = <smallest (\w+) position, in ledger units>', p['arg'] or '')
        if m:
            led = e.extra_ledger(m.group(2))
            subs[m.group(1)] = led.to_str()
            subs[f'<smallest {m.group(2)} position, in ledger units>'] = '1000'
            listing.append((p['file'], led))
    # proposal 11 sets the locked launch quote, the ICP ledger, which is the exchange's default: in this world it is
    # the launch quote ledger the world set (a change to the same value), not the listed ICP stand-in of 12
    subs = {'launchQuote = opt principal "ryjl3-tyaaa-aaaaa-aaaba-cai"': f'launchQuote = opt principal "{e.ledgers[0].to_str()}"', **subs}
    # the sub for the token ledger in 19 is the pool's second token: the payout comes from its DAO part
    subs['<token ledger>'] = e.ledgers[1].to_str()
    try:
        pid = proof1(e, users, splitter, pkg, subs, listing)
        legs = forwarding(e, users, splitter, pid)
        proof2(e, pkg, subs, legs)
    except Exception as ex:
        import traceback; traceback.print_exc()
        f1(f'exception {type(ex).__name__}: {str(ex)[:300]}')
    ok = not P1 and not P2
    print(f'RESULT {"PASS" if ok else "FAIL"}: proof1 findings {len(P1)}; proof2 findings {len(P2)}  ({time.time() - t:.0f}s)')
    json.dump({'pass': ok, 'proof1': P1, 'proof2': P2}, open(os.path.join(run_dir, 'gate_g.json'), 'w'), indent=1)
