"""The compacted-row index (B2; acceptance R1 and R3).

  python3 test/py/rangeidx.py <run_dir> same <old.wasm> <new.wasm>      R1: one workload on each build, every getRow equal
  python3 test/py/rangeidx.py <run_dir> upgrade <old.wasm> <new.wasm>   R3: the old build, upgraded mid-way to the new
  python3 test/py/rangeidx.py <run_dir> cost <old.wasm> <new.wasm>      R1: getRow's instructions at 1x and 10x the passes

The workload: one pool; over simulated days, small swaps (instant, finished at once), large swaps (they join rounds
and carry, so they finish and are compacted after their neighbours, which breaks the chain order) and adds.
Retention is one day. The clock then passes the retention and sweeps run until compaction stops.
The index's expected size is computed here from the answers alone: compacted rows in chain order, a row extending the
last segment when its id is above the segment's last id and its chain position follows, a lower id counted as a late
row, anything else starting a segment. getJournal's batches field must equal segments + late rows.
getRow's cost is read from the exchange's cycles when a canister calls it (test/canisters/Caller.mo; an ingress call
to a query is refused by inspect), converted at the calibrated price, less the same call on a live row."""
import os, sys, json, random, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
from load11 import calibrate

E8 = 10 ** 8
NEVER = 2 ** 40


def world(wasm):
    users = [who(950 + i) for i in range(8)]
    e = Env(2, users, exchange_wasm=wasm)
    lp = users[0]
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10 ** 13, 10 ** 13)
    e.set_settings(retentionSec=86_400); e.large_orders(10, 10)
    pid = e.q(e.x, 'listPools')[0]['id']
    return e, users, pid


HOLDS = (200, 450, 700, 950)   # ops before which the next two payouts are held at the fault ledger's gate


def hold_payouts(e):
    for l in e.ledgers:
        e.call(GOV, l, 'setGate', (Text, 'g'), (Bool, False))
        e.call(GOV, l, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'hold': 'g'}, {'hold': 'g'}]))


def release_payouts(e):
    for l in e.ledgers: e.call(GOV, l, 'setGate', (Text, 'g'), (Bool, True))


def workload(e, users, pid, rng, n, holds=()):
    """n operations; before each op index in holds, the next two payouts are held, so their rows are still
    unfinished when the compaction scan passes them (held rows, compacted out of id order once released)"""
    t0, t1 = e.ledgers
    for k in range(n):
        if k in holds: hold_payouts(e)
        e.p.advance_time(rng.randint(60, 120) * 10 ** 9); e.run(1)
        u = users[1 + rng.randrange(len(users) - 1)]
        x = rng.random()
        z = rng.random() < 0.5
        tin, tout = (t0, t1) if z else (t1, t0)
        try:
            if x < 0.70: e.swap(u, tin, rng.randint(10 ** 6, 10 ** 9), [pid], tout)
            elif x < 0.88: e.swap(u, tin, rng.randint(2 * 10 ** 11, 6 * 10 ** 11), [pid], tout)   # a large order: a round
            else:
                lo = rng.randrange(-60, 0) * 60; hi = rng.randrange(1, 61) * 60
                e.add(u, pid, lo, hi, 10 ** 8, 10 ** 8)
        except Exception as ex:
            print('  op', k, type(ex).__name__, str(ex)[:120], flush=True)
        if k in holds:
            # the held payouts' bounded waits (callTimeoutSec, 120 s) time out here, before the next op, so the ids
            # their timeout path takes come at the same point of the op sequence on every build
            for _ in range(5):
                e.p.advance_time(60 * 10 ** 9); e.run(20)


def settle_past_retention(e, days=1.3, step=400):
    for _ in range(int(days * 86_400 / step)):
        e.p.advance_time(step * 10 ** 9); e.run(2)


def settle_with_held(e):
    """past the retention with the held payouts still held (the scan passes their rows), then released and past
    the retention again (the held rows are compacted, after rows with higher ids)"""
    settle_past_retention(e)
    release_payouts(e)
    settle_past_retention(e)


def answers(e):
    n = e.q(e.x, 'rowCount')
    out = {}
    for i in list(range(n + 4)) + [NEVER]:
        r = e.q(e.x, 'getRow', (Nat, i))
        out[i] = json.dumps(r, default=str, sort_keys=True)
    return out


def compacted_pairs(ans):
    pairs = []
    for i, a in ans.items():
        r = json.loads(a)
        if r and isinstance(r, list) and r[0].get('compacted'):
            pairs.append((i, r[0]['compacted'][0]['chainIndex']))
    return pairs


def expected_index(pairs):
    """(segments, late rows) by the index's rule, from (id, chain index) pairs"""
    segs, late = [], 0
    for i, c in sorted(pairs, key=lambda x: x[1]):
        if segs and i <= segs[-1]['hi']: late += 1
        elif segs and c == segs[-1]['first'] + segs[-1]['n']: segs[-1]['hi'] = i; segs[-1]['n'] += 1
        else: segs.append({'lo': i, 'hi': i, 'first': c, 'n': 1})
    return len(segs), late


def journal(e):
    j = e.q(e.x, 'getJournal')
    return {k: j[k] for k in ('rows', 'compacted', 'batches', 'held', 'forgotten')}


def same(run_dir, old, new, seed=20261201, n=1500):
    res, found = {}, []
    ans = {}
    for name, w in (('old', old), ('new', new)):
        t = time.time()
        e, users, pid = world(w)
        workload(e, users, pid, random.Random(seed), n, HOLDS)
        settle_with_held(e)
        ans[name] = answers(e)
        res[name] = {'journal': journal(e), 'seconds': round(time.time() - t)}
        if name == 'new':
            pairs = compacted_pairs(ans[name])
            sg, lt = expected_index(pairs)
            res['expected segments'] = sg; res['expected late rows'] = lt; res['compacted rows read'] = len(pairs)
        print(name, res[name], flush=True)
    diff = [i for i in ans['old'] if ans['old'][i] != ans['new'].get(i)]
    res['ids that answer differently'] = diff[:20]; res['ids compared'] = len(ans['old'])
    res['answers that differ (old, new)'] = {i: (ans['old'][i], ans['new'].get(i)) for i in diff[:20]}
    json.dump(ans, open(os.path.join(run_dir, 'rangeidx-same-answers.json'), 'w'))
    jo, jn = res['old']['journal'], res['new']['journal']
    res['index entries (segments + late rows)'] = jn['batches']; res['old batches (compaction passes)'] = jo['batches']
    res['lines'] = {'every id answers the same': not diff,
                    'index entries == expected segments + late rows': jn['batches'] == res['expected segments'] + res['expected late rows'],
                    'index entries below the old batch count': jn['batches'] < jo['batches'],
                    'not vacuous: >= 20 passes, >= 5 late rows, >= 1,000 compacted': jo['batches'] >= 20 and res['expected late rows'] >= 5 and jn['compacted'] >= 1000}
    res['pass'] = all(res['lines'].values())
    json.dump(res, open(os.path.join(run_dir, 'rangeidx-same.json'), 'w'), indent=1, default=str)
    print(json.dumps({k: v for k, v in res.items()}, default=str)[:2000])


def upgrade_to(e, wasm):
    m = e.mgmt_submit('stop_canister', e.x)
    for _ in range(400):
        if e.status(m) is not None: break
        e.p.advance_time(10 ** 6); e.run(1)
    st = e.status(m)
    assert st is not None and not (isinstance(st, dict) and 'reject' in st), f'stop: {st}'
    e.pic.upgrade(e.x, wasm, enc((Rec({'governance': Prin}), {'governance': GOV.to_str()})))
    m2 = e.mgmt_submit('start_canister', e.x)
    for _ in range(40):
        if e.status(m2) is not None: break
        e.run(1)


def upgrade(run_dir, old, new, seed=20261201, n1=1200, n2=400):
    res = {}
    e, users, pid = world(old)
    rng = random.Random(seed)
    workload(e, users, pid, rng, n1, HOLDS)
    settle_with_held(e)
    before = answers(e); jb = journal(e)
    upgrade_to(e, new)
    after = answers(e); ja = journal(e)
    pairs = compacted_pairs(after)
    sg, lt = expected_index(pairs)
    diff = [i for i in before if before[i] != after.get(i)]
    workload(e, users, pid, rng, n2)
    settle_past_retention(e)
    after_more = answers(e); jl = journal(e)
    old_ids = [i for i in before]
    changed_old = [i for i in old_ids if json.loads(before[i]) and json.loads(before[i])[0].get('compacted') and before[i] != after_more.get(i)]
    new_chain = sorted(json.loads(after_more[i])[0]['compacted'][0]['chainIndex'] for i in after_more
                       if json.loads(after_more[i]) and json.loads(after_more[i])[0].get('compacted') and not (json.loads(before.get(i, 'null') or 'null') or [{}])[0].get('compacted'))
    res.update({'journal before': jb, 'journal after the upgrade': ja, 'journal after more compaction': jl,
                'ids that answer differently across the upgrade': diff[:20], 'ids compared': len(before),
                'expected segments after the upgrade': sg, 'expected late rows after the upgrade': lt, 'compacted rows after the upgrade': len(pairs),
                'old compacted rows changed by more compaction': changed_old[:20],
                'new compactions': len(new_chain), 'first new chain index': new_chain[0] if new_chain else None})
    res['lines'] = {'every id answers the same across the upgrade': not diff,
                    'index entries == expected segments + late rows after the upgrade': ja['batches'] == sg + lt,
                    'old compacted rows unchanged after more compaction': not changed_old,
                    'the chain continues (first new index == compacted before)': bool(new_chain) and new_chain[0] == ja['compacted'],
                    'not vacuous: >= 20 passes before, >= 5 late rows, >= 1,000 compacted': jb['batches'] >= 20 and lt >= 5 and jb['compacted'] >= 1000}
    res['pass'] = all(res['lines'].values())
    json.dump(res, open(os.path.join(run_dir, 'rangeidx-upgrade.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, default=str)[:2000])


def row_cost(e, caller, price, who_, id, reps=3):
    """instructions of getRow(id) called by a canister: the least of reps calls"""
    out = []
    for _ in range(reps):
        c0 = e.p.get_cycles_balance(e.x)
        e.call(who_, caller, 'forward', (Prin, e.x.to_str()), (Text, 'getRow'), (Blob, enc((Nat, id))))
        out.append((c0 - e.p.get_cycles_balance(e.x)) / price)
    return min(out)


def measure(e, caller, price, who_, ans):
    pairs = compacted_pairs(ans)
    last = max(pairs, key=lambda x: x[1])[0]    # the row compacted last: the old build reads every batch before it
    # a live row for the baseline: a small swap now, younger than the retention, so it is read from rows directly
    t0, t1 = e.ledgers
    pid = e.q(e.x, 'listPools')[0]['id']
    r = e.swap(who_, t0, 10 ** 6, [pid], t1)
    assert 'ok' in r, r
    base = row_cost(e, caller, price, who_, r['ok']['row'])
    return {'passes': journal(e)['batches'], 'compacted': len(pairs), 'row measured': last,
            'getRow on it (instructions)': round(row_cost(e, caller, price, who_, last)), 'getRow on a live row': round(base),
            'index part': round(row_cost(e, caller, price, who_, last) - base)}


def cost(run_dir, old, new, seed=20261201, n1=150, n2=1500):
    res = {}
    for name, w in (('old', old), ('new', new)):
        e, users, pid = world(w)
        price, _ = calibrate(e)
        e.p.set_anonymous_sender()
        caller = e.pic.install(os.path.join(ROOT, '.build/caller.wasm'), enc())
        rng = random.Random(seed)
        workload(e, users, pid, rng, n1); settle_past_retention(e)
        m1 = measure(e, caller, price, users[1], answers(e))
        passes_old = m1['passes']
        workload(e, users, pid, rng, n2 - n1); settle_past_retention(e)
        m2 = measure(e, caller, price, users[1], answers(e))
        res[name] = {'price (cycles per instruction)': price, 'at n1': m1, 'at n2': m2}
        print(name, res[name], flush=True)
    o1, o2, n1_, n2_ = res['old']['at n1'], res['old']['at n2'], res['new']['at n1'], res['new']['at n2']
    res['compaction passes at n1 and n2 (old build)'] = (o1['passes'], o2['passes'])
    res['growth of the index part, old'] = round(o2['index part'] / max(o1['index part'], 1), 2)
    res['growth of the index part, new'] = round(n2_['index part'] / max(n1_['index part'], 1), 2)
    res['lines'] = {'10x the passes or more': o2['passes'] >= 10 * o1['passes'],
                    'the new index part grows by under 1.5x (logarithmic)': res['growth of the index part, new'] < 1.5,
                    'the old index part grows at least 5x (the measurement sees a walk)': res['growth of the index part, old'] >= 5}
    res['pass'] = all(res['lines'].values())
    json.dump(res, open(os.path.join(run_dir, 'rangeidx-cost.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, default=str)[:2500])


if __name__ == '__main__':
    run_dir, mode, old, new = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
    os.makedirs(run_dir, exist_ok=True)
    {'same': same, 'upgrade': upgrade, 'cost': cost}[mode](run_dir, old, new)
