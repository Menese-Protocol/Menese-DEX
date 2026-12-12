"""Settling doubt without a vote, case 1: a token whose ledger module left ledgerModules (noRepeat).
Each world upgrades the test ledger t1 to a module not on the list (nodedup.py's alt_wasm), so a payout found absent
after doubt gets no repeat and the token enters noRepeat. The balance reconciliation only marks payouts paid; it
never sends one.

Lines (docs/TESTS.md, settling doubt):
  1 (i)   not applied (d = 0): left for governance, no transfer made: the payout stays unpaid with one call at the
          ledger, the reading says d = 0 and governance, no "settled by reconciliation" row; books equal the ledger.
          When the first request applies afterwards, the payout is paid from its block, once;
  2 (ii)  applied, alone (d = its amount): marked paid as "paid (settled by reconciliation, row N)", row N a journal
          row "settled by reconciliation" with balance, books and d; no second transfer; books equal the ledger;
  3 (iii) a 1-unit gift before the reading, with a doubtful payout applied and with it not applied: nothing is sent
          again or marked paid, and ledger - books equals the gift;
  4 (iv)  two doubtful payouts, one applied: both left for governance, no new transfer;
  5 (v)   a token in auditStop is never read or settled this way;
  6 (vi)  the module back on ledgerModules: repeats resume without a vote, each payout is paid once;
  7       no reading is taken while a payout in the token is in flight (the "nothing in flight" wait);
  8       a payout repeated after doubt is on the duplicate watch: when its first request applies afterwards, the second
          block is found and the token's payouts stop at once (auditStop, reason "two blocks"), before the audit;
  9       past the dedupe window, a doubtful payout of a noRepeat token is not sent again with a new key;
  10      after governance clears the breaker, it is sent again with a new key, paid once and put on the duplicate
          watch.
  python3 test/py/a43_settle.py <run_dir>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from nodedup import world, alt_wasm, memo, calls_with, blocks_with, fault, gate, books_gap, leg_of, swap_held, ModChange
from xc import *

BreakerArg = Rec({'ledger': Prin, 'on': Bool, 'reason': Text, 'pool': Opt(Nat), 'launch': Opt(Nat)})

E = 10 ** 8
SEC = 10 ** 9
LINES = {}
INFO = {}


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    INFO.setdefault(k, []).append(why[:300])
    print(f'  line {k} {"ok" if ok else "RED"}: {why[:300]}', flush=True)


def steps(e, k, dt=6):
    """k wake-ups of the exchange: each step is dt seconds, or the time to the exchange's next try of a pull or payout
    when that is later (a module with per-item next tries waits its back-off; time passes until then)."""
    for _ in range(k):
        e.p.advance_time(max(dt * SEC, e.settle_step(False))); e.run(3)


def to_alt(e, t1, users):
    ap, ah = alt_wasm()
    arg = enc((LedgerInit, {'symbol': e.q(t1, 'icrc1_symbol'), 'decimals': 8, 'fee': 10_000, 'minter': MINTER.to_str(), 'initial': [(u.to_str(), BIG) for u in users]}))
    e.pic.upgrade(t1, ap, arg)
    return arg


def to_listed(e, t1, arg):
    e.pic.upgrade(t1, os.path.join(ROOT, '.build/fault_ledger.wasm'), arg)


def readings(e, t1):
    for x in e.q(e.x, 'getReconciliations'):
        k, v = (x[0], x[1]) if isinstance(x, (list, tuple)) else (x.get('0'), x.get('1'))
        if pstr(k) == t1.to_str(): return v
    return None


def recon_rows(e):
    out = []
    for i in range(e.q(e.x, 'rowCount')):
        v = e.q(e.x, 'getRow', (Nat, i))
        if v and v[0]['result'].startswith(('settled by reconciliation', 'the ledger ')): out.append(v[0]['result'])
    return out


def t1_leg(e, receipt, t1):
    return [g for g in receipt['legs'] if pstr(g['token']) == t1.to_str() and g['amount'] > 10_000][0]


def leg_state(e, lid):
    for g in leg_of_any(e, lid): return g['state']
    return 'missing'


def leg_of_any(e, lid):
    for i in range(e.q(e.x, 'rowCount') - 1, -1, -1):
        v = e.q(e.x, 'getRow', (Nat, i))
        if v:
            for g in v[0]['legs']:
                if g['id'] == lid: return [g]
    return []


def blocks_off(e, t1, on):
    """every icrc3_get_blocks refused while on: the ledger's random faults at 1,000 permille on that method alone (a
    scripted list of 5,000 modes is over the ledger's Candid decoding limit)"""
    e.call(GOV, t1, 'setRandomFaults', (Nat, 1), (Nat, 1000 if on else 0), (Vec(Mode), [{'rejectBefore': None}] if on else []),
           (Vec(Text), ['icrc3_get_blocks'] if on else []))


def exit_leg(e, u, pos, t1, mode):
    """a partial removal of u's position, its t1 payout's first transfer given `mode`"""
    fault(e, t1, 'icrc1_transfer', [mode])
    liq = e.position(pos)['liquidity']
    r = e.call(u, e.x, 'removeLiquidity', (Nat, pos), (Opt(Nat), [liq // 10]), (Opt(Account), []))
    assert 'ok' in r, r
    return t1_leg(e, r['ok'], t1)


def settled_rows(e):
    return [x for x in recon_rows(e) if x.startswith('settled by reconciliation')]


def stopped(e):
    out = {}
    for x in e.q(e.x, 'ledgerAudits')['payoutsStopped']:
        k, v = (x[0], x[1]) if isinstance(x, (list, tuple)) else (x['0'], x['1'])
        out[pstr(k)] = v
    return out


def modules(e, extra):
    """governance sets ledgerModules to the current list plus `extra` (hex hashes), effective after the delay"""
    cur = [{'hash': bytes(x['hash']), 'name': x['name']} for x in e.q(e.x, 'getLedgerModules')['current']]
    keep = [x for x in cur if x['name'] != 'test ledger, other build']
    lst = keep + [{'hash': bytes.fromhex(h), 'name': 'test ledger, other build'} for h in extra]
    e.call(GOV, e.x, 'dao_fee_settings', (ModChange, {'ledgerModules': [lst]}))
    e.p.advance_time((e.q(e.x, 'getSettings')['settingsDelaySec'] + 10) * SEC); e.run(4)
    e.call(GOV, e.x, 'activateSettings')


def world1():
    """lines 1, 2, 4, 3, 6"""
    e, lp, tr, pid, t0, t1 = world(400)
    pos = pos_id(e.add(lp, pid, -887220, 887220, 200 * E, 200 * E)['ok'])
    arg = to_alt(e, t1, [lp, tr])
    # (i): a swap's payout held at the ledger past the call's timeout, not applied; the blocks show it absent and the
    # module is off the list, so t1 enters noRepeat and the reading finds d = 0
    gate(e, t1, 'h', False); fault(e, t1, 'icrc1_transfer', [{'hold': 'h'}])
    r = swap_held(e, tr, t0, t1, pid)
    lidX = leg_of(e, r['ok']['row'])[0]['id']; mX = memo(0x4C, lidX)
    steps(e, 40)
    stX = leg_state(e, lidX); rd = readings(e, t1)
    line(1, not stX.startswith('paid') and calls_with(e, t1, mX) == 1 and not blocks_with(e, t1, mX) and rd and rd['d'] == 0
         and rd['doubtful'] == [lidX] and 'governance' in rd['verdict'] and not settled_rows(e) and e.books_ok(),
         f'd = 0: leg {stX}; calls {calls_with(e, t1, mX)}; reading {rd}; settled rows {settled_rows(e)}; books {books_gap(e)}')
    gate(e, t1, 'h', True); e.run(10); steps(e, 30)        # the first request applies late: its block pays X, once
    bl = blocks_with(e, t1, mX); stX = leg_state(e, lidX)
    line(1, len(bl) == 1 and stX == f'paid {bl[0]["i"]}' and calls_with(e, t1, mX) == 1 and e.books_ok(),
         f'late apply: leg {stX}; blocks {[b["i"] for b in bl]}; calls {calls_with(e, t1, mX)}; books {books_gap(e)}')
    # (ii): one doubtful payout that applied, the blocks unreadable: d = its amount
    blocks_off(e, t1, True)
    gC = exit_leg(e, lp, pos, t1, {'applyThenReject': None}); mC = memo(0x4C, gC['id'])
    steps(e, 40)
    stC = leg_state(e, gC['id']); rd = readings(e, t1); rows = settled_rows(e)
    row_n = stC.rsplit('row ', 1)[-1].rstrip(')') if 'settled by reconciliation, row ' in stC else None
    row_ok = row_n is not None and e.q(e.x, 'getRow', (Nat, int(row_n)))[0]['result'].startswith('settled by reconciliation')
    line(2, stC.startswith('paid (settled by reconciliation, row ') and row_ok and calls_with(e, t1, mC) == 1 and rd and rd['d'] == gC['amount']
         and len(rows) == 1 and e.books_ok(),
         f'applied alone: leg {stC}; row {row_n} {rows}; calls {calls_with(e, t1, mC)}; reading {rd}; books {books_gap(e)}')
    # (iv): two doubtful payouts, A not applied, B applied
    gA = exit_leg(e, lp, pos, t1, {'rejectBefore': None}); mA = memo(0x4C, gA['id'])
    gB = exit_leg(e, lp, pos, t1, {'applyThenReject': None}); mB = memo(0x4C, gB['id'])
    steps(e, 40)
    rd = readings(e, t1)
    line(4, calls_with(e, t1, mA) == 1 and calls_with(e, t1, mB) == 1 and rd and set(rd['doubtful']) == {gA['id'], gB['id']}
         and rd['d'] == gB['amount'] and 'governance' in rd['verdict'] and len(settled_rows(e)) == 1
         and not leg_state(e, gA['id']).startswith('paid') and not leg_state(e, gB['id']).startswith('paid'),
         f'calls A {calls_with(e, t1, mA)} B {calls_with(e, t1, mB)}; reading {rd}')
    # (iii) applied + gift: d = B - 1 matches nothing
    e.call(GOV, t1, 'mint', (Account, acct(e.x)), (Nat, 1))
    steps(e, 30)
    rd = readings(e, t1)
    line(3, calls_with(e, t1, mA) == 1 and calls_with(e, t1, mB) == 1 and rd['d'] == gB['amount'] - 1 and len(settled_rows(e)) == 1
         and not leg_state(e, gB['id']).startswith('paid'),
         f'gift with B applied: calls A {calls_with(e, t1, mA)} B {calls_with(e, t1, mB)}; reading {rd}')
    # (iii) not applied + gift: the blocks settle B; A alone, d = -1
    blocks_off(e, t1, False); steps(e, 40)
    rd = readings(e, t1); gap = books_gap(e).get(t1.to_str())
    line(3, leg_state(e, gB['id']).startswith('paid ') and calls_with(e, t1, mA) == 1 and rd['d'] == -1 and rd['doubtful'] == [gA['id']]
         and len(settled_rows(e)) == 1,
         f'gift with A not applied: B {leg_state(e, gB["id"])}; calls A {calls_with(e, t1, mA)}; reading {rd}; ledger - books {gap}')
    # (vi): the module back on the list
    to_listed(e, t1, arg)
    steps(e, 40)
    stA = leg_state(e, gA['id']); blA = blocks_with(e, t1, mA); gap = books_gap(e).get(t1.to_str())
    line(6, stA.startswith('paid') and len(blA) == 1 and any(x.startswith('the ledger ') for x in recon_rows(e)) and gap == 1,
         f'A {stA}; blocks {len(blA)}; rows {recon_rows(e)[-2:]}; ledger - books {gap}')
    line(3, gap == 1, f'ledger - books at the end {gap} (the gift)')


def world2():
    """lines 7, 1, 6, 8"""
    e, lp, tr, pid, t0, t1 = world(420)
    pos = pos_id(e.add(lp, pid, -887220, 887220, 200 * E, 200 * E)['ok'])
    e.set_settings(settingsDelaySec=3600)            # module list changes inside a payout's dedupe window
    to_alt(e, t1, [lp, tr]); _, ah = alt_wasm()
    gate(e, t1, 'h', False)
    fault(e, t1, 'icrc1_transfer', [{'hold': 'h'}, {'rejectBefore': None}])
    mY = e.submit(tr, e.x, 'swap', (SwapArgs, e.swap_args(tr, t0, 2 * E, [pid], t1)))
    e.run(6)
    rL = e.swap(tr, t0, 2 * E, [pid], t1)
    lidL = leg_of(e, rL['ok']['row'])[0]['id']; mL = memo(0x4C, lidL)
    # Y is in flight (held at the ledger) for callTimeoutSec: no reading in that time
    seen = []
    for _ in range(15):
        steps(e, 1)
        seen.append(readings(e, t1))
    line(7, all(x is None for x in seen), f'readings while a payout was in flight: {[x for x in seen if x][:2]}')
    for _ in range(100):
        if e.status(mY) is not None: break
        steps(e, 1)
    rY = e.status(mY)
    lidY = leg_of(e, rY['ok']['row'])[0]['id']; mYm = memo(0x4C, lidY)
    steps(e, 40)
    rd = readings(e, t1)
    line(1, not leg_state(e, lidY).startswith('paid') and not leg_state(e, lidL).startswith('paid') and calls_with(e, t1, mYm) == 1
         and calls_with(e, t1, mL) == 1 and rd and rd['d'] == 0 and 'governance' in rd['verdict'] and not settled_rows(e),
         f'd = 0, two payouts: Y {leg_state(e, lidY)}, L {leg_state(e, lidL)}; calls Y {calls_with(e, t1, mYm)} L {calls_with(e, t1, mL)}; reading {rd}')
    # the module path: governance puts t1's module on the list; repeats resume (Y's first request still held)
    modules(e, [ah]); steps(e, 40)
    line(6, leg_state(e, lidY).startswith('paid ') and leg_state(e, lidL).startswith('paid ') and len(blocks_with(e, t1, mYm)) == 1
         and len(blocks_with(e, t1, mL)) == 1 and any(x.startswith('the ledger ') for x in recon_rows(e)),
         f'module back: Y {leg_state(e, lidY)}, L {leg_state(e, lidL)}; rows {recon_rows(e)[-1:]}')
    # (8): the module stays listed. M (larger than Y) is sent and held at the ledger, so it is in flight for the audit
    # (which subtracts it from its bound): only the duplicate watch can stop the token. The ledger stops deduplicating
    # and Y's first request, held since line 1, applies late: a second block for a payout repeated after doubt.
    gate(e, t1, 'm', False)
    fault(e, t1, 'icrc1_transfer', [{'hold': 'm'}])
    n0 = e.q(e.x, 'rowCount')
    mR = e.submit(lp, e.x, 'removeLiquidity', (Nat, pos), (Opt(Nat), [e.position(pos)['liquidity'] // 10]), (Opt(Account), []))
    e.run(6)   # M's payout reaches the ledger and is held there; removeLiquidity replies once that call returns
    gM = next(g for i in range(n0, e.q(e.x, 'rowCount')) for v in [e.q(e.x, 'getRow', (Nat, i))] if v
              for g in v[0]['legs'] if pstr(g['token']) == t1.to_str() and g['amount'] > 10_000)
    mM = memo(0x4C, gM['id'])
    e.call(GOV, t1, 'setDedup', (Bool, False))
    gate(e, t1, 'h', True); e.run(10)
    first = None
    for i in range(80):
        steps(e, 1)
        st = stopped(e); dup = e.q(e.x, 'duplicates')
        if t1.to_str() in st or dup['found']:
            first = (i, st.get(t1.to_str()), bool(dup['found'])); break
    dup = e.q(e.x, 'duplicates')
    aY = leg_of(e, rY['ok']['row'])[0]['amount']
    line(8, gM['amount'] > aY, f'M {gM["amount"]} larger than Y {aY} (the audit alone cannot stop the token)')
    line(8, len(blocks_with(e, t1, mYm)) == 2 and dup['found'] and dup['found'][0]['item'] == lidY and first is not None
         and first[2] and (first[1] or '').startswith('two blocks'),
         f'blocks with Y memo {len(blocks_with(e, t1, mYm))}; first seen (step, stop reason, dup found) {first}; duplicates {str(dup)[:200]}')
    gate(e, t1, 'm', True); steps(e, 10)


def loses_funds_wasm():
    """the test ledger built with loseFunds (test/plants/ledger_loses_funds.py, test/build_modules.sh), never listed"""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '.build', 'ledger-loses-funds.wasm')


def world4():
    """line 5"""
    e, lp, tr, pid, t0, t1 = world(460)
    pos = pos_id(e.add(lp, pid, -887220, 887220, 200 * E, 200 * E)['ok'])
    steps(e, 5)
    # t1's controller upgrades its ledger, while nothing is in flight, to a module not on ledgerModules
    e.pic.upgrade(t1, loses_funds_wasm(), enc((LedgerInit, {'symbol': e.q(t1, 'icrc1_symbol'), 'decimals': 8, 'fee': 10_000,
                                                            'minter': MINTER.to_str(), 'initial': []})))
    # M refused before it applies: the re-check reads the unlisted module, t1 in noRepeat, M doubtful and not sent again
    gM = exit_leg(e, lp, pos, t1, {'rejectBefore': None}); mM = memo(0x4C, gM['id'])
    steps(e, 30)
    # the ledger loses funds from the exchange's account: the audit finds the shortfall, t1 in auditStop
    # (more than M, which the audit subtracts from its bound as a payout in doubt)
    e.call(GOV, t1, 'loseFunds', (Account, {'owner': e.x.to_str(), 'subaccount': []}), (Nat, gM['amount'] + E))
    for _ in range(60):
        steps(e, 1)
        if t1.to_str() in stopped(e): break
    st = stopped(e).get(t1.to_str()) or ''
    # (v): t1 is in noRepeat and in auditStop with M doubtful: no reading, no settlement
    before = readings(e, t1); rows0 = settled_rows(e)
    steps(e, 40)
    line(5, st.startswith('audit: the ledger holds less than the books') and readings(e, t1) == before and settled_rows(e) == rows0
         and not leg_state(e, gM['id']).startswith('paid') and calls_with(e, t1, mM) == 1,
         f'stopped: {st[:80]}; M {leg_state(e, gM["id"])}; reading before {before} after {readings(e, t1)}')

def world3():
    """lines 9, 10"""
    e, lp, tr, pid, t0, t1 = world(440)
    to_alt(e, t1, [lp, tr])
    fault(e, t1, 'icrc1_transfer', [{'rejectBefore': None}])
    r = e.swap(tr, t0, 2 * E, [pid], t1)
    lidZ = leg_of(e, r['ok']['row'])[0]['id']; mZ = memo(0x4C, lidZ)
    steps(e, 30)
    rd = readings(e, t1)
    # past the payout's dedupe window (24 h): no new transfer while the token is in noRepeat
    e.p.advance_time(86_400 * SEC + 60 * SEC); e.run(4); steps(e, 30)
    stZ = leg_state(e, lidZ)
    line(9, rd and rd['d'] == 0 and not stZ.startswith('paid') and calls_with(e, t1, mZ) == 1 and e.q(e.x, 'duplicates')['watching'] == 0,
         f'past the window: Z {stZ}; calls {calls_with(e, t1, mZ)}; reading {rd}')
    # governance clears the breaker: a new transfer with a new key, paid once, watched
    e.call(GOV, e.x, 'dao_breaker', (BreakerArg, {'ledger': t1.to_str(), 'on': False, 'reason': '', 'pool': [], 'launch': []}))
    steps(e, 10)
    stZ = leg_state(e, lidZ); bl = blocks_with(e, t1, mZ); w = e.q(e.x, 'duplicates')['watching']
    line(10, len(bl) == 1 and stZ == f'paid {bl[0]["i"]}' and calls_with(e, t1, mZ) == 2 and w == 1 and e.books_ok(),
         f'after the breaker cleared: Z {stZ}; blocks {[b["i"] for b in bl]}; calls {calls_with(e, t1, mZ)}; watching {w}; books {books_gap(e)}')


def main(run_dir):
    for w in (world1, world2, world3, world4):
        try: w()
        except Exception as ex:
            import traceback; traceback.print_exc()
            line(0, False, f'{w.__name__}: exception {type(ex).__name__}: {str(ex)[:300]}')
    res = {'lines': LINES, 'info': INFO, 'pass': all(LINES.values()) and len(LINES) == 10 and 0 not in LINES}
    json.dump(res, open(os.path.join(run_dir, 'a43_settle.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if res["pass"] else "FAIL"}: settling doubt {LINES}')


if __name__ == '__main__':
    d = sys.argv[1]; os.makedirs(d, exist_ok=True)
    main(d)
