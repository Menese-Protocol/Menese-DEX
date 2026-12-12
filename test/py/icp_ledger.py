"""A2-2 to A2-4: the exchange against DFINITY's ICP ledger (docs/TESTS.md).

  python3 test/py/icp_ledger.py <run_dir> [cases]      the exchange wasm is XC_WASM, as for every harness
The ledger is test/py/icpx.py's: the release ryjl3 runs, at ryjl3's id on an NNS subnet, so every call to it crosses
subnets.

An unknown result is made without changing the ledger. The call's bounded wait (callTimeoutSec) is let run out
while the call is on its way:
- found: the ledger has applied the call (its chain holds the item's block) and the reply has not come back;
- absent: the call has been sent and the ledger has not run it.
Either way the exchange keeps the item unknown, with doubt. Time then passes the item's dedupe window (WINDOW -
MARGIN) before any repeat, so the item is settled from the blocks alone (the resuming search).

cases:
  swap          criterion 2: ICP is listed (validator and target), a pool T0/ICP is opened, a swap each way; every
                pull credited and every payout paid, matched in the ICP blocks
  archive       criterion 3: the ledger archives early (threshold 20, 10 a time); a pull's reply is lost, filler
                blocks move its block into an archive, and the repeat's Duplicate is checked there
  archive_down  criterion 3: the same, with the archive canister stopped. The pull is neither credited nor failed in
                6 sweeps; once the archive is started again it is credited
  found_pull, absent_pull, found_leg, absent_leg, upgrade     criterion 4: S-1, S-2, S-4 and S-6 on ICP form, with
                61,000 filler transfers on top. The released ledger counts no tip reads, so searches are counted
                as the sweeps from the window's end to the item's end
  above         criterion 4: S-5 on ICP form (case_above says how the late block is made)
S-3's archive mode on ICP form is archive_down. Its partial and shrink modes need a ledger that leaves blocks out of
an answer or shortens its log, which the released wasm does not do (docs/TESTS.md, A2-4)
A case whose unknown result could not be made (the platform ran the call before the clock moved, or never) fails as
"not made", after 5 tries."""
import json, math, os, sys, time
from icpx import *
import blockcheck as BC

Q96 = 2 ** 96
WINDOW_NS = 86_400_000_000_000 - 600_000_000_000
PER_SWEEP = 20_000
BEHIND = int(os.environ.get('ICP_BEHIND', '61000'))
LP, U, F1, F2 = who(1801), who(1802), who(1803), who(1804)
ValidateOut = Var({'Ok': Text, 'Err': Text})


def setup(archive=None):
    e = IcpEnv([LP, U, F1, F2], archive=archive)
    t0 = next(l for l in e.ledgers if l != e.icp)
    r = e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    assert 'ok' in r, r
    e.settle()
    return e, t0, e.icp, e.q(e.x, 'listPools')[0]['id']


def sweep(e, ticks=700):
    """One sweep that works the item: 6 s, or the time to the exchange's next try of a pull or payout when that is later
    (a module with per-item next tries searches at each try of the item; the bounds below count those searches)."""
    e.p.advance_time(max(6 * 10 ** 9, e.settle_step(False))); e.run(ticks)


def newest_row(e):
    n = e.q(e.x, 'rowCount')
    return next(i for i in range(n - 1, -1, -1) if e.q(e.x, 'getRow', (Nat, i)))


def memo_on_chain(e, tok, kind, iid):
    want = b'MX' + bytes([BC.PULL if kind == 'pull' else BC.PAY]) + iid.to_bytes(8, 'big')
    return [b for b in BC.parse(e, tok) if b['memo'] == want]


def unknown_item(e, t0, icp, pid, kind, want_applied, while_stopped=None, resume_ns=0, start_ok=('unknown',), tries=5):
    """a swap whose ICP pull (kind 'pull': ICP in) or ICP payout (kind 'leg': ICP out) ends unknown to the exchange.
    while_stopped(e, item_id) runs while the exchange is stopped (the filler) and returns (info, undo); then the
    clock moves by resume_ns and the exchange is started again, and the item's state is read. A stopped canister
    answers no query, so this is the first point at which the state can be read: a state outside start_ok means the
    ledger's reply came back before the wait ran out, and the try is not made (undo(e) runs, and the next try begins).
    Returns (row, item reader, notes), or (None, None, notes). Sets e.unknown_id, e.stopped_info and e.start_state."""
    timeout = e.q(e.x, 'getSettings')['callTimeoutSec'] * 10 ** 9
    notes = []

    def forgotten():
        try: return e.q(e.x, 'getJournal')['forgotten']
        except Exception: return None    # a build without journal retention
    f0 = [forgotten()]   # taken again at each try's start

    def read(rid):
        if kind == 'pull':
            ps = e.q(e.x, 'getPulls', (Nat, rid))
            if ps: return ps[0]
            # journal retention removes a row whose every pull ended failed, with its pulls, in the same message
            # (1). That is read as failed only when the row is gone and the count of rows
            # removed that way has grown by one since the item was made, as in test/py/search.py
            if f0[0] is not None and not e.q(e.x, 'getRow', (Nat, rid)) and forgotten() == f0[0] + 1:
                return {'id': None, 'state': 'failed: removed with its row (it moved no money)'}
            return None
        ls = [g for g in e.q(e.x, 'getRow', (Nat, rid))[0]['legs'] if g['token'].to_str() == icp.to_str()]
        return ls[0] if ls else None

    for k in range(tries):
        f0[0] = forgotten()
        before = e.q(e.x, 'rowCount')
        tin, tout = (icp, t0) if kind == 'pull' else (t0, icp)
        msg = e.submit(U, e.x, 'swap', (SwapArgs, e.swap_args(U, tin, 10 ** 8, [pid], tout)))
        got = None
        for step in range(400):
            e.run(1)
            if e.q(e.x, 'rowCount') == before: continue
            rid = newest_row(e)
            it = read(rid)
            if it is None: continue
            if it['state'] != 'sending':
                if it['state'] in ('queued',): continue
                notes.append(f'try {k}: {kind} went {it["state"]} at step {step} before the clock could move'); break
            on = bool(memo_on_chain(e, icp, kind, it['id']))
            if on == want_applied:
                # found: the block is on the chain and the reply has not come back, so the bounded wait is let run
                # out. Absent: the call is sent and not yet run. An inducted request still runs once its deadline
                # has passed, so the clock is moved past the ledger's transaction window as well (24 h, plus 60 s of
                # permitted drift, from the item's created_at_time). The ledger then refuses the call as too old and
                # writes no block, and the reply comes after the wait has run out.
                # The exchange is stopped first. A stopping canister still takes its replies (the timed-out call
                # resolves the item), but it runs no timer, so no sweep repeats the call inside the window (the
                # ledger would answer Duplicate, and no search would run) and no search begins before the filler is
                # on the chain.
                # The clock moves first and the stop is submitted after: an ingress message expires 5 minutes after
                # the time it is submitted at, so a stop submitted before a move of 24 h expires unprocessed. No round
                # runs between the two, so the stop is inducted in the first round at the new time, before any timer.
                e.p.advance_time(timeout + 10 ** 9 if want_applied else 86_400 * 10 ** 9 + 120 * 10 ** 9)
                stop = e.mgmt_submit('stop_canister', e.x)
                for _ in range(200):
                    e.run(1)
                    if e.status(stop) is not None: break
                stopped = e.status(stop) is not None
                applied = bool(memo_on_chain(e, icp, kind, it['id']))
                if not (stopped and applied == want_applied):
                    notes.append(f'try {k}: after the clock moved, stopped {stopped}, applied {applied}')
                    resume(e, 0); break
                info, undo = while_stopped(e, it['id']) if while_stopped else ({}, None)
                resume(e, resume_ns)
                st = read(rid)['state']
                if st in start_ok:
                    got = rid; e.unknown_id = it['id']; e.stopped_info = info; e.start_state = st; break
                notes.append(f'try {k}: the {kind} was {st} once the exchange started again: its reply came back before the wait ran out')
                if undo: undo(e)
                break
            if on and not want_applied: notes.append(f'try {k}: the ledger ran the call before the clock could move'); break
        e.status(msg)
        if got is not None:
            return got, (lambda rid=got: read(rid)), notes
        e.p.advance_time(timeout + 10 ** 9); e.settle()
    return None, None, notes


def resume(e, advance_ns):
    """after unknown_item: the clock moves by advance_ns, then the exchange is started again"""
    if advance_ns: e.p.advance_time(advance_ns)
    m = e.mgmt_submit('start_canister', e.x)
    for _ in range(100):
        e.run(1)
        if e.status(m) is not None: break


def ctl(e, method, cid):
    """stop_canister or start_canister on cid, waited for"""
    m = e.mgmt_submit(method, cid)
    for _ in range(100):
        e.run(1)
        if e.status(m) is not None: break
    return e.status(m)


def end(e, p2):
    found, _ = BC.reconcile(e); p2 += found
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')


def ends(st, kind, applied):
    if applied: return st.startswith('credited') if kind == 'pull' else st.startswith('paid')
    return st.startswith('failed') if kind == 'pull' else st.startswith('paid')


def case_swap():
    e, t0, icp, pid = setup()
    p1, p2 = [], []
    v = e.call(GOV, e.x, 'validate_dao_list_token', (ListArg, {'ledger': icp.to_str(), 'minPosition': 0, 'delist': False}))
    out = {'case': 'swap', 'validate': v, 'token': e.q(e.x, 'tokenState', (Prin, icp.to_str()))}
    if 'Ok' not in v or "the ICP ledger's query_blocks" not in v['Ok']: p1.append(f'the validator: {v}')
    if not out['token']: p1.append('ICP is not listed')
    a = e.swap(U, t0, 10 ** 9, [pid], icp); e.settle()
    b = e.swap(U, icp, 10 ** 9, [pid], t0); e.settle()
    out['swaps'] = [str(a)[:160], str(b)[:160]]
    for r in (a, b):
        if 'ok' not in r: p1.append(f'swap refused: {str(r)[:160]}'); continue
        row = e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0]
        for p in e.q(e.x, 'getPulls', (Nat, r['ok']['row'])):
            if not p['state'].startswith('credited'): p1.append(f'pull {p["id"]} {p["state"]}')
        for g in row['legs']:
            if not g['state'].startswith('paid'): p1.append(f'leg {g["id"]} {g["state"]}')
    icp_items = sum(1 for b in BC.parse(e, icp) if b['memo'] and b['memo'][:2] == b'MX')
    out['icp_blocks_by_exchange'] = icp_items
    if icp_items < 3: p1.append(f'{icp_items} exchange blocks on the ICP ledger, expected the add\'s pull, a payout and a pull')
    end(e, p2)
    return out, p1, p2


def start_sweep(e, ticks=700):
    """the sweep the exchange's start fires: the clock is past the sweep timer's due time, so its first round after the
    start runs a sweep, counted here as the first"""
    e.run(ticks)


def case_archive(down=False):
    e, t0, icp, pid = setup(archive=(20, 10))
    p1, p2 = [], []

    def while_stopped(e, iid):
        # The ledger archives once its local blocks pass 20, 10 at a time, and it starts no new archiving while one
        # is in flight, so filler that lands in one round moves only the oldest 10. Filler goes in batches of 10,
        # with rounds between, until the pull's block has left the local chain (at most 300 blocks).
        blk = memo_on_chain(e, icp, 'pull', iid)
        filled = 0
        while filled < 300:
            e.filler(F1, F2, 10); filled += 10
            e.run(20)
            local = e.q(icp, 'query_blocks', (BC.IcpArgs, {'start': blk[0]['i'] if blk else 0, 'length': 1}))
            if not local['blocks']: break
        arch = e.q(icp, 'archives')['archives']
        info = {'filler_blocks': filled, 'archives': [a['canister_id'].to_str() for a in arch], 'block': blk[0]['i'] if blk else None,
                'local_blocks': len(local['blocks'])}
        undo = None
        if down and arch:
            # stopped while the exchange is: the start's sweep must not reach the archive before it is down
            ac = arch[0]['canister_id']
            info['archive_stop'] = str(ctl(e, 'stop_canister', ac))[:80]

            def undo(e, ac=ac): ctl(e, 'start_canister', ac)
        return info, undo

    rid, item, notes = unknown_item(e, t0, icp, pid, 'pull', True, while_stopped=while_stopped, resume_ns=0,
                                    start_ok=('unknown', 'sending'))
    out = {'case': 'archive_down' if down else 'archive', 'notes': notes}
    if rid is None: p1.append(f'not made: {notes}'); return out, p1, p2
    pid_ = e.unknown_id
    out.update(e.stopped_info); out['start_state'] = e.start_state
    if not out['archives'] or out['local_blocks']:
        p1.append(f'the pull\'s block is not in an archive (archives {len(out["archives"])}, local {out["local_blocks"]})')
    # started again inside the window: its sweeps repeat the call, and the ledger answers Duplicate of the archived block
    states = []
    if down and out['archives']:
        seen = []
        for k in range(6):
            (start_sweep if k == 0 else sweep)(e); seen.append(item()['state'])
        out['while_down'] = seen
        if any(s.startswith('credited') or s.startswith('failed') for s in seen): p1.append(f'with the archive stopped the pull settled: {seen}')
        ctl(e, 'start_canister', Principal.from_str(out['archives'][0]))
        # past the window too, so the search over the archived range runs as well
        e.p.advance_time(WINDOW_NS + 10 ** 9); e.run(4)
        for _ in range(6):
            sweep(e); states.append(item()['state'])
            if states[-1].startswith('credited'): break
    else:
        for k in range(6):
            (start_sweep if k == 0 else sweep)(e); states.append(item()['state'])
            if states[-1].startswith('credited'): break
    out['after'] = states
    if not states or not states[-1].startswith('credited'): p1.append(f'not credited within 6 sweeps: {states}')
    e.settle()
    if len(memo_on_chain(e, icp, 'pull', pid_)) != 1: p2.append('the pull\'s memo is not on exactly one block')
    end(e, p2)
    return out, p1, p2


def case_main(kind, applied, upgrade=False):
    e, t0, icp, pid = setup()
    p1, p2 = [], []
    # the filler goes on while the exchange is stopped; it is started past its window (absent is past it already),
    # so its first sweep begins the search
    rid, item, notes = unknown_item(e, t0, icp, pid, kind, applied, while_stopped=lambda e, iid: ({'tip': e.filler(F1, F2, BEHIND)}, None),
                                    resume_ns=WINDOW_NS + 10 ** 9 if applied else 0)
    name = 'upgrade' if upgrade else f'{"found" if applied else "absent"}_{kind}'
    out = {'case': name, 'notes': notes}
    if rid is None: p1.append(f'not made: {notes}'); return out, p1, p2
    iid = e.unknown_id; tip = e.stopped_info['tip']; out['start_state'] = e.start_state
    bound = math.ceil(BEHIND / PER_SWEEP) + (1 if applied else 2)
    least = math.ceil(BEHIND / PER_SWEEP)     # sweeps a search needs to pass the BEHIND filler blocks above the item
    states, searching = [], []
    for k in range(bound + 4):
        (start_sweep if k == 0 else sweep)(e)
        st = item()['state']; states.append(st)
        w = e.q(e.x, 'openWork'); searching.append(w.get('searching'))
        if upgrade and k == 1:
            e.stop_upgrade_start()
        if ends(st, kind, applied): break
    out.update({'tip': tip, 'states': states, 'searching': searching, 'sweeps': len(states), 'bound': bound + (1 if upgrade else 0), 'least': least})
    if not ends(states[-1], kind, applied): p1.append(f'not settled within {len(states)} sweeps: {states[-3:]}')
    elif len(states) > bound + (1 if upgrade else 0): p1.append(f'settled after {len(states)} sweeps, above the bound {bound}')
    elif len(states) < least: p1.append(f'settled after {len(states)} sweeps, fewer than the {least} a search needs to reach the item: it was not found by the search')
    if not applied and kind == 'pull' and not (states[-1].startswith('failed: not applied within the dedupe window')
                                               or states[-1] == 'failed: removed with its row (it moved no money)'):
        p1.append(f'pull ended {states[-1]}')
    # S-6: searching is 1 while the search runs and 0 once the item has settled
    if searching and searching[-1] not in (0, None): p2.append(f'openWork.searching is {searching[-1]} after the item settled')
    if len(searching) > 1 and max(x or 0 for x in searching[:-1]) < 1: p2.append(f'openWork.searching never showed the search: {searching}')
    e.settle()
    n = len(memo_on_chain(e, icp, kind, iid))
    want = 0 if (kind == 'pull' and not applied) else 1
    if n != want: p2.append(f'{n} blocks with the item\'s memo, expected {want}')
    end(e, p2)
    return out, p1, p2


def case_above():
    """S-5 on ICP form, under strict matching. The released
    ledger cannot hold a call back and then apply it (a call either runs within rounds or expires before it runs), so
    the item is made absent (its call expired unrun), and once its search has begun, the user sends a transfer that
    looks like the pull: from the user to the exchange, the pull's amount and memo, above the tip the search began
    from. A pull is only ever the exchange's own transfer_from, so this transfer is never taken for it: the pull ends
    failed ("moved no money"), the books do not move, the ledger holds exactly the transfer above the books, and the
    ledger audit records it as a surplus and stops nothing (governance can return it). The 30,000 filler blocks go on
    while the exchange is stopped; it is started past both windows, and its first sweep (20,000 blocks) begins the
    search without ending it."""
    e, t0, icp, pid = setup()
    p1, p2 = [], []
    rid, item, notes = unknown_item(e, t0, icp, pid, 'pull', False, while_stopped=lambda e, iid: ({'tip': e.filler(F1, F2, 30_000)}, None))
    out = {'case': 'above', 'notes': notes}
    if rid is None: p1.append(f'not made: {notes}'); return out, p1, p2
    tip = e.stopped_info['tip']; out['start_state'] = e.start_state
    start_sweep(e)
    g = item()
    s1 = g['state']
    memo = b'MX' + bytes([BC.PULL]) + g['id'].to_bytes(8, 'big')
    r = e.call(U, icp, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(e.x), 'amount': g['amount'], 'fee': [], 'memo': [list(memo)], 'created_at_time': []}))
    states = []
    for _ in range(6):
        sweep(e); st = item()['state']; states.append(st)
        if st.startswith('credited') or st.startswith('failed'): break
    out.update({'tip_before': tip, 'after_first_search': s1, 'late_transfer': str(r)[:80], 'states': states})
    if 'Ok' not in r: p1.append(f'the late transfer was refused: {r}')
    elif s1.startswith('credited') or s1.startswith('failed'): p1.append(f'the search ended in its first sweep ({s1}), before the transfer')
    elif not states[-1].startswith('failed'): p1.append(f'ends {states[-1]}: a transfer the user sends is never the pull (strict matching), so the pull must end failed')
    e.settle()
    if len(memo_on_chain(e, icp, 'pull', g['id'])) != 1: p2.append('the pull\'s memo is not on exactly one block')
    # proof 2, the ledger's own blocks: the one block with the pull's memo is the user's transfer, which the exchange
    # never sent; every other block matches, and the books match the ledger for every token but ICP, where the ledger
    # holds exactly the user's transfer above the books
    itxt = icp.to_str() if hasattr(icp, 'to_str') else str(icp)
    own = f'unknown exchange memo on the ledger: kind {hex(BC.PULL)} id {g["id"]}'
    found, _ = BC.reconcile(e)
    if own not in found: p2.append(f'the user\'s transfer is not seen on the ledger as a block the exchange did not send: {found[:3]}')
    surplus = f'token {itxt[:5]}: books '
    for f in found:
        if f == own: continue
        if f.startswith(surplus) and ' != balance from blocks ' in f:
            bk, bl = (int(x) for x in f[len(surplus):].split(' != balance from blocks '))
            if bl - bk == g['amount']: continue  # exactly the user's transfer, which the exchange never books
        p2.append(f)
    for tok, (led, total, *_rest) in e.books_check().items():
        want = g['amount'] if tok == itxt else 0
        if led - total != want: p2.append(f'{tok}: ledger {led} - books {total} = {led - total}, expected {want}')
    # proof 1, the exchange's own view: the audit records the surplus and stops nothing
    e.p.advance_time(2 * 3600 * 10 ** 9); sweep(e); sweep(e)
    la = e.q(e.x, 'ledgerAudits')
    verdict = next((a['verdict'] for t, a in la['audits'] if (t.to_str() if hasattr(t, 'to_str') else str(t)) == itxt), None)
    out.update({'audit_verdict': verdict, 'payouts_stopped': [str(x) for x in la['payoutsStopped']]})
    if verdict != f'surplus {g["amount"]}': p1.append(f'audit verdict for ICP {verdict!r}, expected surplus {g["amount"]}')
    if la['payoutsStopped']: p1.append(f'the audit stopped payouts: {la["payoutsStopped"]}')
    return out, p1, p2


CASES = {'above': case_above, 'swap': case_swap, 'archive': case_archive, 'archive_down': lambda: case_archive(True),
         'found_pull': lambda: case_main('pull', True), 'absent_pull': lambda: case_main('pull', False),
         'found_leg': lambda: case_main('leg', True), 'absent_leg': lambda: case_main('leg', False),
         'upgrade': lambda: case_main('pull', True, upgrade=True)}

if __name__ == '__main__':
    run_dir = sys.argv[1]; names = sys.argv[2].split(',') if len(sys.argv) > 2 else list(CASES)
    os.makedirs(run_dir, exist_ok=True)
    t = time.time(); bad = 0; rec = []
    for n in names:
        try: out, p1, p2 = CASES[n]()
        except Exception as ex:
            import traceback; traceback.print_exc(); out, p1, p2 = {'case': n}, [f'exception: {ex!r}'[:300]], []
        out['proof1'], out['proof2'] = p1, p2; rec.append(out)
        ok = not p1 and not p2; bad += 0 if ok else 1
        print(('PASS ' if ok else 'FAIL ') + json.dumps(out, default=str)[:1500], flush=True)
        json.dump(rec, open(os.path.join(run_dir, 'icp_ledger.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: the ICP ledger, {len(names)} cases; failing {bad}  ({time.time() - t:.0f}s)')
