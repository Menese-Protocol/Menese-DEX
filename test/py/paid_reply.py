"""Finding F-1 (docs/TESTS.md): an entry whose payment is proven absent must reply with the reason.

  python3 test/py/paid_reply.py <run_dir>          the exchange wasm is XC_WASM
For swap, addLiquidity, launchBuy and placeStanding: the input ledger refuses icrc2_transfer_from twice with the same
error (the fault ledger's errGeneric, "injected refusal") and records no block, after the entry's allowance and
balance reads have passed. The exchange repeats a first refusal once with identical arguments; two refusals and no
block with the memo prove the payment absent, and the row that moved nothing is forgotten at commit.
Each case must reply #err("payment did not arrive: ...") naming the ledger's refusal, with no trap, and afterwards:
the row and its pulls are gone (no row or pulls at any id the entry used; openWork as before), the books equal the ledgers, and the input ledger
has no new block. On SH (before the fix) each case traps "pull"; on the plant notpaid_pullof too."""
import json, os, sys, time
from launchx import *
from load11 import open_pair
from standingx import place, kind_limit

LP, U = who(2101), who(2102)
P1 = []


def f1(x): P1.append(x); print('  P1', x[:300], flush=True)


def refuse_twice(e, led): e.call(GOV, led, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'errGeneric': None}] * 2))
def clear(e, led): e.call(GOV, led, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), []))


def entry(e, case, leds, call):
    before = {'rows': e.q(e.x, 'rowCount'), 'open': e.q(e.x, 'openWork'), 'blocks': {l.to_str(): len(e.blocks(l)) for l in leds}}
    for l in leds: refuse_twice(e, l)
    try: r = call(); reply = r
    except Exception as ex: r = None; reply = f'trap or reject: {str(ex)[-200:]}'
    for l in leds: clear(e, l)
    e.settle()
    after = {'rows': e.q(e.x, 'rowCount'), 'open': e.q(e.x, 'openWork'), 'blocks': {l.to_str(): len(e.blocks(l)) for l in leds}}
    out = {'case': case, 'reply': str(reply)[:300], 'before': before, 'after': after, 'books_ok': e.books_ok()}
    if not (isinstance(r, dict) and 'err' in r): f1(f'{case}: the reply is not an error: {str(reply)[:200]}')
    else:
        t = r['err']
        if not t.startswith('payment did not arrive: ') or 'injected refusal' not in t: f1(f'{case}: the error does not name the refusal: {t[:200]}')
    # rowCount is nextId, the id counter rows, pulls and legs share: it only grows. The row and its pulls are gone when
    # no id the entry used holds a row or pulls
    left = [i for i in range(before['rows'], after['rows']) if e.q(e.x, 'getRow', (Nat, i)) or e.q(e.x, 'getPulls', (Nat, i))]
    if left: f1(f'{case}: the entry left a row or pulls at ids {left} (ids {before["rows"]} to {after["rows"] - 1})')
    if after['open'] != before['open']: f1(f'{case}: openWork {before["open"]} -> {after["open"]}')
    if after['blocks'] != before['blocks']: f1(f'{case}: the input ledger has new blocks: {before["blocks"]} -> {after["blocks"]}')
    if not out['books_ok']: f1(f'{case}: books {e.books_check()}')
    print('  ' + json.dumps(out, default=str)[:700], flush=True)
    return out


def main():
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time(); res = []
    try:
        e = Env(2, [LP, U]); t0, t1 = e.ledgers
        r = open_pair(e, LP, t0, t1, 3000, -887220, 887220, 10 ** 12, 10 ** 12); assert 'ok' in r, r
        e.settle(); pid = e.q(e.x, 'listPools')[0]['id']
        res.append(entry(e, 'swap', [t0], lambda: e.swap(U, t0, 10 ** 8, [pid], t1)))
        res.append(entry(e, 'add', [t0, t1], lambda: e.call(U, e.x, 'addLiquidity', (AddArgs, {
            'pool': [pid], 'open': [], 'lower': -600, 'upper': 600, 'amount0': 10 ** 8, 'amount1': 10 ** 8, 'minLiquidity': 0,
            'deadlineSec': [], 'fromSubaccount': []}))))
        price = e.pool(pid)['sqrtPriceX96']
        res.append(entry(e, 'standing', [t0], lambda: place(e, U, pid, t0, 10 ** 8, kind_limit(price * 2), keep=True)))
        le = LEnv([LP, U], graduationTarget=10 ** 10); q = le.quote
        lr = le.launch(LP, 'Paid reply', 'PR', 10_000); assert 'ok' in lr, lr
        lid = lr['ok']['id']
        for _ in range(100):
            le.p.advance_time(2 * 10 ** 9); le.run(3)
            if le.view(lid)['stage'] in ('opening round', 'live'): break
        le.p.advance_time(70 * 10 ** 9); le.run(4); le.settle()
        le.launch_ledgers[le.view(lid)['ledger'][0]] = 10_000
        res.append(entry(le, 'launchBuy', [q], lambda: le.call(U, le.x, 'launchBuy', (BuyArgs, {
            'launch': lid, 'amountIn': 10 ** 8, 'minOut': 0, 'deadlineSec': [], 'to': [], 'fromSubaccount': []}))))
    except Exception as ex:
        import traceback; traceback.print_exc(); f1(f'exception {type(ex).__name__}: {str(ex)[:300]}')
    json.dump({'cases': res, 'proof1': P1}, open(os.path.join(run_dir, 'paid_reply.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if not P1 and len(res) == 4 else "FAIL"}: {len(res)} of 4 entry cases run; findings {len(P1)}  ({time.time() - t:.0f}s)')


if __name__ == '__main__':
    main()
