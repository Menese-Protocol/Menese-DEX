"""B2, governance only through the dao_* doors (docs/TESTS.md, B2-1 and B2-2).

  python3 test/py/gov_doors.py <run_dir>          the exchange wasm is XC_WASM, as for every harness
B2-1 (proof 1): the module's own candid:service section names none of the removed methods. Its method set is exactly
test/expected_methods.txt, so a method put back (or any new one) is a difference.
B2-2 (proof 2): each dao_* door, called by governance, does what it says (read back from the exchange or a ledger).
Called by anyone else it traps, and nothing changes (state hash before and after)."""
import json, os, re, sys, time
from launchx import *
import launchwasm as LW
import candid_names as EM

# direct governance methods that the dao_* doors replace; the exact method set (test/expected_methods.txt) covers
# every other name, including the direct settings method
REMOVED = ['listToken', 'delistToken', 'setBreaker', 'setPaused', 'validateSettings', 'setLaunchWasm', 'payDao']
EXPECTED = os.path.join(ROOT, 'test', 'expected_methods.txt')
C, X, P = who(1301), who(1302), who(1303)
BreakerArg = Rec({'ledger': Prin, 'on': Bool, 'reason': Text, 'pool': Opt(Nat), 'launch': Opt(Nat)})   # pool and launch: the stopped pool or opening (A1)
PayArg = Rec({'token': Prin, 'amount': Nat, 'to': Account})



def top_names(body):
    """the method names of a candid service body: names at depth 0, not the fields of records and variants nested in
    a method's type"""
    out, depth, i, n = set(), 0, 0, len(body)
    start = True
    while i < n:
        c = body[i]
        if c in '({': depth += 1
        elif c in ')}': depth -= 1
        elif c == ';' and depth == 0: start = True
        elif depth == 0 and start and not c.isspace():
            m = re.match(r'"?([A-Za-z_][A-Za-z0-9_]*)"?\s*:', body[i:])
            if m: out.add(m.group(1)); i += m.end(); start = False; continue
            start = False
        i += 1
    return out

def methods(path):
    return sorted(EM.top_names(EM.service_body(LW.module_candid(path))))


def refused(e, sender, m, *tv):
    """True when the call traps or is rejected, and the state hash is unchanged"""
    h0 = e.state_hash()
    try:
        e.call(sender, e.x, m, *tv); trapped = False
    except Exception:
        trapped = True
    return trapped and e.state_hash() == h0


def main():
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    w = os.environ.get('XC_WASM') or os.path.join(ROOT, '.build/exchange.wasm')
    p1, p2 = [], []
    import inspect_lint as IL
    p3 = IL.lint(w)['findings']   # proof 3: every update method has its own inspect arm
    got = methods(w)
    want = [x.split('#')[0].strip() for x in open(EXPECTED) if x.split('#')[0].strip()]
    back = [m for m in REMOVED if m in got]
    if back: p1.append(f'removed methods in the candid: {back}')
    extra, missing = sorted(set(got) - set(want)), sorted(set(want) - set(got))
    if extra or missing: p1.append(f'candid methods differ from test/expected_methods.txt: added {extra}, missing {missing}')
    if 'activateSettings' not in got: p1.append('activateSettings is gone')

    e = LEnv([C, X, P])
    q, quote = e.quote, e.quote.to_str()
    doors = {}
    # dao_settings and dao_fee_settings: each schedules its own kind of change
    for door, ch, key, val in (('dao_settings', {'roundSec': 30}, 'roundSec', 30), ('dao_fee_settings', {'daoFeeDen': 8}, 'daoFeeDen', 8)):
        if not refused(e, X, door, change_arg(ch)): p2.append(f'{door} by another caller did not trap, or changed the state')
        e.call(GOV, e.x, door, change_arg(ch))
        pend = e.q(e.x, 'getPendingSettings')
        doors[door] = bool(pend) and pend[0]['settings'][key] == val
    # dao_list_token: delist, then list again
    if not refused(e, X, 'dao_list_token', (ListArg, {'ledger': quote, 'minPosition': 0, 'delist': True})): p2.append('dao_list_token by another caller')
    led = e.ledgers[0].to_str()
    try:
        e.call(GOV, e.x, 'dao_list_token', (ListArg, {'ledger': led, 'minPosition': 5_000, 'delist': False}))
        tv = [x for x in e.q(e.x, 'listTokens') if x['ledger'].to_str() == led][0]
        doors['dao_list_token'] = tv['minPosition'] == 5_000 and not tv['delisted']
    except Exception as ex: doors['dao_list_token'] = f'trapped: {str(ex)[:100]}'
    # dao_pause on, then off
    if not refused(e, X, 'dao_pause', (Bool, True)): p2.append('dao_pause by another caller')
    e.call(GOV, e.x, 'dao_pause', (Bool, True)); on = e.q(e.x, 'isPaused')
    e.call(GOV, e.x, 'dao_pause', (Bool, False)); off = e.q(e.x, 'isPaused')
    doors['dao_pause'] = on is True and off is False
    # dao_breaker on, then off
    arg = lambda on_: (BreakerArg, {'ledger': quote, 'on': on_, 'reason': 'door test', 'pool': [], 'launch': []})
    if not refused(e, X, 'dao_breaker', arg(True)): p2.append('dao_breaker by another caller')
    e.call(GOV, e.x, 'dao_breaker', arg(True)); b_on = e.q(e.x, 'tokenState', (Prin, quote))[0]['breaker']
    e.call(GOV, e.x, 'dao_breaker', arg(False)); b_off = e.q(e.x, 'tokenState', (Prin, quote))[0]['breaker']
    doors['dao_breaker'] = b_on is True and b_off is False
    # dao_launch_wasm: LEnv put the module in use through it; another caller's approval traps
    me = open(ME_WASM, 'rb').read()
    if not refused(e, X, 'dao_launch_wasm', LW.arg_of(e, me[:2000] + b'\x00' * 10)): p2.append('dao_launch_wasm by another caller')
    h = e.q(e.x, 'getLaunchWasmHash')
    doors['dao_launch_wasm'] = bool(h) and bytes(h[0]) == e.me_sha
    # dao_pay: a launch's fee goes to the DAO book; governance pays part of it out
    lr = e.launch(C, 'Door pay', 'DP', 10_000)
    for _ in range(60):
        if e.view(lr['ok']['id'])['stage'] not in ('paying', 'creating', 'installing', 'verifying', 'handing over'): break  # the sweep builds it (N-2)
        e.p.advance_time(2 * 10 ** 9); e.run(3)
    book = dict((pstr(x), v) for x, v in e.q(e.x, 'daoBookView')).get(quote, 0)
    amt = book // 2
    pay = (PayArg, {'token': quote, 'amount': amt, 'to': acct(P)})
    if not refused(e, X, 'dao_pay', pay): p2.append('dao_pay by another caller')
    b0, qfee = e.bal(q, P), e.q(e.x, 'tokenState', (Prin, quote))[0]['fee']
    try:
        e.call(GOV, e.x, 'dao_pay', pay); e.settle()
        doors['dao_pay'] = amt > qfee and e.bal(q, P) - b0 == amt - qfee
    except Exception as ex: doors['dao_pay'] = f'trapped: {str(ex)[:100]}'
    for d, ok in doors.items():
        if ok is not True: p2.append(f'{d} by governance did not do what it says: {ok}')
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    out = {'methods': len(got), 'removed_present': back, 'added': extra, 'missing': missing, 'doors': doors, 'proof1': p1, 'proof2': p2, 'proof3': p3}
    json.dump(out, open(os.path.join(run_dir, 'gov_doors.json'), 'w'), indent=1, default=str)
    for x in p1: print('FAIL proof 1:', x)
    for x in p2: print('FAIL proof 2:', x)
    for x in p3: print('FAIL proof 3 (inspect lint):', x)
    print(f'RESULT {"PASS" if not p1 and not p2 and not p3 else "FAIL"}: governance doors, {len(got)} methods, {len(doors)} doors; '
          f'proof 1 {len(p1)} findings, proof 2 {len(p2)}  ({time.time() - t:.0f}s)')


if __name__ == '__main__':
    main()
