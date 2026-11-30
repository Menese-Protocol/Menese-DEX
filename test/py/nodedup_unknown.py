"""Finding F-2 (docs/TESTS.md): no repeat of an outcome not proven without the block
search, on a ledger that does not refuse a repeated transfer.

  python3 test/py/nodedup_unknown.py <run_dir> [case ...]      the exchange wasm is XC_WASM
  F2_EXPECT_OLD=1: the verdict for a build before the fix (the six applied cases must show a second transfer)

Each case: its own PocketIC world (nodedup.world), deduplication off on the ledger of the faulted item, a swap whose
pull (icrc2_transfer_from on token 0) or payout (icrc1_transfer on token 1) gets one scripted fault, ten sweeps,
then settle. The reply of each fault leaves the item #unknown without doubt (a reply was seen):
  F2-1/F2-2  payout/pull applied, then answered TemporarilyUnavailable (applyThenErr)
  F2-3/F2-4  payout/pull applied, then answered InsufficientFunds (applyThenFalseErr)
  F2-5/F2-6  payout/pull applied and answered Ok, with every block hidden from reads (setHideBelow) during the ten
             sweeps: verifyBlock and the search cannot see it; then shown again
  F2-7/F2-8  payout/pull answered Ok without applying (okWithoutApply): the search proves it absent, one repeat
Pass: one block with the memo, the item paid/credited at it, calls with the memo 1 (F2-7/8: 2; F2-5/6:
also 1 at the end of the hidden sweeps), books equal the ledgers, reconcile clean, no duplicates, breaker off.
F2_EXPECT_OLD=1: F2-1..F2-6 each must show two or more transfers with the memo; F2-7/8 pass as above."""
import os, sys, json
sys.path.insert(0, os.path.dirname(__file__))
from nodedup import *

OLD = os.environ.get('F2_EXPECT_OLD') == '1'
facts = {}


def run_case(name, n, kind, mode, hide=False, want_calls=1):
    e, lp, tr, pid, t0, t1 = world(n)
    led, method = (t1, 'icrc1_transfer') if kind == 'payout' else (t0, 'icrc2_transfer_from')
    e.call(GOV, led, 'setDedup', (Bool, False))
    if hide: e.call(GOV, led, 'setHideBelow', (Nat, 10 ** 12))
    fault(e, led, method, [mode])
    rid = e.q(e.x, 'rowCount')
    msg = e.submit(tr, e.x, 'swap', (SwapArgs, e.swap_args(tr, t0, 2 * E, [pid], t1)))
    e.run(6)
    for _ in range(10): e.p.advance_time(6 * SEC); e.run(4)
    row = e.q(e.x, 'getRow', (Nat, rid))
    if not row: return check(name, False, f'no row {rid}; reply {str(e.status(msg))[:200]}')

    def item():
        if kind == 'payout':
            g = leg_of(e, rid)
            return (g[0]['id'], g[0]['state'], memo(0x4C, g[0]['id'])) if g else (None, 'no payout leg', None)
        p = e.q(e.x, 'getPulls', (Nat, rid))
        return (p[0]['id'], p[0]['state'], memo(0x50, p[0]['id'])) if p else (None, 'no pull', None)

    iid, st_mid, m = item()
    calls_mid = calls_with(e, led, m) if m else None
    if hide: e.call(GOV, led, 'setHideBelow', (Nat, 0))
    e.settle(120, hold=False)
    iid, st, m = item()
    bl = blocks_with(e, led, m) if m else []
    calls = calls_with(e, led, m) if m else None
    found, _ = BC.reconcile(e)
    d = e.q(e.x, 'duplicates'); ts = e.q(e.x, 'tokenState', (Prin, led.to_str()))[0]
    word = 'paid' if kind == 'payout' else 'credited'
    f = {'kind': kind, 'item': iid, 'state_after_sweeps': st_mid, 'calls_after_sweeps': calls_mid, 'state': st,
         'blocks': [b['i'] for b in bl], 'calls': calls, 'reconcile': found[:4], 'books_ok': e.books_ok(),
         'books_gap': books_gap(e), 'duplicates': len(d['found']), 'breaker': ts['breaker'], 'reply': str(e.status(msg))[:160]}
    facts[name] = f
    fixed = (len(bl) == 1 and st == f'{word} {bl[0]["i"]}' and calls == want_calls and not found and f['books_ok']
             and not d['found'] and not ts['breaker'] and (not hide or calls_mid == 1))
    if OLD and want_calls == 1:
        ok = len(bl) >= 2 or (calls or 0) >= 2
    else:
        ok = fixed
    check(name, ok, json.dumps(f, default=str)[:900])


CASES = {
    'F2-1 payout applied then busy': lambda: run_case('F2-1 payout applied then busy', 120, 'payout', {'applyThenErr': None}),
    'F2-2 pull applied then busy': lambda: run_case('F2-2 pull applied then busy', 122, 'pull', {'applyThenErr': None}),
    'F2-3 payout applied then refused': lambda: run_case('F2-3 payout applied then refused', 124, 'payout', {'applyThenFalseErr': None}),
    'F2-4 pull applied then refused': lambda: run_case('F2-4 pull applied then refused', 126, 'pull', {'applyThenFalseErr': None}),
    'F2-5 payout Ok, block hidden': lambda: run_case('F2-5 payout Ok, block hidden', 128, 'payout', {'none': None}, hide=True),
    'F2-6 pull Ok, block hidden': lambda: run_case('F2-6 pull Ok, block hidden', 130, 'pull', {'none': None}, hide=True),
    'F2-7 payout Ok without applying': lambda: run_case('F2-7 payout Ok without applying', 132, 'payout', {'okWithoutApply': None}, want_calls=2),
    'F2-8 pull Ok without applying': lambda: run_case('F2-8 pull Ok without applying', 134, 'pull', {'okWithoutApply': None}, want_calls=2),
}

if __name__ == '__main__':
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    names = sys.argv[2:] or list(CASES)
    for n in names:
        try: CASES[n]()
        except Exception as x:
            import traceback; traceback.print_exc()
            check(n, False, f'harness exception: {str(x)[:300]}')
    json.dump({'expect_old': OLD, 'results': results, 'facts': facts}, open(os.path.join(out, 'nodedup_unknown.json'), 'w'), indent=1, default=str)
    failing = [k for k, v in results.items() if not v['pass']]
    print(f'RESULT {"PASS" if not failing else "FAIL"}: F-2 {"old-path expectation" if OLD else "fixed"}: {len(results) - len(failing)} of {len(results)} cases; failing {failing}', flush=True)
