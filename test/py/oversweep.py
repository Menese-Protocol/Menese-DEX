"""G3 (docs/TESTS.md): overlapping sweeps.

  python3 test/py/oversweep.py <run_dir> [case ...]

A payout's attempt is kept open past the sweep lease (900 s): each block read of its search is answered 100 s after it
arrives (one gate per read in the fault ledger), so the search outlasts the lease.
  G3-1 the search after doubt; a timer sweep and runSweep start while the leg is #unknown in it
  G3-2 the same, then the resend is held (the leg #sending) while a timer sweep, runSweep and the owner's takeClaim run
  G3-3 the search once the dedupe window is closing (a leg refused for a day); a timer sweep and runSweep start while
       it runs, and the owner's takeClaim pays the leg as soon as the search sends it back to #queued
In each: one block with the leg's memo and the leg #paid at it; the token's in-flight count back to 0; no leg or pull
#sending; books equal ledger balances; never two of the leg's calls inside the ledger at once."""
import os, sys, json
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import xc
import blockcheck as BC

E = 10 ** 8
SEC = 10 ** 9
HOLD = 100          # seconds each block read is held after it arrives (the call timeout is 120 s)
GATES = 80          # reads held, in order of arrival
FILL = 2_000        # blocks above the leg's, so its search reads about 20 chunks
LEASE = 900
results = {}
for n in ('inside', 'max', 'breaker', 'reason', 'delisted', 'inFlight', 'state', 'why'):
    xc.NAMES[f'_{idl_hash(n)}'] = n


def check(name, ok, info):
    results[name] = {'pass': bool(ok), 'info': info}
    print(('PASS ' if ok else 'FAIL ') + name, info, flush=True)


def memo(i): return b'MX' + bytes([0x4C]) + i.to_bytes(8, 'big')
def fault(e, led, method, modes): e.call(GOV, led, 'setFaults', (Text, method), (Vec(Mode), modes))
def gate(e, led, g, on): e.call(GOV, led, 'setGate', (Text, g), (Bool, on))
def reads(e, led): return e.q(led, 'callCount', (Text, 'icrc3_get_blocks'))


def world(n):
    lp, tr = who(n), who(n + 1)
    e = Env(2, [lp, tr])
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 1000 * E, 1000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    t0, t1 = e.ledgers
    return e, lp, tr, pid, t0, t1


def leg_now(e, rid, lid): return [g for g in e.q(e.x, 'getRow', (Nat, rid))[0]['legs'] if g['id'] == lid][0]


def hold_reads(e, led):
    """every block read from now on waits at its own gate; returns the read count at this point"""
    for k in range(GATES): gate(e, led, f'b{k}', False)
    fault(e, led, 'icrc3_get_blocks', [{'hold': f'b{k}'} for k in range(GATES)])
    return reads(e, led)


def drive(e, led, base, until, hooks=(), max_s=6 * 3600):
    """answers each held read HOLD s after it arrived (arrivals seen to within 5 s), runs the hooks each step, and
    returns once until() holds; the arrival times are returned for the record"""
    arrived, opened = {}, set()
    end = e.now() + max_s * SEC
    while e.now() < end:
        c = reads(e, led) - base
        for k in range(min(c, GATES)):
            if k not in arrived: arrived[k] = e.now()
        for k in sorted(arrived):
            if k not in opened and arrived[k] + HOLD * SEC <= e.now():
                gate(e, led, f'b{k}', True); opened.add(k)
        for h in hooks: h(arrived)
        if until(): return arrived
        e.p.advance_time(5 * SEC); e.run(1)
    return arrived


def final(e, name, rid, lid, t1, info):
    e.settle(120, hold=False)
    m = memo(lid)
    bl = [b for b in BC.parse(e, t1) if b['memo'] == m]
    leg = leg_now(e, rid, lid)
    row = e.q(e.x, 'getRow', (Nat, rid))[0]
    sending = [g['id'] for g in row['legs'] if g['state'] == 'sending'] + [p['id'] for p in e.q(e.x, 'getPulls', (Nat, rid)) if p['state'] == 'sending']
    infl = e.q(e.x, 'tokenState', (Prin, t1.to_str()))[0]['inFlight']
    try: conc = e.q(t1, 'memoConcurrency', (Blob, list(m)))
    except Exception: conc = None
    found, _ = BC.reconcile(e)
    books = e.books_ok()
    ok = (len(bl) == 1 and leg['state'] == f'paid {bl[0]["i"]}' and infl == 0 and not sending and books and not found
          and conc is not None and conc <= 1)
    check(name, ok, f'{info}; blocks with the memo {[b["i"] for b in bl]}; leg {leg["state"]}; in flight {infl}; '
                    f'sending {sending}; most calls inside at once {conc}; findings {found[:3]}; books {books}')


def first_attempt_in_doubt(n, transfer_modes):
    e, lp, tr, pid, t0, t1 = world(n)
    fault(e, t1, 'icrc1_transfer', transfer_modes)
    r = e.swap(tr, t0, 2 * E, [pid], t1)
    lid = [g for g in r['ok']['legs'] if g['why'] == 'swap output'][0]['id']
    rid = r['ok']['row']
    e.call(GOV, t1, 'fill', (Nat, FILL))
    return e, tr, t1, rid, lid


def g3_search():
    e, tr, t1, rid, lid = first_attempt_in_doubt(100, [{'rejectBefore': None}])
    st0 = leg_now(e, rid, lid)['state']
    base = hold_reads(e, t1)
    rec = {}

    def second(arrived):
        if 'sweep' in rec or 0 not in arrived: return
        if e.now() > arrived[0] + (LEASE + 10) * SEC:
            rec['state'] = leg_now(e, rid, lid)['state']
            rec['reads_before'] = reads(e, t1) - base
            m = e.submit(GOV, e.x, 'runSweep')
            for _ in range(40):
                e.run(1)
                if e.status(m) is not None: break
            rec['sweep'] = str(e.status(m))[:60]
            rec['at_s'] = (e.now() - arrived[0]) // SEC

    arrived = drive(e, t1, base, lambda: leg_now(e, rid, lid)['state'].startswith('paid') and 'sweep' in rec, [second])
    rec['reads_after'] = reads(e, t1) - base
    ok_pre = rec.get('state') == 'unknown' and rec.get('reads_after', 0) > rec.get('reads_before', 0)
    span = (max(arrived.values()) - arrived[0]) // SEC if arrived else 0
    final(e, 'G3-1 sweeps overlap while the leg is in its search after doubt', rid, lid, t1,
          f'precondition {ok_pre} (leg {st0} after the first attempt; runSweep at {rec.get("at_s")} s into the search, leg '
          f'{rec.get("state")}, reads {rec.get("reads_before")} then {rec.get("reads_after")}); search span {span} s; runSweep {rec.get("sweep")}')
    if not ok_pre: results['G3-1 sweeps overlap while the leg is in its search after doubt']['pass'] = False


def g3_sending():
    e, tr, t1, rid, lid = first_attempt_in_doubt(102, [{'rejectBefore': None}, {'hold': 'h'}])
    gate(e, t1, 'h', False)
    base = hold_reads(e, t1)
    rec = {}

    def held(arrived):
        if 'claim' in rec: return
        st = leg_now(e, rid, lid)['state']
        if st != 'sending': return
        rec['sent_s'] = (e.now() - arrived[0]) // SEC if 0 in arrived else None
        ms = [e.submit(GOV, e.x, 'runSweep'),
              e.submit(tr, e.x, 'takeClaim', (Nat, lid), (Opt(Account), []))]
        e.p.advance_time(6 * SEC)   # a timer sweep as well
        for _ in range(30):
            e.run(1)
            if all(e.status(m) is not None for m in ms): break
        rec['state_during'] = leg_now(e, rid, lid)['state']
        rec['claim'] = str(e.status(ms[1]))[:120]
        rec['sweep'] = str(e.status(ms[0]))[:60]
        e.p.advance_time(30 * SEC); e.run(2)
        gate(e, t1, 'h', True)   # released inside the call's 120 s timeout

    arrived = drive(e, t1, base, lambda: 'claim' in rec and leg_now(e, rid, lid)['state'].startswith('paid'), [held])
    ok_pre = rec.get('sent_s') is not None and rec['sent_s'] > LEASE and rec.get('state_during') == 'sending'
    final(e, 'G3-2 sweeps and takeClaim while the resend is held', rid, lid, t1,
          f'precondition {ok_pre} (resend sent {rec.get("sent_s")} s into the search; leg {rec.get("state_during")} while the '
          f'second sweep, runSweep and takeClaim ran); takeClaim {rec.get("claim")}; runSweep {rec.get("sweep")}')
    if not ok_pre: results['G3-2 sweeps and takeClaim while the resend is held']['pass'] = False


def g3_window():
    e, lp, tr, pid, t0, t1 = world(104)
    fault(e, t1, 'icrc1_transfer', [{'errBusy': None}] * 600)
    t_swap = e.now()
    r = e.swap(tr, t0, 2 * E, [pid], t1)
    lid = [g for g in r['ok']['legs'] if g['why'] == 'swap output'][0]['id']
    rid = r['ok']['row']
    edge = t_swap + (86_400 - 600) * SEC
    while e.now() < edge - 1_800 * SEC:
        e.p.advance_time(1_800 * SEC); e.run(2)
    e.p.set_time(edge - 30 * SEC); e.run(2)
    st0 = leg_now(e, rid, lid)['state']
    e.call(GOV, t1, 'fill', (Nat, FILL))
    base = hold_reads(e, t1)
    e.p.advance_time(60 * SEC); e.run(2)        # the next sweep starts the window search
    fault(e, t1, 'icrc1_transfer', [])
    rec = {}

    def second(arrived):
        if 'sweep' in rec or 0 not in arrived: return
        if e.now() > arrived[0] + (LEASE + 10) * SEC:
            rec['state'] = leg_now(e, rid, lid)['state']
            m = e.submit(GOV, e.x, 'runSweep')
            for _ in range(40):
                e.run(1)
                if e.status(m) is not None: break
            rec['sweep'] = str(e.status(m))[:60]

    def claim(arrived):
        if 'claim' in rec: return
        if leg_now(e, rid, lid)['state'] == 'queued':
            rec['queued_s'] = (e.now() - arrived[0]) // SEC if 0 in arrived else None
            rec['claim_msg'] = e.submit(tr, e.x, 'takeClaim', (Nat, lid), (Opt(Account), []))
            rec['claim'] = 'sent'

    arrived = drive(e, t1, base, lambda: 'claim' in rec and leg_now(e, rid, lid)['state'].startswith('paid'), [second, claim])
    # the searches still running end before the books are read: every held read is answered
    for k in range(GATES): gate(e, t1, f'b{k}', True)
    e.p.advance_time(LEASE * SEC); e.run(10)
    if 'claim_msg' in rec: rec['claim'] = str(e.status(rec['claim_msg']))[:120]
    ok_pre = st0 == 'unknown' and rec.get('state') == 'unknown' and rec.get('claim') is not None
    final(e, 'G3-3 sweeps overlap in the search as the dedupe window closes', rid, lid, t1,
          f'precondition {ok_pre} (leg {st0} after a day of refusals; leg {rec.get("state")} at the second sweep; back to '
          f'queued {rec.get("queued_s")} s into the search); takeClaim {rec.get("claim")}; runSweep {rec.get("sweep")}')
    if not ok_pre: results['G3-3 sweeps overlap in the search as the dedupe window closes']['pass'] = False


CASES = {'search': g3_search, 'sending': g3_sending, 'window': g3_window}

if __name__ == '__main__':
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    for n in (sys.argv[2:] or list(CASES)):
        try: CASES[n]()
        except Exception as x:
            import traceback; traceback.print_exc()
            check(f'G3 {n}', False, f'harness exception: {str(x)[:300]}')
    json.dump(results, open(os.path.join(out, 'oversweep.json'), 'w'), indent=1, default=str)
    failing = [k for k, v in results.items() if not v['pass']]
    print(f'RESULT {"PASS" if not failing else "FAIL"}: {len(results)} cases; failing {len(failing)}', flush=True)
