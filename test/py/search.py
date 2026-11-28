"""The resuming block search (docs/TESTS.md, S-1 to S-6).

  python3 test/py/search.py <case> <run_dir>          the exchange wasm is XC_WASM, as for every harness
cases: found_pull found_leg absent_pull absent_leg partial archive shrink upgrade above all
Each case prints PASS or FAIL with its findings, and the last line is a RESULT line.

How an item reaches its search: the ledger applies the transfer and answers TemporarilyUnavailable (applyThenErr), or
does not apply it (errBusy from the first call), and answers errBusy to every repeat. The item stays unknown until its
dedupe window has passed (src WINDOW - MARGIN), and from then on the sweeper settles it from the blocks alone.
The ledger's tip reads (one range of length 0 at 0) count the item's searches: one per sweep that searches for it."""
import json, math, os, sys, time
from xc import *
import blockcheck as BC

Q96 = 2 ** 96
WINDOW_NS = 86_400_000_000_000 - 600_000_000_000   # src/Exchange.mo WINDOW - MARGIN
PER_SWEEP = 20_000                                    # src/Exchange.mo SEARCH_SWEEP
BEHIND = 61_000                                       # the matching block ends more than 60,000 blocks behind the tip
LP, U = who(990), who(991)


def setup():
    e = Env(2, [LP, U])
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    e.settle()
    return e, t0, t1, e.q(e.x, 'listPools')[0]['id']


def faults(e, tok, method, modes): e.call(GOV, tok, 'setFaults', (Text, method), (Vec(Mode), modes))
def tips(e, tok): return e.q(tok, 'searchTipReads')


def sweep(e, ticks=700):
    """one sweep: 6 s of time, then enough rounds for its 200 chunk calls (and archive callbacks) to finish"""
    e.p.advance_time(6 * 10 ** 9); e.run(ticks)


def newest_row(e):
    n = e.q(e.x, 'rowCount')
    return next(i for i in range(n - 1, -1, -1) if e.q(e.x, 'getRow', (Nat, i)))


def place(e, t0, t1, pid, kind, applied):
    """a swap whose pull (kind 'pull', token t0) or output leg (kind 'leg', token t1) is unknown to the exchange; the
    ledger applied it when `applied`. Returns (row, item reader, token, first block of the item or None)."""
    tok, method = (t0, 'icrc2_transfer_from') if kind == 'pull' else (t1, 'icrc1_transfer')
    first = {'applyThenErr': None} if applied else {'errBusy': None}
    faults(e, tok, method, [first] + [{'errBusy': None}] * 60)
    e.swap(U, t0, 10 ** 8, [pid], t1)
    rid = newest_row(e)
    for _ in range(3): sweep(e, 20)
    def forgotten():
        try: return e.q(e.x, 'getJournal')['forgotten']
        except Exception: return None    # a build without journal retention
    f0 = forgotten()
    def item():
        if kind == 'pull':
            ps = e.q(e.x, 'getPulls', (Nat, rid))
            if ps: return ps[0]
            # journal retention removes a row whose every pull ended failed, with its pulls, in the same message
            # (1); that is read as failed only when the row is gone and the count of
            # rows removed that way has grown since the row was placed
            if f0 is not None and not e.q(e.x, 'getRow', (Nat, rid)) and forgotten() == f0 + 1:
                return {'id': None, 'state': 'failed: removed with its row (it moved no money)'}
            raise AssertionError(f'row {rid}: no pull, and not removed as moving no money (forgotten {forgotten()}, before {f0})')
        return [g for g in e.q(e.x, 'getRow', (Nat, rid))[0]['legs'] if g['token'].to_str() == t1.to_str()][0]
    return rid, item, tok


def past_window(e, clear=None):
    """time past the item's dedupe window; `clear` (the ledger's faults off) runs after the clock moves, so no repeat
    is sent inside the window with the faults off"""
    e.p.advance_time(WINDOW_NS + 10 ** 9)
    if clear: clear()
    e.run(4)


def item_blocks(e, tok, kind, iid):
    _, by_memo = BC.reconcile(e)
    return by_memo.get((tok.to_str(), BC.PULL if kind == 'pull' else BC.PAY, iid), [])


def ends(st, kind, applied):
    if applied: return st.startswith('credited') if kind == 'pull' else st.startswith('paid')
    return st.startswith('failed') if kind == 'pull' else st.startswith('paid')   # a leg proven unsent is sent again


def case_main(kind, applied):
    """S-1 (applied) and S-2 (not applied), for a pull or a leg; S-6 is read at each sweep"""
    e, t0, t1, pid = setup()
    rid, item, tok = place(e, t0, t1, pid, kind, applied)
    g0 = item()
    iid = g0['id']
    tip_after = e.call(GOV, tok, 'fill', (Nat, BEHIND))
    r0 = tips(e, tok)
    past_window(e, lambda: faults(e, tok, 'icrc2_transfer_from' if kind == 'pull' else 'icrc1_transfer', []))
    bound = math.ceil(BEHIND / PER_SWEEP) + 1 + (0 if applied else 1)   # absent also proves the blocks below the item
    states, searching, p1, p2 = [], [], [], []
    for k in range(bound + 6):
        sweep(e)
        g = item(); w = e.q(e.x, 'openWork')
        states.append(g['state']); searching.append(w.get('searching'))
        done = ends(g['state'], kind, applied) or (not applied and kind == 'leg' and g['state'] in ('queued', 'sending'))
        want = 0 if done else 1
        if w.get('searching') != want: p1.append(f'sweep {k + 1}: openWork searching {w.get("searching")} with the item {g["state"]} (S-6)')
        if ends(g['state'], kind, applied): break
    e.settle()
    g = item()
    n_search = tips(e, tok) - r0
    out = {'case': f'{"found" if applied else "absent"}_{kind}', 'item': iid, 'tip_after_fill': tip_after, 'searches': n_search, 'bound': bound,
           'states': states, 'searching': searching, 'end': g['state']}
    if not ends(g['state'], kind, applied): p1.append(f'{kind} ends {g["state"]}')
    if n_search > bound: p1.append(f'{n_search} searches, more than the bound {bound}')
    blocks = item_blocks(e, tok, kind, iid)
    out['blocks_with_memo'] = len(blocks)
    want = 0 if (kind == 'pull' and not applied) else 1   # an absent pull ends failed with nothing moved
    if len(blocks) != want: p2.append(f'{len(blocks)} blocks with the {kind} memo, not {want}')
    found, _ = BC.reconcile(e); p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return out, p1, p2


def case_hostile(mode):
    """S-3: the matching block is where a hostile ledger leaves it out (part of a range, an archive that fails, a log
    that shrinks after the search began). The search must not answer absent while that lasts (the pull would be
    failed with its tokens on the ledger), and once the ledger answers in full it finds the block."""
    e, t0, t1, pid = setup()
    rid, item, tok = place(e, t0, t1, pid, 'pull', True)
    g0 = item()
    blk = item_blocks(e, tok, 'pull', g0['id'])[0]['i']
    e.call(GOV, tok, 'fill', (Nat, 30_000))
    past_window(e, lambda: faults(e, tok, 'icrc2_transfer_from', []))
    p1, p2, states = [], [], []
    if mode == 'partial': e.call(GOV, tok, 'setPartial', (Nat, blk + 1))      # leaves out blocks blk, 2 blk + 1, ...
    elif mode == 'archive': e.call(GOV, tok, 'setArchiveBelow', (Nat, blk + 1), (Bool, True))
    elif mode == 'shrink': sweep(e)                                             # the search begins honestly
    if mode == 'shrink': e.call(GOV, tok, 'setLogLie', (Nat, 5))
    for _ in range(6):
        sweep(e); st = item()['state']; states.append(st)
        if st.startswith('failed'): p1.append(f'{mode}: the pull failed while its block was not served ({states})'); break
        if st.startswith('credited'): p1.append(f'{mode}: credited while its block was not served ({states})'); break
    e.call(GOV, tok, 'setPartial', (Nat, 0)); e.call(GOV, tok, 'setLogLie', (Nat, 0))
    e.call(GOV, tok, 'setArchiveBelow', (Nat, blk + 1 if mode == 'archive' else 0), (Bool, False))   # an archive that answers again
    for _ in range(6):
        sweep(e); st = item()['state']; states.append(st)
        if st.startswith('credited') or st.startswith('failed'): break
    e.settle()
    g = item()
    out = {'case': mode, 'block': blk, 'states': states, 'end': g['state']}
    if not g['state'].startswith('credited'): p1.append(f'{mode}: ends {g["state"]}, not credited, after the ledger answered in full')
    blocks = item_blocks(e, tok, 'pull', g0['id'])
    if len(blocks) != 1: p2.append(f'{len(blocks)} blocks with the pull memo')
    found, _ = BC.reconcile(e); p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return out, p1, p2


def case_upgrade():
    """S-4: an upgrade in the middle of a search keeps its position. Proof 2: the searches over the whole case are no
    more than one search with no upgrade needs, plus the sweep the upgrade interrupts."""
    e, t0, t1, pid = setup()
    rid, item, tok = place(e, t0, t1, pid, 'pull', True)
    e.call(GOV, tok, 'fill', (Nat, BEHIND))
    r0 = tips(e, tok)
    past_window(e, lambda: faults(e, tok, 'icrc2_transfer_from', []))
    sweep(e)
    before = item()['state']
    e.stop_upgrade_start()
    states = []
    for _ in range(8):
        sweep(e); st = item()['state']; states.append(st)
        if st.startswith('credited'): break
    e.settle()
    n = tips(e, tok) - r0
    bound = math.ceil(BEHIND / PER_SWEEP) + 2
    out = {'case': 'upgrade', 'before_upgrade': before, 'states': states, 'searches': n, 'bound': bound, 'end': item()['state']}
    p1 = [] if item()['state'].startswith('credited') else [f'ends {item()["state"]} after the upgrade']
    p2 = [] if n <= bound else [f'{n} searches, more than {bound}: the search started over after the upgrade']
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return out, p1, p2


def case_above():
    """S-5: a transfer applied after the search began, above the tip it began from, is found. The ledger holds the
    pull's first call and applies it only once the search is under way (inside the 10 minutes before the window
    closes, when a real ledger still takes it)."""
    e, t0, t1, pid = setup()
    tok = t0
    e.call(GOV, tok, 'setGate', (Text, 'late'), (Bool, False))
    faults(e, tok, 'icrc2_transfer_from', [{'hold': 'late'}] + [{'errBusy': None}] * 60)
    # the entry's call is held at the ledger: submitted, then time moves until the bounded wait gives up and it replies
    m = e.submit(U, e.x, 'swap', (SwapArgs, e.swap_args(U, t0, 10 ** 8, [pid], t1)))
    for _ in range(400):
        if e.status(m) is not None: break
        e.p.advance_time(2 * 10 ** 9); e.run(1)
    rid = newest_row(e)
    item = lambda: e.q(e.x, 'getPulls', (Nat, rid))[0]
    for _ in range(3): sweep(e, 20)
    e.call(GOV, tok, 'fill', (Nat, 30_000))        # the search needs two sweeps to reach the bottom
    past_window(e)
    sweep(e)                                        # the search begins; the bottom is not reached yet
    s1 = item()['state']
    e.call(GOV, tok, 'setGate', (Text, 'late'), (Bool, True)); e.run(20)   # the held call applies now, above the tip
    states = []
    for _ in range(6):
        sweep(e); st = item()['state']; states.append(st)
        if st.startswith('credited') or st.startswith('failed'): break
    e.settle()
    g = item()
    out = {'case': 'above', 'after_first_search': s1, 'states': states, 'end': g['state']}
    p1 = [] if g['state'].startswith('credited') else [f'ends {g["state"]}: the transfer applied above the starting tip was not found']
    blocks = item_blocks(e, tok, 'pull', g['id'])
    p2 = [] if len(blocks) == 1 else [f'{len(blocks)} blocks with the pull memo']
    found, _ = BC.reconcile(e); p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return out, p1, p2


CASES = {'found_pull': lambda: case_main('pull', True), 'found_leg': lambda: case_main('leg', True),
         'absent_pull': lambda: case_main('pull', False), 'absent_leg': lambda: case_main('leg', False),
         'partial': lambda: case_hostile('partial'), 'archive': lambda: case_hostile('archive'),
         'shrink': lambda: case_hostile('shrink'), 'upgrade': case_upgrade, 'above': case_above}

if __name__ == '__main__':
    which, run_dir = sys.argv[1], sys.argv[2]
    os.makedirs(run_dir, exist_ok=True)
    names = list(CASES) if which == 'all' else which.split(',')
    t = time.time(); bad = 0; rec = []
    for n in names:
        try: out, p1, p2 = CASES[n]()
        except Exception as ex:
            import traceback; traceback.print_exc(); out, p1, p2 = {'case': n}, [f'exception: {ex!r}'[:300]], []
        out['proof1'], out['proof2'] = p1, p2; rec.append(out)
        ok = not p1 and not p2; bad += 0 if ok else 1
        print(('PASS ' if ok else 'FAIL ') + json.dumps(out, default=str)[:1500], flush=True)
    json.dump(rec, open(os.path.join(run_dir, 'search.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: block search, {len(names)} cases; failing {bad}  ({time.time() - t:.0f}s)')
