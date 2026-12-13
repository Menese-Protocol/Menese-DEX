"""The timers line (docs/TESTS.md, "Timers"). The exchange's two recurring timers must come back
by themselves after a top-up, however close to its freezing reserve the canister ran, with rounds and pulls open.

  XC_WASM=<exchange wasm> XC_LEDGER=<fault ledger with callsByMemo> python3 test/py/timers.py <run_dir>

The walk lowers the balance's distance to the freezing reserve by raising the freezing threshold (the IC treats that
as spending): 3,000 B above it in 50 B steps, then 148 B to 0 B in 2 B steps. The sweeper's tick is read at the
ledger: a pull held by errBusy on token0 is retried at every sweep, and the fault ledger counts the calls per memo.
Where the count stops for 9 s, the token0 fault is switched off at the ledger, the threshold is restored (the top-up),
and with no call to the exchange: the held pull must be credited within 90 s, and the round open at the stop must
settle within 90 s after its due time.
GREEN needs every stop back, a stop at 1,600 B or below, and the timers still working after the walk."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import blockcheck as BC

E = 10 ** 8
TOP_UP_THRESHOLD = 2_592_000
RECOVERY_S = 90
from drain import faults, memo_calls   # the fault-ledger helpers of the drain test

# the management canister's reply fields read below; the exchange's interface does not name them
for _k in ('idle_cycles_burned_per_day', 'settings', 'freezing_threshold', 'cycles'):
    NAMES[f'_{idl_hash(_k)}'] = _k
Settings = Rec({'freezing_threshold': Opt(Nat)})
UpdateSettings = Rec({'canister_id': Prin, 'settings': Settings})
StatusArg = Rec({'canister_id': Prin})


class T(Env):
    def mgmt(self, method, tv):
        """a management call from the exchange's controller (PocketIC's anonymous creator); (ok, raw or error)"""
        try:
            self.p.set_anonymous_sender()
            eff = {"CanisterId": base64.b64encode(self.x.bytes).decode()}
            return True, self.p.update_call_with_effective_principal(None, eff, method, encode([{'type': tv[0], 'value': tv[1]}]))
        except Exception as ex:
            return False, str(ex)[:200]

    def status(self):
        ok, raw = self.mgmt('canister_status', (StatusArg, {'canister_id': self.x.to_str()}))
        assert ok, raw
        d = named(decode(bytes(raw))[0]['value'])
        return int(d['cycles']), int(d['idle_cycles_burned_per_day']), int(d['settings']['freezing_threshold'])

    def threshold(self, secs):
        ok, raw = self.mgmt('update_settings', (UpdateSettings, {'canister_id': self.x.to_str(), 'settings': {'freezing_threshold': [secs]}}))
        return ok

    def seconds(self, n):
        for _ in range(n):
            self.p.advance_time(10 ** 9); self.run(1)


def main(run_dir):
    a, b, lp = who(700), who(701), who(702)
    e = T(2, [lp, a, b])
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10000 * E, 10000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.set_settings(roundSec=300); e.large_orders(10, 10)
    state = {'pull': None, 'round': None}

    def ensure():
        """a held pull (errBusy on token0) and an order in an open round; made with the threshold restored"""
        if state['pull'] is None:
            faults(e, t0, 1000, [{'errBusy': None}])
            before = {i for (k, i) in memo_calls(e, t0) if k == BC.PULL}
            r = e.swap(a, t0, 5 * E, [pid], t1)
            rid = r.get('ok', {}).get('row')
            row = e.q(e.x, 'getRow', (Nat, rid))[0] if rid is not None else None
            if row is None or row['stage'] != 'pulling': raise AssertionError(f'held pull not made: {r}')
            new = [i for (k, i) in memo_calls(e, t0) if k == BC.PULL and i not in before]
            if len(new) != 1: raise AssertionError(f'the held swap made pull memos {new}, not one')
            state['pull'] = {'row': rid, 'memo': new[0]}
        # a round that clears within 30 s could clear inside the 9 s check: let it settle, then open a new one
        if state['round'] is not None and e.q(e.x, 'getRound', (Nat, pid)) and state['round']['due'] < e.now() + 30 * 10 ** 9:
            w = 0
            while not settled(state['round']['row']) and w < 60: e.seconds(3); w += 3
            if not settled(state['round']['row']): raise AssertionError('a round did not settle with the threshold restored')
            state['round'] = None
        if state['round'] is None or not e.q(e.x, 'getRound', (Nat, pid)):
            # over largeOrderBps (0.1%) and inside one clear's step, so the order settles at the round's own clear
            r = e.swap(b, t1, 20 * E, [pid], t0)
            st = r.get('ok', {}).get('stage', str(r))
            if not st.startswith('in round'): raise AssertionError(f'round order not made: {st}')
            state['round'] = {'row': r['ok']['row'], 'due': e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt']}

    def tick():
        return memo_calls(e, t0).get((BC.PULL, state['pull']['memo']), 0)

    def credited(rid):
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        return row['stage'] != 'pulling'

    def settled(rid):
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        return not row['stage'].startswith('in round') and any(l['why'] == 'swap output' for l in row['legs'])

    def recover(stop):
        """after a top-up: the held pull credited, and the round open at the stop settled, with no call to the exchange"""
        p, rd = state['pull'], state['round']
        waited = 0
        while not credited(p['row']) and waited < RECOVERY_S: e.seconds(3); waited += 3
        stop['pull_credited_after_s'] = waited if credited(p['row']) else None
        due_s = max(0, (rd['due'] - e.now()) // 10 ** 9) if rd else 0
        w2 = 0
        while rd and not settled(rd['row']) and w2 < due_s + RECOVERY_S: e.seconds(3); w2 += 3
        stop['round_settled_after_s'] = w2 if rd and settled(rd['row']) else None
        stop['round_due_in_s'] = due_s
        ok = stop['pull_credited_after_s'] is not None and stop['round_settled_after_s'] is not None
        state['pull'] = None
        if rd and settled(rd['row']): state['round'] = None
        return ok

    e.threshold(TOP_UP_THRESHOLD)
    ensure()
    t_ = tick(); e.seconds(9)
    if tick() == t_: raise AssertionError('the sweeper does not tick before the squeeze')
    bal, idle, thr0 = e.status()
    print(f'start: balance {bal} idle/day {idle} threshold {thr0}', flush=True)
    steps = [k * 50 for k in range(60, 2, -1)] + list(range(148, -1, -2))
    stops, refused, red = [], 0, None
    for above_b in steps:
        e.threshold(TOP_UP_THRESHOLD); ensure()
        bal, idle, _ = e.status()
        thr = max(0, bal - above_b * 10 ** 9) * 86_400 // max(idle, 1)
        if not e.threshold(thr): refused += 1; continue
        t_ = tick(); e.seconds(9)
        if tick() != t_: continue
        stop = {'above_B': above_b, 'round_open': bool(e.q(e.x, 'getRound', (Nat, pid))), 'pull_open': not credited(state['pull']['row'])}
        faults(e, t0, 0, [{'none': None}])           # at the ledger; the exchange is not called
        e.threshold(TOP_UP_THRESHOLD)
        back = recover(stop)
        stop['back'] = back
        stops.append(stop)
        print(json.dumps(stop), flush=True)
        if not back: red = stop; break
    low = [s for s in stops if s['above_B'] <= 1600]
    after = None
    if red is None:
        e.threshold(TOP_UP_THRESHOLD); ensure()
        faults(e, t0, 0, [{'none': None}])
        after = {}
        recover(after)
    p1, p2 = [], []
    if red is not None: p1.append(f'at {red["above_B"]} B above the reserve the timers stopped and did not come back after the top-up: {red}')
    for s in stops:
        if not (s['round_open'] and s['pull_open']): p1.append(f'at {s["above_B"]} B: the stop found no open round or no open pull ({s})')
        if s['back'] and s['round_settled_after_s'] is None: p2.append(f'at {s["above_B"]} B: the round did not settle')
    if not low: p1.append(f'no stop at 1,600 B or below (stops at {[s["above_B"] for s in stops]}): the bug region was not reached')
    if after is not None and (after.get('pull_credited_after_s') is None or after.get('round_settled_after_s') is None):
        p1.append(f'after the walk the timers do not work: {after}')
    if not e.books_ok(): p2.append('books differ')
    rep = {'stops': len(stops), 'low_stops': len(low), 'refused_settings': refused, 'stops_detail': stops, 'after': after,
           'slowest_pull_s': max([s['pull_credited_after_s'] or 0 for s in stops], default=None), 'proof1': p1, 'proof2': p2}
    json.dump(rep, open(os.path.join(run_dir, 'timers.json'), 'w'), indent=1, default=str)
    for x in p1: print('PROOF1', x)
    for x in p2: print('PROOF2', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: timers; stops {len(stops)}, at 1,600 B or below {len(low)}; '
          f'proof1 findings {len(p1)}; proof2 findings {len(p2)}', flush=True)


if __name__ == '__main__':
    d = sys.argv[1]; os.makedirs(d, exist_ok=True)
    t = time.time()
    try: main(d)
    except Exception as ex:
        import traceback; traceback.print_exc()
        print(f'PROOF1 exception {type(ex).__name__}: {str(ex)[:300]}')
        print('RESULT FAIL: timers; harness exception')
    print(f'({time.time() - t:.0f}s)')
