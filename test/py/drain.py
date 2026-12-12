"""The refused-pull drain (docs/TESTS.md, 4-1 to 4-7).

  XC_LEDGER=.build/fault_ledger.wasm python3 test/py/drain.py <mode> <exchange.wasm> <run_dir>

The ledgers are test/ledger/FaultLedger.mo with its concurrency and per-memo call counts.
modes:
  refused  part 1: 3 windows of 2,000 swaps whose every pull the ledger refuses (GenericError), from a caller with an
           allowance and a balance, and no sweep at all. At the end of each window: openWork pulls 0; every reply
           "err payment did not arrive: ..."; each pull memo called exactly twice at the ledger; no block with a
           pull memo; the caller's balance unchanged (4-1)
  doubt    the doubt rule on each fault mode, the same script on this build and on the comparison build given as
           a fourth argument: the outcomes must be equal (4-2)
  plant    applyThenFalseErr alone, for the plant build (4-3): expected red there, green on the exchange
  parallel 20,000 pulls held unknown by errBusy, then released to calls that each wait 2 ledger ticks: drain within
           the sweeps written in docs/TESTS.md, and no token past its in-flight cap (4-4)
  flood    100 honest swaps among 20,000 requests from new principals with no allowance, sent 200 at a time (4-5)
  fair     n = 337 open pulls held by errBusy for ever: each one attempted within ceil(n / 100) + 1 sweeps (4-6)
A sweep is 6 s of time and a number of rounds given per mode. Prints PASS or FAIL lines and a RESULT line; a plant
run's expectation (red) is read from the RESULT line by the person reading it, not inverted here."""
import json, math, os, sys, time
from xc import *
import blockcheck as BC


def fresh(n):
    """A principal for flood caller n (4-byte id, distinct from every who(n) principal, which repeats 2 bytes)."""
    return Principal.self_authenticating(b'FL' + n.to_bytes(4, 'big') + bytes(26))

Q96 = 2 ** 96
FEE = 10_000
SWEEP_PULLS = 100


def setup(w, users=2):
    LP, U = who(951), who(952)
    e = Env(2, [LP, U] + [who(953 + i) for i in range(users - 2)], exchange_wasm=w)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 15, 10 ** 15)
    e.settle()
    pid = e.q(e.x, 'listPools')[0]['id']
    return e, LP, U, t0, t1, pid


def plain(r):
    """A reply without its refusal code (src/Refuse.mo: "err E_PAYMENT: payment did not arrive" reads as "err payment
    did not arrive"), so the texts below match on this module and on modules from before the codes."""
    if r.startswith('err E_') and ': ' in r: return 'err ' + r.split(': ', 1)[1]
    return r


def sweep(e, rounds):
    e.p.advance_time(6 * 10 ** 9); e.run(rounds)


def faults(e, led, permille, modes, methods=('icrc2_transfer_from',), seed=11):
    e.call(GOV, led, 'setRandomFaults', (Nat, seed), (Nat, permille), (Vec(Mode), modes), (Vec(Text), list(methods)))


def memo_calls(e, led):
    """pull or payout id -> calls at this ledger, from the ledger's own count"""
    out = {}
    for m, n in e.q(led, 'callsByMemo'):
        b = bytes(m)
        if len(b) == 11 and b[:2] == b'MX': out[(b[2], int.from_bytes(b[3:11], 'big'))] = n
    return out


def text(r):
    if isinstance(r, dict) and 'err' in r: return 'err ' + str(r['err'])
    if isinstance(r, dict) and 'ok' in r: return 'ok ' + str(r['ok'].get('stage', ''))
    return str(r)[:160]


def run_refused(w):
    e, LP, U, t0, t1, pid = setup(w)
    before = set(memo_calls(e, t0))      # the LP's own pull, made before the faults (not part of the test)
    pre_ids = {i for (kind, i) in before | set(memo_calls(e, t1)) if kind == BC.PULL}
    faults(e, t0, 1000, [{'errGeneric': None}])
    b0 = e.bal(t0, U)
    p1, p2, ends = [], [], []
    try: j_prev = e.q(e.x, 'getJournal')     # builds with journal retention; earlier builds have none
    except Exception: j_prev = None
    for win in range(3):
        n0 = e.q(e.x, 'rowCount')
        replies = {}
        for k in range(2_000):
            r = plain(text(e.swap(U, t0, 10 ** 6 + k, [pid], t1)))
            key = r[:len('err payment did not arrive: #GenericError')]
            replies[key] = replies.get(key, 0) + 1
        ow = e.q(e.x, 'openWork')
        calls = memo_calls(e, t0)
        pulls_here = {i: n for (kind, i), n in calls.items() if kind == BC.PULL and (kind, i) not in before}
        ends.append({'window': win + 1, 'replies': replies, 'openWork': ow, 'rowCount': [n0, e.q(e.x, 'rowCount')],
                     'pull_memos': len(pulls_here), 'calls_per_memo': sorted(set(pulls_here.values()))})
        if set(replies) != {'err payment did not arrive: #GenericError'}: p1.append(f'window {win + 1}: replies {replies}')
        if ow['pulls'] != 0: p1.append(f'window {win + 1}: openWork {ow}, with no sweep')
        if set(pulls_here.values()) != {2}: p2.append(f'window {win + 1}: calls per pull memo {sorted(set(pulls_here.values()))}, not exactly 2')
        if j_prev is not None:
            # the forgotten count, on a build with journal retention (docs/TESTS.md, 4-1)
            j = e.q(e.x, 'getJournal'); n1 = e.q(e.x, 'rowCount')
            ends[-1]['journal'] = {k: j[k] for k in ('rows', 'pulls', 'legs', 'forgotten')}
            if j['forgotten'] - j_prev['forgotten'] != 2_000: p1.append(f'window {win + 1}: forgotten grew by {j["forgotten"] - j_prev["forgotten"]}, not 2,000')
            if (j['rows'], j['pulls'], j['legs']) != (j_prev['rows'], j_prev['pulls'], j_prev['legs']):
                p1.append(f'window {win + 1}: journal rows/pulls/legs {[j_prev[k] for k in ("rows", "pulls", "legs")]} -> {[j[k] for k in ("rows", "pulls", "legs")]}')
            live = [i for i in range(n0, n1) if e.q(e.x, 'getRow', (Nat, i))]
            if live: p1.append(f'window {win + 1}: {len(live)} of the window\'s {n1 - n0} ids answer from getRow: {live[:5]}')
            j_prev = j
        print(f'  window {win + 1}: {ends[-1]}', flush=True)
    found, by_memo = BC.reconcile(e)
    pull_blocks = sum(len(v) for (tok, kind, i), v in by_memo.items() if kind == BC.PULL and i not in pre_ids)
    if pull_blocks: p2.append(f'{pull_blocks} blocks with a pull memo')
    if e.bal(t0, U) != b0: p2.append(f'caller balance {b0} -> {e.bal(t0, U)}')
    p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return {'windows': ends, 'pull_blocks': pull_blocks}, p1, p2


DOUBT_MODES = [('errGeneric once', [{'errGeneric': None}]), ('applyThenFalseErr', [{'applyThenFalseErr': None}]),
               ('applyThenErr', [{'applyThenErr': None}]), ('applyThenReject', [{'applyThenReject': None}]),
               ('applyThenHold', [{'applyThenHold': 'g'}])]


def doubt_case(w, name, script):
    e, LP, U, t0, t1, pid = setup(w)
    if name == 'applyThenHold': e.call(GOV, t0, 'setGate', (Text, 'g'), (Bool, False))
    e.call(GOV, t0, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), script))
    b0 = (e.bal(t0, U), e.bal(t1, U))
    if name == 'applyThenHold':
        # the swap's own pull is held at the ledger: its reply waits on that call, so the swap is submitted and read
        # once the gate opens (a blocking call would never return while the ledger holds the pull)
        m = e.submit(U, e.x, 'swap', (SwapArgs, e.swap_args(U, t0, 10 ** 8, [pid], t1)))
        for _ in range(40): sweep(e, 3)
        e.call(GOV, t0, 'setGate', (Text, 'g'), (Bool, True))
        for _ in range(400):
            if e.status(m) is not None: break
            e.run(1)
        r = text(e.status(m))
    else:
        r = text(e.swap(U, t0, 10 ** 8, [pid], t1))
    e.settle(200)
    rid = e.q(e.x, 'rowCount') - 1
    while rid >= 0 and not e.q(e.x, 'getRow', (Nat, rid)): rid -= 1
    row = e.q(e.x, 'getRow', (Nat, rid))[0]
    pulls = e.q(e.x, 'getPulls', (Nat, rid))
    found, by_memo = BC.reconcile(e)
    return {'reply_kind': r.split(' ')[0], 'stage': row['stage'], 'pulls': [p['state'].split(' ')[0] for p in pulls],
            'legs': sorted(g['state'].split(' ')[0] for g in row['legs']),
            'net_t0': e.bal(t0, U) - b0[0], 'net_t1': e.bal(t1, U) - b0[1], 'books_ok': e.books_ok(),
            'blockcheck': found, 'memo_twice': [str(k) for k, v in by_memo.items() if len(v) > 1]}, r


def run_doubt(w, wref):
    p1, p2, cases = [], [], {}
    for name, script in DOUBT_MODES:
        a, ra = doubt_case(w, name, script)
        b, rb = doubt_case(wref, name, script)
        cases[name] = {'this': a, 'reply_this': ra, 'reference': b, 'reply_reference': rb}
        keys = ('stage', 'pulls', 'legs', 'net_t0', 'net_t1', 'books_ok')
        if any(a[k] != b[k] for k in keys): p1.append(f'{name}: outcome differs: {[(k, a[k], b[k]) for k in keys if a[k] != b[k]]}')
        if name in ('errGeneric once', 'applyThenFalseErr') and not all(s == 'credited' for s in a['pulls']):
            p1.append(f'{name}: pull ends {a["pulls"]}, not credited')
        if a['blockcheck'] or a['memo_twice']: p2.append(f'{name}: blockcheck {a["blockcheck"]}, memo twice {a["memo_twice"]}')
        print(f'  {name}: {a["stage"]} {a["pulls"]} / reference {b["stage"]} {b["pulls"]}', flush=True)
    return {'cases': cases}, p1, p2


def run_plant(w):
    a, r = doubt_case(w, 'applyThenFalseErr', [{'applyThenFalseErr': None}])
    p1, p2 = [], []
    if not all(s == 'credited' for s in a['pulls']): p1.append(f'applyThenFalseErr: pull ends {a["pulls"]}, stage {a["stage"]}; caller net {a["net_t0"]} on the input token, {a["net_t1"]} on the output')
    if a['blockcheck'] or a['memo_twice']: p2.append(f'blockcheck {a["blockcheck"]}, memo twice {a["memo_twice"]}')
    return {'case': a, 'reply': r}, p1, p2


def run_parallel(w, n=20_000, rounds=16, limit=450):
    e, LP, U, t0, t1, pid = setup(w)
    faults(e, t0, 1000, [{'errBusy': None}])
    t = time.time()
    for k in range(n):
        e.swap(U, t0, 10 ** 6, [pid], t1)
        if k % 5000 == 4999: print(f'  {k + 1} swaps ({time.time() - t:.0f}s), openWork {e.q(e.x, "openWork")}', flush=True)
    held = e.q(e.x, 'openWork')
    faults(e, t0, 1000, [{'delay': 2}], ('icrc2_transfer_from', 'icrc1_transfer'))
    faults(e, t1, 1000, [{'delay': 2}], ('icrc2_transfer_from', 'icrc1_transfer'))
    for l in (t0, t1): e.call(GOV, l, 'resetConcurrency')
    cap = e.q(e.x, 'getSettings')['maxInFlightPerToken']
    p1, p2, top, k, pulls_done = [], [], 0, 0, None
    while k < limit:
        e.p.advance_time(6 * 10 ** 9)
        for _ in range(rounds):
            e.run(1)
            for l in (t0, t1):
                f = e.q(e.x, 'tokenState', (Prin, l.to_str()))[0]['inFlight']
                top = max(top, f)
        k += 1
        ow = e.q(e.x, 'openWork')
        if pulls_done is None and ow['pulls'] == 0: pulls_done = k
        if ow['pulls'] == 0 and ow['legs'] == len(e.q(e.x, 'myClaims', (Prin, U.to_str()))): break
    ow = e.q(e.x, 'openWork')
    conc = {l.to_str(): e.q(l, 'concurrency') for l in (t0, t1)}
    out = {'held': held, 'sweeps': k, 'pulls_drained_at': pulls_done, 'end': ow, 'inFlight_max': top, 'cap': cap,
           'ledger_concurrency': conc, 'rounds_per_sweep': rounds, 'seconds': round(time.time() - t)}
    if held['pulls'] != n: p1.append(f'{held["pulls"]} pulls held, not {n}')
    if k >= limit: p1.append(f'not drained within {limit} sweeps: {ow}')
    if top > cap: p1.append(f'a token reached {top} in flight (cap {cap})')
    for tok, c in conc.items():
        if c['max'] > cap: p2.append(f'ledger {tok} saw {c["max"]} transfers at once (cap {cap})')
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return out, p1, p2


def run_flood(w, n=20_000, honest=100, batch=200):
    e, LP, U, t0, t1, pid = setup(w)
    pre = set(memo_calls(e, t0))         # the LP's own pull, made by the setup (not part of the test)
    n0 = e.q(e.x, 'rowCount')
    replies, ok, msgs_h, t = {}, 0, [], time.time()
    in_flight = []   # T0's inFlight after every round of every batch (4-5)
    per = n // honest
    for h in range(honest):
        msgs = [e.submit(fresh(h * per + i), e.x, 'swap', (SwapArgs, e.swap_args(fresh(h * per + i), t0, 10 ** 6, [pid], t1)))
                for i in range(per)]
        mh = e.submit(U, e.x, 'swap', (SwapArgs, e.swap_args(U, t0, 10 ** 6, [pid], t1)))
        pending = msgs + [mh]
        for _ in range(400):
            if all(e.status(m) is not None for m in pending): break
            e.run(1)
            in_flight.append(e.q(e.x, 'tokenState', (Prin, t0.to_str()))[0]['inFlight'])
        for m in msgs:
            r = plain(text(e.status(m))); key = r.split(' is ')[0] if r.startswith('err allowance') else r[:60]
            replies[key] = replies.get(key, 0) + 1
        msgs_h.append(text(e.status(mh)))
        if h % 25 == 24: print(f'  {h + 1} batches ({time.time() - t:.0f}s)', flush=True)
    e.settle(200)
    good = sum(1 for r in msgs_h if r.startswith('ok'))
    rows = e.q(e.x, 'rowCount') - n0
    p1, p2 = [], []
    out = {'honest_ok': good, 'honest': honest, 'honest_replies': sorted(set(msgs_h)), 'flood_replies': replies, 'rows_added': rows,
           'openWork': e.q(e.x, 'openWork'), 'seconds': round(time.time() - t)}
    if good != honest: p1.append(f'{good} of {honest} honest swaps answered ok: {sorted(set(msgs_h))[:4]}')
    if set(replies) != {'err allowance on T0'}: p1.append(f'flood replies {replies}')
    # rowCount is nextId, shared by rows, pulls and legs (docs/TESTS.md, 4-5): an honest swap takes three
    if rows != 3 * honest: p2.append(f'rowCount grew by {rows}, not {3 * honest}')
    nrow = npull = nleg = cred = paid = 0
    for rid in range(n0, n0 + rows):
        v = e.q(e.x, 'getRow', (Nat, rid))
        if not v: continue
        nrow += 1
        ps = e.q(e.x, 'getPulls', (Nat, rid)); npull += len(ps); cred += sum(1 for q in ps if q['state'].startswith('credited'))
        nleg += len(v[0]['legs']); paid += sum(1 for g in v[0]['legs'] if g['state'].startswith('paid'))
    out.update({'rows': nrow, 'pulls': npull, 'pulls_credited': cred, 'legs': nleg, 'legs_paid': paid})
    if (nrow, npull, cred, nleg, paid) != (honest,) * 5: p2.append(f'new ids hold rows {nrow}, pulls {npull} (credited {cred}), legs {nleg} (paid {paid}); want {honest} each')
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    # 4-5: no flood request holds an in-flight slot. Only the honest swap
    # of a batch can hold one, so T0's inFlight never passes 1; T0's ledger saw transfer_from only for the honest
    # pulls, by its own per-memo count.
    calls = memo_calls(e, t0)
    pull_memos = sorted(i for (k, i) in calls if k == 0x50 and (k, i) not in pre)
    honest_pulls = sorted(q['id'] for rid in range(n0, n0 + rows) for q in (e.q(e.x, 'getPulls', (Nat, rid)) if e.q(e.x, 'getRow', (Nat, rid)) else []))
    out.update({'b_in_flight_max': max(in_flight or [0]), 'b_in_flight_reads': len(in_flight), 'b_pull_memos_at_ledger': len(pull_memos),
                'b_in_flight_end': e.q(e.x, 'tokenState', (Prin, t0.to_str()))[0]['inFlight']})
    if out['b_in_flight_max'] > 1: p1.append(f'B: T0 inFlight reached {out["b_in_flight_max"]} during the flood')
    if out['b_in_flight_end'] != 0: p1.append(f'B: T0 inFlight {out["b_in_flight_end"]} at the end')
    if pull_memos != honest_pulls: p2.append(f'B: transfer_from memos at the ledger {len(pull_memos)}, honest pulls {len(honest_pulls)}')
    return out, p1, p2


def run_fair(w, n=337, rounds=6, sweeps=8):
    e, LP, U, t0, t1, pid = setup(w)
    pre = set(memo_calls(e, t0))         # the LP's own pull, made before the faults (not part of the test)
    faults(e, t0, 1000, [{'errBusy': None}])
    for k in range(n): e.swap(U, t0, 10 ** 6, [pid], t1)
    base = {i: c for (kind, i), c in memo_calls(e, t0).items() if kind == BC.PULL and (kind, i) not in pre}
    first = {}
    for s in range(1, sweeps + 1):
        sweep(e, rounds)
        now_ = {i: c for (kind, i), c in memo_calls(e, t0).items() if kind == BC.PULL and (kind, i) not in pre}
        for i, c in now_.items():
            if i not in first and c > base.get(i, 0): first[i] = s
    bound = math.ceil(n / SWEEP_PULLS) + 1
    late = sorted(i for i in base if first.get(i, sweeps + 1) > bound)
    out = {'n': n, 'bound_sweeps': bound, 'open': e.q(e.x, 'openWork'), 'attempted_by_sweep': {s: sum(1 for v in first.values() if v == s) for s in range(1, sweeps + 1)},
           'not_attempted_within_bound': len(late), 'pulls_seen': len(base)}
    p1, p2 = [], []
    if len(base) != n: p1.append(f'{len(base)} pull memos at the ledger, not {n}')
    if late: p1.append(f'{len(late)} of {n} pulls not attempted within {bound} sweeps (first ids {late[:5]})')
    if e.q(e.x, 'openWork')['pulls'] != n: p2.append(f'openWork {e.q(e.x, "openWork")}, not {n} pulls held')
    return out, p1, p2


if __name__ == '__main__':
    mode, w, run_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    try:
        f = {'refused': lambda: run_refused(w), 'doubt': lambda: run_doubt(w, sys.argv[4]), 'plant': lambda: run_plant(w),
             'parallel': lambda: run_parallel(w), 'flood': lambda: run_flood(w), 'fair': lambda: run_fair(w)}[mode]
        out, p1, p2 = f()
    except Exception as ex:
        import traceback; traceback.print_exc()
        out, p1, p2 = {'mode': mode}, [f'exception {type(ex).__name__}: {str(ex)[:300]}'], []
    out['proof1'], out['proof2'] = p1, p2
    json.dump(out, open(os.path.join(run_dir, f'drain-{mode}.json'), 'w'), indent=1, default=str)
    for x in p1: print('PROOF1', x)
    for x in p2: print('PROOF2', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: {mode}; proof1 findings {len(p1)}; proof2 findings {len(p2)}  ({time.time() - t:.0f}s)')
