"""Settling doubt without a vote, case 1: a token whose ledger module left ledgerModules (noRepeat).
Each world upgrades the test ledger t1 to a module not on the list (nodedup.py's alt_wasm), so a payout found absent
after doubt gets no repeat and the token enters noRepeat.

Lines (docs/TESTS.md, settling doubt):
  1 (i)   not applied: the reading gives d = 0, the payout is sent again with a new key and paid once; a journal row
          "settled by reconciliation" with balance, books and d; books equal the ledger;
  2 (ii)  applied, alone: marked paid, no second transfer;
  3 (iii) a 1-unit gift before the reading, with the doubtful payout applied and with it not applied: no transfer
          is sent again, and ledger - books equals the gift;
  4 (iv)  two doubtful payouts, one applied: both left for governance, no new transfer;
  5 (v)   a token in auditStop is never settled this way;
  6 (vi)  the module back on ledgerModules: repeats resume without a vote, the payout is paid once;
  7       no reading is taken while a payout in the token is in flight (the "nothing in flight" wait);
  8       a re-sent payout whose first request applies later is caught: second block found, breaker on, the audit
          stops the token's payouts.
  python3 test/py/a43_settle.py <run_dir>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from nodedup import world, alt_wasm, memo, calls_with, blocks_with, fault, gate, books_gap, leg_of
from xc import *

E = 10 ** 8
SEC = 10 ** 9
LINES = {}
INFO = {}


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    INFO.setdefault(k, []).append(why[:300])
    print(f'  line {k} {"ok" if ok else "RED"}: {why[:300]}', flush=True)


def steps(e, k, dt=6):
    for _ in range(k):
        e.p.advance_time(dt * SEC); e.run(3)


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
    e.call(GOV, t1, 'setFaults', (Text, 'icrc3_get_blocks'), (Vec(Mode), [{'rejectBefore': None}] * 5000 if on else []))


def exit_leg(e, u, pos, t1, mode):
    """a partial removal of u's position, its t1 payout's first transfer given `mode`"""
    fault(e, t1, 'icrc1_transfer', [mode])
    liq = e.position(pos)['liquidity']
    r = e.call(u, e.x, 'removeLiquidity', (Nat, pos), (Opt(Nat), [liq // 10]), (Opt(Account), []))
    assert 'ok' in r, r
    return t1_leg(e, r['ok'], t1)


def world1():
    """lines 1, 2, 3, 4, 6"""
    e, lp, tr, pid, t0, t1 = world(400)
    pos = pos_id(e.add(lp, pid, -887220, 887220, 200 * E, 200 * E)['ok'])
    arg = to_alt(e, t1, [lp, tr])
    # (i): a swap's payout refused before it applies; the blocks show it absent; no repeat (module off the list)
    fault(e, t1, 'icrc1_transfer', [{'rejectBefore': None}])
    r = e.swap(tr, t0, 2 * E, [pid], t1)
    lid0 = leg_of(e, r['ok']['row'])[0]['id']; m0 = memo(0x4C, lid0)
    steps(e, 40)
    st = leg_state(e, lid0); bl = blocks_with(e, t1, m0); rd = readings(e, t1)
    line(1, st.startswith('paid') and len(bl) == 1 and calls_with(e, t1, m0) == 2 and rd and rd['d'] == 0
         and any(x.startswith('settled by reconciliation') for x in recon_rows(e)) and e.books_ok(),
         f'leg {st}; blocks {len(bl)}; calls {calls_with(e, t1, m0)}; reading {rd}; books {books_gap(e)}')
    # (ii): one doubtful payout that applied, the blocks unreadable
    blocks_off(e, t1, True)
    gC = exit_leg(e, lp, pos, t1, {'applyThenReject': None}); mC = memo(0x4C, gC['id'])
    steps(e, 40)
    stC = leg_state(e, gC['id']); rd = readings(e, t1)
    line(2, stC.startswith('paid') and calls_with(e, t1, mC) == 1, f'applied alone: leg {stC}; calls {calls_with(e, t1, mC)}; reading {rd}')
    blocks_off(e, t1, False); steps(e, 30)        # the blocks settle it (found), whatever line 2 gave
    # (iv): two doubtful payouts, A not applied, B applied
    blocks_off(e, t1, True)
    gA = exit_leg(e, lp, pos, t1, {'rejectBefore': None}); mA = memo(0x4C, gA['id'])
    gB = exit_leg(e, lp, pos, t1, {'applyThenReject': None}); mB = memo(0x4C, gB['id'])
    steps(e, 40)
    rd = readings(e, t1)
    line(4, calls_with(e, t1, mA) == 1 and calls_with(e, t1, mB) == 1 and rd and set(rd['doubtful']) == {gA['id'], gB['id']}
         and rd['d'] == gB['amount'] and 'governance' in rd['verdict'],
         f'calls A {calls_with(e, t1, mA)} B {calls_with(e, t1, mB)}; reading {rd}')
    # (iii) applied + gift: d = B - 1 matches nothing
    e.call(GOV, t1, 'mint', (Account, acct(e.x)), (Nat, 1))
    steps(e, 30)
    rd = readings(e, t1)
    line(3, calls_with(e, t1, mA) == 1 and calls_with(e, t1, mB) == 1 and rd['d'] == gB['amount'] - 1,
         f'gift with B applied: calls A {calls_with(e, t1, mA)} B {calls_with(e, t1, mB)}; reading {rd}')
    # (iii) not applied + gift: the blocks settle B; A alone, d = -1
    blocks_off(e, t1, False); steps(e, 40)
    rd = readings(e, t1); gap = books_gap(e).get(t1.to_str())
    line(3, leg_state(e, gB['id']).startswith('paid') and calls_with(e, t1, mA) == 1 and rd['d'] == -1 and rd['doubtful'] == [gA['id']],
         f'gift with A not applied: B {leg_state(e, gB["id"])}; calls A {calls_with(e, t1, mA)}; reading {rd}; ledger - books {gap}')
    # (vi): the module back on the list
    to_listed(e, t1, arg)
    steps(e, 40)
    stA = leg_state(e, gA['id']); blA = blocks_with(e, t1, mA); gap = books_gap(e).get(t1.to_str())
    line(6, stA.startswith('paid') and len(blA) == 1 and any(x.startswith('the ledger ') for x in recon_rows(e)) and gap == 1,
         f'A {stA}; blocks {len(blA)}; rows {recon_rows(e)[-2:]}; ledger - books {gap}')
    line(3, gap == 1, f'ledger - books at the end {gap} (the gift)')


def world2():
    """lines 7, 8, 5"""
    e, lp, tr, pid, t0, t1 = world(420)
    pos = pos_id(e.add(lp, pid, -887220, 887220, 200 * E, 200 * E)['ok'])
    to_alt(e, t1, [lp, tr])
    gate(e, t1, 'h', False)
    fault(e, t1, 'icrc1_transfer', [{'hold': 'h'}, {'rejectBefore': None}])
    mY = e.submit(tr, e.x, 'swap', (SwapArgs, e.swap_args(tr, t0, 2 * E, [pid], t1)))
    e.run(6)
    rL = e.swap(tr, t0, 2 * E, [pid], t1)
    lidL = leg_of(e, rL['ok']['row'])[0]['id']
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
    resent = leg_state(e, lidY).startswith('paid') and leg_state(e, lidL).startswith('paid') and rd and rd['d'] == 0
    line(1, resent, f'Y {leg_state(e, lidY)}, L {leg_state(e, lidL)}; reading {rd}')
    # Y's first request applies late: the watch finds the second block, the audit stops the token
    gate(e, t1, 'h', True); e.run(10); steps(e, 60)
    dup = e.q(e.x, 'duplicates'); audits = e.q(e.x, 'ledgerAudits')
    stopped = [pstr(k) for k, _ in [(x[0], x[1]) if isinstance(x, (list, tuple)) else (x['0'], x['1']) for x in audits['payoutsStopped']]]
    line(8, len(blocks_with(e, t1, mYm)) == 2 and dup['found'] and t1.to_str() in stopped,
         f'blocks with Y memo {len(blocks_with(e, t1, mYm))}; duplicates {str(dup)[:200]}; stopped {stopped}')
    # (v): a new doubtful payout in the stopped token: no reading, no settlement
    before = readings(e, t1)
    gM = exit_leg(e, lp, pos, t1, {'rejectBefore': None})
    steps(e, 40)
    line(5, readings(e, t1) == before and not leg_state(e, gM['id']).startswith('paid') and calls_with(e, t1, memo(0x4C, gM['id'])) == 1,
         f'M {leg_state(e, gM["id"])}; reading before {before} after {readings(e, t1)}')


def main(run_dir):
    for w in (world1, world2):
        try: w()
        except Exception as ex:
            import traceback; traceback.print_exc()
            line(0, False, f'{w.__name__}: exception {type(ex).__name__}: {str(ex)[:300]}')
    res = {'lines': LINES, 'info': INFO, 'pass': all(LINES.values()) and len(LINES) == 8}
    json.dump(res, open(os.path.join(run_dir, 'a43_settle.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if res["pass"] else "FAIL"}: settling doubt {LINES}')


if __name__ == '__main__':
    d = sys.argv[1]; os.makedirs(d, exist_ok=True)
    main(d)
