"""G2 (docs/TESTS.md): the launch ledger's refusal of a repeated transfer, pinned on the real module.

  python3 test/py/medup.py <run_dir> [launch.wasm]

The launch module is .build/icrc_me.wasm (the pinned launch ledger) unless a path is given (the plant run gives the
old build). The exchange installs it for a launch, then:
  - pays a curve buyer a leg on the launch ledger at t0 (block b0);
  - at t0 + 12 h + 60 s the deduplication map is filled to its cap (500,000 entries) with transfers of 1 unit, each
    with its own memo and that time as created_at_time. The fill stops at the first TemporarilyUnavailable (the map
    full) or after CAP + 10 transfers applied; the count reached is printed;
  - at t0 + 13 h the leg's identical arguments are sent again as the exchange: the answer must be Duplicate (of b0)
    or TemporarilyUnavailable, never a second block;
  - while the map is full a second buyer's leg is not applied twice: it is paid exactly once, after the map has room;
  - books equal ledger balances, and the ledger's total supply equals the sum of the balances its blocks give.
With MEDUP_CONTROL=1 (the plant run) a control world first resends a leg at t0 + 13 h with no fill, so a second block
there is the old build's timestamp-filter defect, not the cap's eviction."""
import os, sys, json, time
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import xc
from launchx import *
import blockcheck as BC

E = 10 ** 8
SEC = 10 ** 9
H = 3600 * SEC
CAP = 500_000
BATCH = 500
TARGET, SUPPLY, OPEN_SEC = 10_000_000_000, 10 ** 17, 10
GetBlocks = Vec(Rec({'start': Nat, 'length': Nat}))
results = {}
for n in ('log_length', 'blocks', 'id', 'block', 'tx', 'ts', 'amt', 'memo', 'to', 'from', 'fee'):
    xc.NAMES[f'_{idl_hash(n)}'] = n


def check(name, ok, info):
    results[name] = {'pass': bool(ok), 'info': info}
    print(('PASS ' if ok else 'FAIL ') + name, info, flush=True)


def log_len(e, led): return e.q(led, 'icrc3_get_blocks', (GetBlocks, [{'start': 0, 'length': 0}]))['log_length']


def blocks(e, led, lo, hi):
    out = []
    for s0 in range(lo, hi, 1000):
        out += e.q(led, 'icrc3_get_blocks', (GetBlocks, [{'start': s0, 'length': min(1000, hi - s0)}]))['blocks']
    return [(b['id'], BC.val(b['block'])) for b in out]


def world(wasm, users):
    import xc as XC
    XC.APPROVE_MODULES[:] = [hashlib.sha256(open(wasm, 'rb').read()).digest()] if wasm else []
    e = LEnv(users, graduationTarget=TARGET, launchSupply=SUPPLY, openingSec=OPEN_SEC, launchFee=E)
    XC.APPROVE_MODULES[:] = []
    if wasm:
        w = open(wasm, 'rb').read()
        e.set_launch_wasm(w); e.me_sha = hashlib.sha256(w).digest()
    r = e.launch(users[0], 'Dedup pin', 'DDP', 1)
    assert 'ok' in r, r
    lid = r['ok']['id']
    led = e.view(lid)['ledger'][0]
    e.launch_ledgers[led] = 1
    e.p.advance_time((OPEN_SEC + 1) * SEC); e.run(4)
    assert e.view(lid)['stage'] == 'live', e.view(lid)['stage']
    e.p.add_cycles(led, 10 ** 15)   # the fill's instructions are paid; the ledger's cycles guard is not what answers
    return e, lid, led


def buy_leg(e, lid, led, u, gross=10 ** 8):
    r = e.buy(u, lid, gross)
    assert 'ok' in r, r
    rid = r['ok']['row']
    e.settle(60, hold=False)
    row = e.row(rid)
    g = [x for x in row['legs'] if x['why'] == 'tokens bought'][0]
    m = b'MX' + bytes([0x4C]) + g['id'].to_bytes(8, 'big')
    return rid, g, m


def find_memo(e, led, m, *ranges):
    """the blocks with memo m, in the given [lo, hi) ranges (hi None: the log's end); every block when none is given.
    The fill's own blocks carry 8-byte memos of their own, so a range that skips them misses no memo of the
    exchange's"""
    ranges = ranges or ((0, None),)
    out = []
    for lo, hi in ranges:
        out += [(i, v) for i, v in blocks(e, led, lo, log_len(e, led) if hi is None else hi) if bytes(v.get('tx', {}).get('memo', b'')) == m]
    return out


def own_leg(e, led, u, to, k):
    """a transfer the harness sends as u, its arguments kept (docs/TESTS.md, "G2's two harness stops"): for a build whose
    blocks do not record the caller's created_at_time, so a leg's arguments cannot be read back from its block"""
    m = b'MH' + k.to_bytes(8, 'big')
    args = {'from_subaccount': [], 'to': acct(to), 'amount': 1, 'fee': [], 'memo': [list(m)], 'created_at_time': [e.now()]}
    r = e.call(u, led, 'icrc1_transfer', (TransferArgs, args))
    assert 'Ok' in str(r), r
    return args, m


def resend_own(e, led, u, args):
    return e.call(u, led, 'icrc1_transfer', (TransferArgs, args))


def resend_as_exchange(e, led, v):
    """the leg's identical arguments, from its own block, sent with the exchange as the caller"""
    tx = v['tx']
    to = BC.acct_of(tx['to'])
    args = {'from_subaccount': [], 'to': {'owner': to[0], 'subaccount': [list(to[1])] if to[1] else []}, 'amount': tx['amt'],
            'fee': [tx['fee']] if 'fee' in tx else [], 'memo': [list(bytes(tx['memo']))], 'created_at_time': [tx['ts']]}
    return e.call(e.x, led, 'icrc1_transfer', (TransferArgs, args))


step_times = []   # (sent, applied, seconds since the fill began), every 20,000 sent: the pruning cost (review guide 4.11)


def fill(e, led, u, sink, ts, room):
    """transfers of 1 unit from u, each with its own memo and created_at_time ts, BATCH at a time, until one is refused
    as TemporarilyUnavailable or `room` have been applied. Returns (applied, first refusal or None)"""
    applied, k, refusal, t_start = 0, 0, None, time.time()
    while applied < room and refusal is None:
        n = min(BATCH, room - applied)
        ms = [e.submit(u, led, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(sink), 'amount': 1, 'fee': [1],
                                                                 'memo': [list((k + i).to_bytes(8, 'big'))], 'created_at_time': [ts]}))
              for i in range(n)]
        k += n
        # every message of the batch is read once it has an answer (they do not finish in the order sent)
        rs = [None] * n
        for _ in range(400):
            e.run(1)
            for i in [i for i, r in enumerate(rs) if r is None]: rs[i] = e.status(ms[i])
            if all(r is not None for r in rs): break
        if any(r is None for r in rs): raise AssertionError(f'fill: {sum(r is None for r in rs)} of {n} transfers unanswered after 400 rounds')
        for r in rs:
            if isinstance(r, dict) and 'Ok' in r: applied += 1
            elif refusal is None and r is not None: refusal = r
        if k % 20_000 == 0:
            print(f'  fill: {k} sent, {applied} applied, {time.time() - t_start:.0f}s', flush=True)
            step_times.append((k, applied, round(time.time() - t_start)))
    return applied, refusal


def entries_live(e, led, now, before, applied):
    """live deduplication entries: the fill's applied transfers, and the blocks before it that carry a created_at_time
    still inside the window"""
    n = applied
    for _, v in blocks(e, led, 0, before):
        ts = v.get('tx', {}).get('ts')
        if ts is not None and ts + 24 * H + 60 * SEC >= now: n += 1
    return n


def supply_check(e, led):
    """replays every block: per-account balances against icrc1_balance_of, and their sum against total supply"""
    bal = {}
    def add(a, x):
        if a is None: return
        bal[a] = bal.get(a, 0) + x
    for _, v in blocks(e, led, 0, log_len(e, led)):
        tx = v.get('tx', {}); bt = v.get('btype') or tx.get('op')
        amt = tx.get('amt', 0); fee = v.get('fee', tx.get('fee', 0)) or 0
        frm, to, sp = BC.acct_of(tx.get('from')), BC.acct_of(tx.get('to')), BC.acct_of(tx.get('spender'))
        if bt in ('1mint', 'mint'): add(to, amt)
        elif bt in ('1burn', 'burn'): add(frm, -(amt + fee))
        elif bt in ('2approve', 'approve'): add(frm, -fee)
        else: add(frm, -(amt + fee)); add(to, amt)
    wrong = []
    for (o, s), x in bal.items():
        got = e.q(led, 'icrc1_balance_of', (Account, {'owner': o, 'subaccount': [list(s)] if s else []}))
        if got != x: wrong.append((o[:10], s.hex()[:8], got, x))
    tot = e.q(led, 'icrc1_total_supply')
    return tot, sum(bal.values()), wrong[:5], len(bal)


def control(wasm):
    users = [who(840 + i) for i in range(4)]
    e, lid, led = world(wasm, users)
    t0 = e.now()
    _, g, m = buy_leg(e, lid, led, users[1])
    (b0, v0), = find_memo(e, led, m)
    own = None
    if 'ts' not in v0.get('tx', {}):
        own = own_leg(e, led, users[1], users[0], 1); m = own[1]; (b0, v0), = find_memo(e, led, m)
        print('  control: the leg block has no tx.ts on this build: the harness transfer is resent', flush=True)
    e.p.set_time(t0 + 13 * H); e.run(2)
    r = resend_own(e, led, users[1], own[0]) if own else resend_as_exchange(e, led, v0)
    bl = find_memo(e, led, m)
    check('G2 control: a resend at t0 + 13 h with no fill', len(bl) == 1,
          f'answer {str(r)[:120]}; blocks with the memo {[i for i, _ in bl]}')


def main(wasm):
    users = [who(800 + i) for i in range(6)]
    creator, u1, u2, uf, sink = users[0], users[1], users[2], users[3], who(899)
    e, lid, led = world(wasm, users)
    mod = e.status_of(GOV, led)['module_hash'].hex()
    t0 = e.now()
    _, g1, m1 = buy_leg(e, lid, led, u1)
    (b0, v0), = find_memo(e, led, m1)
    own = None
    if 'ts' not in v0.get('tx', {}):
        own = own_leg(e, led, u1, creator, 2); m1 = own[1]; (b0, v0), = find_memo(e, led, m1)
        print('  the leg block has no tx.ts on this build: the harness transfer is the one resent', flush=True)
    else:
        print('  the exchange leg is resent (its block records created_at_time)', flush=True)
    buy_leg(e, lid, led, uf, 10 ** 9)                   # the filler's own tokens
    have = e.q(led, 'icrc1_balance_of', (Account, acct(uf)))
    assert have >= 2 * (CAP + 10), f'filler holds {have}'
    tf = t0 + 12 * H + 60 * SEC
    e.p.set_time(tf); e.run(2)
    before = log_len(e, led)
    t_fill = time.time()
    applied, refusal = fill(e, led, uf, sink, tf, CAP + 10)
    secs = time.time() - t_fill
    after = log_len(e, led)
    live = entries_live(e, led, e.now(), before, applied)
    full = refusal is not None and 'TemporarilyUnavailable' in str(refusal)
    cyc = e.p.get_cycles_balance(led)
    check('G2 fill: the map reaches its cap', full or applied >= CAP,
          f'module {mod[:16]}; fill transfers applied {applied}; live entries {live}; first refusal {str(refusal)[:100]}; '
          f'ledger cycles {cyc}; blocks {before} -> {after}; {secs:.0f}s')
    # the resend inside the window
    e.p.set_time(t0 + 13 * H); e.run(2)
    r = resend_own(e, led, u1, own[0]) if own else resend_as_exchange(e, led, v0)
    bl = find_memo(e, led, m1, (0, before), (after, None))
    ok = (('Duplicate' in str(r) and str(b0) in str(r)) or 'TemporarilyUnavailable' in str(r)) and len(bl) == 1
    check('G2 resend at t0 + 13 h: Duplicate or TemporarilyUnavailable, one block', ok,
          f'answer {str(r)[:140]}; b0 {b0}; blocks with the memo {[i for i, _ in bl]}')
    # a leg paid while the map is full
    rid2, g2, m2 = None, None, None
    r2 = e.buy(u2, lid, 10 ** 8)
    rid2 = r2['ok']['row']
    for _ in range(20): e.p.advance_time(10 * SEC); e.run(2)
    g2 = [x for x in e.row(rid2)['legs'] if x['why'] == 'tokens bought'][0]
    m2 = b'MX' + bytes([0x4C]) + g2['id'].to_bytes(8, 'big')
    while_full = (g2['state'], len(find_memo(e, led, m2, (after, None))))
    # room: the fill's entries expire 24 h + 2 min after their time
    e.p.set_time(tf + 24 * H + 5 * 60 * SEC); e.run(2)
    for _ in range(40):
        e.p.advance_time(30 * SEC); e.run(3)
        if e.row(rid2)['legs'] and [x for x in e.row(rid2)['legs'] if x['id'] == g2['id']][0]['state'].startswith('paid'): break
    e.settle(120, hold=False)
    g2n = [x for x in e.row(rid2)['legs'] if x['id'] == g2['id']][0]
    bl2 = find_memo(e, led, m2, (after, None))
    ok2 = len(bl2) == 1 and g2n['state'] == f'paid {bl2[0][0]}' and not while_full[0].startswith('paid') and e.books_ok()
    check('G2 a leg paid while the map is full: once, after the map has room', ok2,
          f'while full {while_full}; final {g2n["state"]}; blocks with its memo {[i for i, _ in bl2]}; books {e.books_ok()}')
    tot, s, wrong, n = supply_check(e, led)
    check('G2 total supply equals the sum of balances', tot == s and not wrong, f'supply {tot}; sum {s}; accounts {n}; differing {wrong}')


if __name__ == '__main__':
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    wasm = sys.argv[2] if len(sys.argv) > 2 else None
    try:
        if os.environ.get('MEDUP_CONTROL') == '1': control(wasm)
        main(wasm)
    except Exception as x:
        import traceback; traceback.print_exc()
        check('G2 harness', False, f'harness exception: {str(x)[:300]}')
    json.dump({'results': results, 'fill_steps': step_times}, open(os.path.join(out, 'medup.json'), 'w'), indent=1, default=str)
    failing = [k for k, v in results.items() if not v['pass']]
    print(f'RESULT {"PASS" if not failing else "FAIL"}: {len(results)} checks; failing {len(failing)}', flush=True)
