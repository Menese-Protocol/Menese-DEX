"""The wake-up near the freezing line (docs/TESTS.md): the exchange's balance is spent down to the freezing reserve in
small steps, with the freezing threshold left at its value, and at every step the exchange either keeps waking by
itself or, after a top-up, wakes again from one outside call. Then the work it was holding finishes.

  XC_WASM=.build/exchange-burn.wasm XC_LEDGER=<fault ledger> python3 test/py/wake_walk.py <run_dir> [from_B] [step_B]

The module is the probe build test/probes/cycles_burn.py (the exchange plus labBurn, governance only). A pull held by
errBusy on token0 is on the schedule. Each step burns the balance to from_B, from_B - step_B, ... 0 B above the
freezing reserve (the idle cost over the threshold), moves the clock to the exchange's next wake-up plus 2 s, and reads
costMeter.wakes. A step where it did not grow is a stop: 2,000 B are added (the top-up) and the clock moves 30 s. When
the exchange woke by itself, the stop is "back". When it did not, the IC has used up its wake-up (a global timer due
while the balance is above the reserve by less than one message's prepayment is not run), and one outside call must
bring it back: the clock moves past the door delay (the exchange is behind), and the call alternates between runSweep
from an anonymous caller, activateSettings from governance and clearRounds from an anonymous caller. The stop is
"revived" when wakes then grow by themselves within the next wake-up plus 30 s, with no further call. RED: a stop
neither back nor revived. After the walk: 30 TC are added, the fault is switched off at the ledger, and the held pull
must be credited by its next try plus 90 s with no call to the exchange; books equal ledger balances."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import blockcheck as BC
from drain import faults, memo_calls

E = 10 ** 8
SEC = 10 ** 9
B = 10 ** 9
TOP_UP = 2_000 * B
DOOR_LATE_S = 120
RECOVERY_S = 90

for _k in ('idle_cycles_burned_per_day', 'settings', 'freezing_threshold', 'cycles', 'wakes', 'wakeAt', 'nextTry', 'wakeRefusals'):
    NAMES[f'_{idl_hash(_k)}'] = _k
StatusArg = Rec({'canister_id': Prin})


class T(Env):
    def status(self):
        self.p.set_anonymous_sender()
        eff = {"CanisterId": base64.b64encode(self.x.bytes).decode()}
        raw = self.p.update_call_with_effective_principal(None, eff, 'canister_status', encode([{'type': StatusArg, 'value': {'canister_id': self.x.to_str()}}]))
        d = named(decode(bytes(raw))[0]['value'])
        return int(d['cycles']), int(d['idle_cycles_burned_per_day']), int(d['settings']['freezing_threshold'])

    def above(self):
        bal, idle, thr = self.status()
        return bal - idle * thr // 86_400

    def burn_to(self, above_b):
        over = self.above() - above_b * B
        if over > 0: self.call(GOV, self.x, 'labBurn', (Nat, over))

    def seconds(self, n):
        for _ in range(n):
            self.p.advance_time(SEC); self.run(1)

    def to_time(self, t_ns):
        d = t_ns - self.now()
        if d > 2 * SEC:
            self.p.advance_time(d - 2 * SEC); self.run(2)
        self.seconds(2)

    def wakes(self):
        return int(self.q(self.x, 'costMeter')['wakes'])

    def wake_at(self):
        return int(self.q(self.x, 'sweepMeter')['wakeAt'])

    def anon(self, m):
        try:
            self.call(Principal.anonymous(), self.x, m); return 'ok'
        except Exception as ex:
            return 'refused ' + str(ex)[:80]


def main(run_dir, from_b, step_b):
    a, lp = who(710), who(712)
    e = T(2, [lp, a])
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10000 * E, 10000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    faults(e, t0, 1000, [{'errBusy': None}])
    before = {i for (k, i) in memo_calls(e, t0) if k == BC.PULL}
    r = e.swap(a, t0, 5 * E, [pid], t1)
    rid = r.get('ok', {}).get('row')
    row = e.q(e.x, 'getRow', (Nat, rid))[0] if rid is not None else None
    if row is None or row['stage'] != 'pulling': raise AssertionError(f'held pull not made: {r}')
    memo = [i for (k, i) in memo_calls(e, t0) if k == BC.PULL and i not in before]
    if len(memo) != 1: raise AssertionError(f'the held swap made pull memos {memo}, not one')
    memo = memo[0]
    _, _, thr0 = e.status()
    steps, red, n_rev = [], None, 0
    doors = [('runSweep', 'anonymous'), ('activateSettings', 'governance'), ('clearRounds', 'anonymous')]
    for above_b in range(from_b, -1, -step_b):
        e.burn_to(above_b)
        w0, at = e.wakes(), e.wake_at()
        e.to_time(max(at, e.now()) + SEC)
        if e.wakes() > w0: continue
        st = {'above_B': above_b, 'wake_was_in_s': max(0, (at - e.now()) // SEC + 3)}
        e.p.add_cycles(e.x, TOP_UP)
        w1 = e.wakes(); e.seconds(30)
        if e.wakes() > w1:
            st['outcome'] = 'back'
        else:
            # used up: one outside call, once the exchange is behind (the doors' delay)
            e.seconds(DOOR_LATE_S - 30 + 5)
            if e.wakes() > w1:
                st['outcome'] = 'back late'
            else:
                door, who_ = doors[n_rev % len(doors)]; n_rev += 1
                if who_ == 'governance':
                    e.call(GOV, e.x, door); res = 'ok'
                else:
                    res = e.anon(door)
                st['call'] = f'{door} by {who_}: {res}'
                w2 = e.wakes(); nxt = e.wake_at()
                e.to_time(max(nxt, e.now()) + 30 * SEC)
                st['outcome'] = 'revived' if e.wakes() > w2 else 'stranded'
                st['wakes_after_call'] = e.wakes() - w2
        steps.append(st)
        print(json.dumps(st), flush=True)
        if st['outcome'] == 'stranded': red = st; break
    e.p.add_cycles(e.x, 30_000 * B)
    if red is not None:
        e.seconds(DOOR_LATE_S + 5); e.anon('runSweep')
    faults(e, t0, 0, [{'none': None}])
    nt = e.q(e.x, 'costMeter')['nextTry']
    e.to_time(max(int(nt[0]) if nt else e.now(), e.now()) + SEC)
    waited = 0
    def credited(): return e.q(e.x, 'getRow', (Nat, rid))[0]['stage'] != 'pulling'
    while not credited() and waited < RECOVERY_S: e.seconds(3); waited += 3
    after = {'credited': credited(), 'after_next_try_s': waited, 'pull_calls': memo_calls(e, t0).get((BC.PULL, memo), 0),
             'threshold_s': thr0}
    p1, p2 = [], []
    if red is not None: p1.append(f'at {red["above_B"]} B the exchange stopped and one outside call did not bring it back: {red}')
    if not after['credited']: p1.append(f'the held pull was not credited at its next try: {after}')
    if not e.books_ok(): p2.append('books differ')
    counts = {k: sum(1 for s in steps if s['outcome'] == k) for k in ('back', 'back late', 'revived', 'stranded')}
    json.dump({'steps': steps, 'after': after, 'counts': counts, 'proof1': p1, 'proof2': p2},
              open(os.path.join(run_dir, 'wake_walk.json'), 'w'), indent=1, default=str)
    for x in p1: print('PROOF1', x)
    for x in p2: print('PROOF2', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: wake walk {from_b}..0 B by {step_b} (threshold {thr0} s); '
          f'stops {len(steps)} {counts}; pull credited {after["credited"]} after {after["pull_calls"]} ledger calls in all', flush=True)


if __name__ == '__main__':
    d = sys.argv[1]; os.makedirs(d, exist_ok=True)
    fb = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
    sb = int(sys.argv[3]) if len(sys.argv) > 3 else 5
    t = time.time()
    try: main(d, fb, sb)
    except Exception as ex:
        import traceback; traceback.print_exc()
        print(f'PROOF1 exception {type(ex).__name__}: {str(ex)[:300]}')
        print('RESULT FAIL: wake walk; harness exception')
    print(f'({time.time() - t:.0f}s)')
