"""Entries while the housekeeping passes work a backlog, near the cycles floor (docs/TESTS.md, "Entries while busy").

The IC holds cycles for every call out until its reply (CALL_RESERVE, about 83 B each on a 13-node subnet), and
Cycles.balance() reads the balance net of them. The passes spend what is above SWEEP_HEADROOM on starts; entries are
refused under cyclesReserve. So the floor must sit above the headroom by more than a busy pass holds at a balance the
exchange runs at, or entries close while a backlog drains.

The module is the probe build test/probes/cycles_burn.py (labBurn, governance only). A backlog of n pulls is held by
errBusy on token0; the balance is spent down to the case's figure; the pulls are let through (each ledger call answers
after 2 rounds, so calls stay out across rounds) and every pass a second account sends a swap the other way.

  A  balance 3.29 TC: no swap is refused for low cycles while the backlog drains, and
     every held pull is credited.
  B  balance 0.1 TC under the floor: every swap is refused for low cycles (E_LOW_CYCLES); a withdrawal is paid in its
     own message (removeLiquidity advances its row there, not in a pass); the held pulls wait (a pass reached by the
     wake-up sees the balance less what the timer's own calls hold, so its lanes start from about the floor plus
     0.05 TC) and every one is credited after a top-up to the floor plus 0.5 TC.

Proof 1 is the exchange's own view (openWork, the rows, books equal ledger balances); proof 2 the ledgers' blocks.
  XC_WASM=.build/exchange-burn.wasm XC_LEDGER=<fault ledger> python3 test/py/entries_while_busy.py <run_dir> [A,B]"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import blockcheck as BC
import drain as D

T = 10 ** 12


def run_case(w, case, n=300, limit=200, rounds=8):
    e, LP, U, t0, t1, pid = D.setup(w)
    reserve = e.q(e.x, 'meters')['cycles']['reserve']
    D.faults(e, t0, 1000, [{'errBusy': None}])
    for _ in range(n):
        e.swap(U, t0, 10 ** 6, [pid], t1)
    held = e.q(e.x, 'openWork')
    target = int(3.29 * T) if case == 'A' else reserve - T // 10
    bal = e.p.get_cycles_balance(e.x)
    if bal > target: e.call(GOV, e.x, 'labBurn', (Nat, bal - target))
    quiet = e.p.get_cycles_balance(e.x)
    D.faults(e, t0, 1000, [{'delay': 2}], ('icrc2_transfer_from', 'icrc1_transfer'))
    D.faults(e, t1, 1000, [{'delay': 2}], ('icrc2_transfer_from', 'icrc1_transfer'))
    for l in (t0, t1): e.call(GOV, l, 'resetConcurrency')
    sent, low, low_under, other, seen_min, lanes_max, k = 0, 0, 0, [], quiet, 0, 0
    exit_ok, topped = None, None
    if case == 'B':
        pos = e.q(e.x, 'myPositions', (Prin, LP.to_str()), (Opt(Nat), []), (Nat, 100))[0]
        b0 = e.q(t0, 'icrc1_balance_of', (Account, acct(LP)))
        rr = e.remove(LP, pos['id'], pos['liquidity'] // 1000)
        row = e.q(e.x, 'getRow', (Nat, rr['ok']['row']))[0] if 'ok' in rr else None
        exit_ok = {'reply': str(rr)[:120], 'stage': row and row['stage'], 'paid0': e.q(t0, 'icrc1_balance_of', (Account, acct(LP))) - b0}
    while k < limit:
        if case == 'B' and k == 100 and topped is None:
            e.p.add_cycles(e.x, reserve + T // 2 - e.p.get_cycles_balance(e.x)); topped = k
        m = e.submit(LP, e.x, 'swap', (SwapArgs, e.swap_args(LP, t1, 10 ** 6, [pid], t0)))
        sent += 1
        e.p.advance_time(6 * 10 ** 9)
        for _ in range(rounds):
            e.run(1)
            seen_min = min(seen_min, e.q(e.x, 'meters')['cycles']['balance'])
        lanes_max = max(lanes_max, e.q(e.x, 'sweepMeter')['lastRoom'])
        st = e.status(m)
        txt = str(st)
        if 'E_LOW_CYCLES' in txt:
            low += 1
            if topped is None: low_under += 1
        elif st is not None and 'err' in txt and len(other) < 5: other.append(txt[:160])
        k += 1
        if e.q(e.x, 'openWork')['pulls'] == 0: break
    e.settle()
    ow = e.q(e.x, 'openWork')
    out = {'case': case, 'reserve': reserve, 'exit_under_floor': exit_ok, 'topped_up_at_pass': topped, 'drained_before_top_up': None, 'held': held, 'balance_quiet': quiet, 'balance_seen_min': seen_min,
           'held_back_max_B': (quiet - seen_min) // 10 ** 9, 'lanes_max': lanes_max, 'passes': k, 'swaps_sent': sent,
           'refused_low_cycles': low, 'refused_other': other, 'end': ow}
    out['drained_before_top_up'] = case == 'B' and topped is None
    p1, p2 = [], []
    if held['pulls'] < n: p1.append(f'{held["pulls"]} pulls held, not {n}')
    if ow['pulls'] != 0: p1.append(f'the backlog did not drain within {limit} passes: {ow}')
    if case == 'A' and low: p1.append(f'{low} of {sent} swaps refused for low cycles at a balance of {quiet / T:.2f} TC (floor {reserve / T:.2f} TC; the balance read as low as {seen_min / T:.2f} TC)')
    if case == 'B' and not (exit_ok and exit_ok['stage'] == 'done' and exit_ok['paid0'] > 0): p1.append(f'a withdrawal under the floor was not paid in its own message: {exit_ok}')
    if case == 'B':
        under = topped if topped is not None else sent
        if low_under != under: p1.append(f'{under - low_under} of {under} swaps under the floor not refused for low cycles ({quiet / T:.2f} TC, floor {reserve / T:.2f} TC)')
    if not e.books_ok(): p1.append(f'books differ {e.books_check()}')
    found, _ = BC.reconcile(e); p2 += found
    return out, p1, p2


if __name__ == '__main__':
    run_dir = sys.argv[1]; cases = sys.argv[2].split(',') if len(sys.argv) > 2 else ['A', 'B']
    os.makedirs(run_dir, exist_ok=True)
    w = os.environ['XC_WASM']
    t = time.time(); rec, bad = [], 0
    for c in cases:
        try: out, p1, p2 = run_case(w, c, limit=200 if c == 'A' else 600)
        except Exception as ex:
            import traceback; traceback.print_exc(); out, p1, p2 = {'case': c}, [f'exception {type(ex).__name__}: {str(ex)[:300]}'], []
        out['proof1'], out['proof2'] = p1, p2; rec.append(out)
        ok = not p1 and not p2; bad += not ok
        print(('PASS ' if ok else 'FAIL ') + json.dumps(out, default=str)[:900], flush=True)
    json.dump(rec, open(os.path.join(run_dir, 'entries_while_busy.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if not bad else "FAIL"}: entries while busy, {len(cases)} cases; failing {bad}  ({time.time() - t:.0f}s)')
