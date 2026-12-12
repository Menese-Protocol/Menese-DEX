"""Fewer messages (docs/TESTS.md, "Fewer messages"): what the exchange sends while work waits, who may make it work, and
what a trap in one item does to the others.

  XC_WASM=.build/exchange.wasm XC_TRAP_WASM=.build/exchange-trap.wasm XC_LEDGER=<fault ledger> \\
    python3 test/py/fewer_messages.py <run_dir> [line ...]

Lines (all by default):
  backoff  a pull the ledger answers "busy" for 7,200 s of clock, in 2 s steps with no call to the exchange: the
           ledger's count of the pull's calls is between 8 and 11 (the swap's own attempt, then 5 s, 5 s, 30 s, 2 min,
           5 min, 15 min and every 30 min), and the exchange wakes at most 30 times (the tries and 12 housekeeping
           passes); the pull is credited at its next try once the ledger answers.
  doors    with nothing behind, 250 ingress calls of each of runSweep, clearRounds, activateSettings and
           forwardDaoFees, from the anonymous principal and from 249 others, are all refused, the state hash is
           unchanged and the balance falls by no more than 1 M cycles; governance's calls of the first three go
           through. (A caller other than governance while the exchange is behind: test/py/wake_walk.py.)
  trap     on the probe build test/probes/lane_trap.py, maxInFlightPerToken 1 (one lane per token): three swaps whose
           pulls the ledger holds, the middle row marked to trap, then the ledger answers. Within 600 s the other two
           are credited and the marked one is not; over the next 3,600 s its lane traps at most 3 times; unmarked, it is
           credited by its next try plus 60 s. Each pull has exactly one block, and the books equal the ledgers.
Prints PASS or FAIL per line and a RESULT line."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc
import blockcheck as BC
from drain import faults, memo_calls

E = 10 ** 8
SEC = 10 ** 9
for _k in ('wakes', 'nextTry', 'laneTraps', 'suspects', 'lanes', 'housekeeping', 'cycles', 'scheduled'):
    NAMES[f'_{idl_hash(_k)}'] = _k
results = {}


def check(name, ok, detail):
    results[name] = {'pass': bool(ok), 'detail': detail}
    print(('PASS' if ok else 'FAIL'), name, json.dumps(detail, default=str), flush=True)


def seconds(e, n, step=1):
    for _ in range(n // step):
        e.p.advance_time(step * SEC); e.run(1)


def world(users):
    e = Env(2, users)
    t0, t1 = e.ledgers
    e.open_pool(users[0], 3000, 2 ** 96, -887220, 887220, 10000 * E, 10000 * E)
    return e, t0, t1, e.q(e.x, 'listPools')[0]['id']


def held_swap(e, u, t0, t1, pid, amount=5 * E):
    before = {i for (k, i) in memo_calls(e, t0) if k == BC.PULL}
    r = e.swap(u, t0, amount, [pid], t1)
    rid = r.get('ok', {}).get('row')
    row = e.q(e.x, 'getRow', (Nat, rid))[0] if rid is not None else None
    if row is None or row['stage'] != 'pulling': raise AssertionError(f'held pull not made: {r}')
    new = [i for (k, i) in memo_calls(e, t0) if k == BC.PULL and i not in before]
    if len(new) != 1: raise AssertionError(f'pull memos {new}')
    return rid, new[0]


def pulling(e, rid):
    return e.q(e.x, 'getRow', (Nat, rid))[0]['stage'] == 'pulling'


def memo_blocks(e, led, kind, i):
    m = b'MX' + bytes([kind]) + i.to_bytes(8, 'big')
    return sum(1 for b in BC.parse(e, led) if b['memo'] == m)


def line_backoff():
    lp, a = who(720), who(721)
    e, t0, t1, pid = world([lp, a])
    faults(e, t0, 1000, [{'errBusy': None}])
    w0 = int(e.q(e.x, 'costMeter')['wakes'])
    rid, memo = held_swap(e, a, t0, t1, pid)
    seconds(e, 7200, 2)
    calls = memo_calls(e, t0).get((BC.PULL, memo), 0)
    wakes = int(e.q(e.x, 'costMeter')['wakes']) - w0
    faults(e, t0, 0, [{'none': None}])
    nt = e.q(e.x, 'costMeter')['nextTry']
    wait = (int(nt[0]) - e.now()) // SEC + 5 if nt else 5
    seconds(e, max(5, wait), 1)
    ok = 8 <= calls <= 11 and wakes <= 30 and not pulling(e, rid) and memo_blocks(e, t0, BC.PULL, memo) == 1 and e.books_ok()
    check('backoff', ok, {'pull_calls_in_7200s': calls, 'wakes_in_7200s': wakes, 'credited_after_s': wait,
                          'pull_blocks': memo_blocks(e, t0, BC.PULL, memo)})


def line_doors():
    lp = who(730)
    e, t0, t1, pid = world([lp])
    seconds(e, 30)
    h0, b0 = e.state_hash(), e.p.get_cycles_balance(e.x)
    callers = [Principal.anonymous()] + [Principal.self_authenticating(b'DR' + n.to_bytes(4, 'big') + bytes(26)) for n in range(249)]
    passed = {}
    for m in ('runSweep', 'clearRounds', 'activateSettings', 'forwardDaoFees'):
        n = 0
        for c in callers:
            try:
                e.call(c, e.x, m); n += 1
            except Exception:
                pass
        passed[m] = n
    h1, b1 = e.state_hash(), e.p.get_cycles_balance(e.x)
    gov = {}
    for m in ('runSweep', 'clearRounds', 'activateSettings'):
        try:
            e.call(GOV, e.x, m); gov[m] = 'ok'
        except Exception as ex:
            gov[m] = 'refused ' + str(ex)[:60]
    ok = all(v == 0 for v in passed.values()) and h0 == h1 and b0 - b1 <= 10 ** 6 and all(v == 'ok' for v in gov.values())
    check('doors', ok, {'accepted_of_250': passed, 'state_unchanged': h0 == h1, 'balance_drop': b0 - b1, 'governance': gov})


def line_trap():
    w = os.environ.get('XC_TRAP_WASM') or os.path.join(ROOT, '.build/exchange-trap.wasm')
    os.environ['XC_WASM'] = w; os.environ['XC_UPGRADE_WASM'] = w
    lp, u = who(740), [who(741), who(742), who(743)]
    e, t0, t1, pid = world([lp] + u)
    e.set_settings(maxInFlightPerToken=1)
    faults(e, t0, 1000, [{'errBusy': None}])
    held = [held_swap(e, x, t0, t1, pid, (5 + i) * E) for i, x in enumerate(u)]
    (ra, ma), (rb, mb), (rc, mc) = held
    e.call(GOV, e.x, 'labTrapRow', (Nat, rb), (Bool, True))
    faults(e, t0, 0, [{'none': None}])
    t = 0
    while (pulling(e, ra) or pulling(e, rc)) and t < 600: seconds(e, 3); t += 3
    first = {'a_credited': not pulling(e, ra), 'c_credited': not pulling(e, rc), 'b_pulling': pulling(e, rb), 'after_s': t,
             'laneTraps': int(e.q(e.x, 'costMeter')['laneTraps']), 'suspects': int(e.q(e.x, 'costMeter')['suspects'])}
    lt0 = first['laneTraps']
    seconds(e, 3600, 3)
    hour = int(e.q(e.x, 'costMeter')['laneTraps']) - lt0
    e.call(GOV, e.x, 'labTrapRow', (Nat, rb), (Bool, False))
    nt = e.q(e.x, 'costMeter')['nextTry']
    wait = (int(nt[0]) - e.now()) // SEC + 60 if nt else 60
    t2 = 0
    while pulling(e, rb) and t2 < max(wait, 60): seconds(e, 3); t2 += 3
    blocks = [memo_blocks(e, t0, BC.PULL, m) for m in (ma, mb, mc)]
    found, _ = BC.reconcile(e)
    ok = (first['a_credited'] and first['c_credited'] and first['b_pulling'] and hour <= 3 and not pulling(e, rb)
          and blocks == [1, 1, 1] and not found and e.books_ok())
    check('trap', ok, {'first_600s': first, 'lane_traps_next_hour': hour, 'b_credited_after_unmark_s': t2,
                       'pull_blocks': blocks, 'blockcheck': found[:3]})


LINES = {'backoff': line_backoff, 'doors': line_doors, 'trap': line_trap}

if __name__ == '__main__':
    d = sys.argv[1]; os.makedirs(d, exist_ok=True)
    want = sys.argv[2:] or list(LINES)
    t = time.time()
    for name in want:
        try:
            LINES[name]()
        except Exception as ex:
            import traceback; traceback.print_exc()
            check(name, False, {'exception': f'{type(ex).__name__}: {str(ex)[:300]}'})
    json.dump(results, open(os.path.join(d, 'fewer_messages.json'), 'w'), indent=1, default=str)
    n = sum(1 for v in results.values() if v['pass'])
    print(f'RESULT {n} of {len(results)}  ({time.time() - t:.0f}s)')
