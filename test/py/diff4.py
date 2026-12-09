"""Gate 4, proof 2: random histories, each run plain and with refused or unpaid requests injected.

After every injected request the state hash must equal the hash before it; the final hashes of the plain
and the injected run must be equal; books must equal ledger balances after every operation.

  python3 test/py/diff4.py <run_dir> [histories=20] [ops=60] [seed=20261126]
"""
import os, sys, json, random, time, re, hashlib
sys.path.insert(0, os.path.dirname(__file__))
from xc import *

E = 10 ** 8
SPACING = 60
# DIFF4_ONE_CLOCK=1: before operation i, each run sets the time to T0 + i x 600 s (T0 = 2026-12-01 00:00:00Z), so the
# plain and the injected run of a history see the same hours (needed once the state holds each swap's hour)
ONE_CLOCK = os.environ.get('DIFF4_ONE_CLOCK') == '1'
T0 = 1_796_083_200 * 10 ** 9
# DIFF4_LOCKSTEP=1 (with DIFF4_ONE_CLOCK=1), for a build that clears with carry (docs/TESTS.md, gate 4).
# A carried rest opens its pool's next round at once, so a settle that waits for no open round walks the clock until
# the rest fills or its deadline passes, and the work a history leaves open at one hash finishes before the next.
# So the two runs of a history take the same steps on the same clock, and only the injected request differs:
# - every settle is in hold mode: it waits for pulls and legs only, and never moves the clock to a round's due time;
# - before operation i, the clock is set, due rounds clear, and the state hash is taken (the sync point);
# - each injection slot draws its request in both runs; the plain run sends nothing, and makes the same clock moves
#   (the 40 s of 'deadline passed');
# - the hashes at every sync point must be equal across the two runs; a difference is charged to the injection just
#   before it. At the end, the clock passes every deadline and the runs settle with no round open, then the final
#   hashes are compared.
LOCKSTEP = os.environ.get('DIFF4_LOCKSTEP') == '1'


def canon_hash(e):
    """The state hash, with the position ids of stateText's pools-reads part (the owner index and the basis
    map) replaced by their rank among those ids. The rest of stateText names no position by id (positions show in id
    order), and ids are shared with rows, so a refused injected request shifts the ids of subsequent positions without
    changing any state; a history names positions by their order of creation (docs/TESTS.md, gate 4
    proof 2). A build without that part hashes as before."""
    t = e.state_text()
    if '|pools-reads|' not in t: return hashlib.sha256(t.encode()).hexdigest()
    head, part = t.split('|pools-reads|', 1)
    ids = set()
    for _, xs in re.findall(r'\("owner", ([a-z0-9-]+), \[([0-9_, ]*)\]\)', part):
        ids |= {int(x.replace('_', '')) for x in xs.replace(' ', '').split(',') if x}
    ids |= {int(x.replace('_', '')) for x in re.findall(r'\("basis", ([0-9_]+),', part)}
    rank = {i: k for k, i in enumerate(sorted(ids))}
    part = re.sub(r'(\("owner", [a-z0-9-]+, \[)([0-9_, ]*)(\]\))',
                  lambda m: m.group(1) + ', '.join(f'#{rank[int(x.replace("_", ""))]}' for x in m.group(2).replace(' ', '').split(',') if x) + m.group(3), part)
    part = re.sub(r'\("basis", ([0-9_]+),', lambda m: f'("basis", #{rank[int(m.group(1).replace("_", ""))]},', part)
    return hashlib.sha256((head + '|pools-reads|' + part).encode()).hexdigest()


def history(rng, n):
    """Paid operations only, as abstract steps; positions are named by their order of creation."""
    ops = [('open',)]
    npos = 1
    for _ in range(n):
        k = rng.random()
        if k < 0.5:
            ops.append(('swap', rng.random() < 0.5, rng.randint(1, 400) * E // rng.choice((1, 10, 100))))
        elif k < 0.75:
            c = rng.randint(-40, 40) * SPACING; w = rng.randint(1, 30) * SPACING
            ops.append(('add', c - w, c + w, rng.randint(1, 300) * E, rng.randint(1, 300) * E)); npos += 1
        elif k < 0.88:
            ops.append(('remove', rng.randrange(npos), rng.choice((None, 2))))
        else:
            ops.append(('collect', rng.randrange(npos)))
    return ops


INJECT = ('no funds', 'no approval', 'minimum above quote', 'limit passed', 'deadline passed', 'bad route', 'no funds big')


def run(seed, nops, inject):
    rng = random.Random(seed)
    ops = history(rng, nops)
    irng = random.Random(seed * 7 + 1)
    lp, tr, poor, noappr = who(70), who(71), who(72), who(73)
    e = Env(2, [lp, tr])
    t0, t1 = e.ledgers
    # a person with funds but no approval
    for l in e.ledgers:
        e.call(tr, l, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(noappr), 'amount': 10 ** 6 * E, 'fee': [], 'memo': [], 'created_at_time': []}))
    pid = None
    posids = []
    diffs = []
    replies = []
    books_bad = []
    clock_bad = []
    syncs, plan = [], []
    hold = LOCKSTEP or None
    for i, op in enumerate(ops):
        if ONE_CLOCK:
            # both runs of a history on one clock (docs/TESTS.md, gate 4 proof 2)
            target = T0 + i * 600 * 10 ** 9
            if e.now() > target: clock_bad.append(f'op {i}: clock {e.now()} already past {target}')
            else: e.p.set_time(target)
        if LOCKSTEP:
            e.run(10); e.settle(hold=True)
            syncs.append(canon_hash(e))
        if op[0] == 'open':
            r = e.open_pool(lp, 3000, 2 ** 96, -60000, 60000, 5000 * E, 5000 * E)
            pid = e.q(e.x, 'listPools')[0]['id']; posids.append(pos_id(r['ok']))
        elif op[0] == 'swap':
            z = op[1]
            e.swap(tr, t0 if z else t1, op[2], [pid], t1 if z else t0)
        elif op[0] == 'add':
            r = e.add(lp, pid, op[1], op[2], op[3], op[4])
            posids.append(pos_id(r['ok']) if 'ok' in r else None)
        elif op[0] == 'remove':
            p = posids[op[1]]
            if p is not None and e.position(p):
                liq = None if op[2] is None else e.position(p)['liquidity'] // op[2]
                e.remove(lp, p, liq)
        elif op[0] == 'collect':
            p = posids[op[1]]
            if p is not None and e.position(p): e.collect(lp, p)
        e.settle(hold=hold)
        if not e.books_ok(): books_bad.append(i)
        if LOCKSTEP and not inject:
            # the same draws as the injected run, and the same clock moves, with no request
            kind = INJECT[irng.randrange(len(INJECT))]; irng.random(); irng.randint(1, 500); plan.append(kind)
            if kind == 'deadline passed':
                e.run(3); e.p.advance_time(40 * 10 ** 9); e.run(3)
            e.settle(hold=True)
            if not e.books_ok(): books_bad.append(f'{i}-slot')
        if inject:
            kind = INJECT[irng.randrange(len(INJECT))]
            z = irng.random() < 0.5
            tin, tout = (t0, t1) if z else (t1, t0)
            h0 = canon_hash(e)
            amt = irng.randint(1, 500) * E
            plan.append(kind)
            if kind == 'no funds': r = e.swap(poor, tin, amt, [pid], tout)
            elif kind == 'no funds big': r = e.swap(poor, tin, 10 ** 26, [pid], tout)
            elif kind == 'no approval': r = e.swap(noappr, tin, amt, [pid], tout)
            elif kind == 'minimum above quote':
                q = e.q(e.x, 'quote', (Prin, tin.to_str()), (Nat, amt), (Vec(Nat), [pid]), (Opt(Nat), []))
                pv = e.pool(pid)
                beyond = (pv['reserve1'] if z else pv['reserve0']) + 1   # more than the pool holds: no lane can pay it
                if LOCKSTEP:
                    # under carry a fill meets minOut prorated to the input it uses, so a
                    # minimum above the reserve is a price limit a fill can meet. The minimum no fill can meet is set
                    # by price: 10% above the pool's spot rate before fees, far outside a round's band (3 x the fee
                    # level) and above any instant fill's rate
                    zf = pstr(pv['token0']) == tin.to_str()     # the order sells the pool's token0
                    sp2 = pv['sqrtPriceX96'] ** 2
                    rate_min = (amt * sp2 * 110 // (2 ** 192 * 100) if zf else amt * 2 ** 192 * 110 // (sp2 * 100)) + 1
                    beyond = max((pv['reserve1'] if zf else pv['reserve0']) + 1, rate_min)
                r = e.swap(tr, tin, amt, [pid], tout, min_out=max((q['ok']['out'] + 1) if 'ok' in q else 0, beyond))
            elif kind == 'limit passed':
                sp = e.pool(pid)['sqrtPriceX96']
                r = e.swap(tr, tin, amt, [pid], tout, limit=(sp + 1) if z else (sp - 1))
            elif kind == 'deadline passed':
                # the payment is held at the ledger while time passes the deadline, so the commit is late
                e.call(GOV, tin, 'setGate', (Text, 'd'), (Bool, False))
                e.call(GOV, tin, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'hold': 'd'}]))
                m = e.submit(tr, e.x, 'swap', (SwapArgs, e.swap_args(tr, tin, amt, [pid], tout, deadline=30)))
                e.run(3)
                e.p.advance_time(40 * 10 ** 9)
                e.call(GOV, tin, 'setGate', (Text, 'd'), (Bool, True))
                r = None
                for _ in range(200):
                    e.run(1); r = e.status(m)
                    if r: break
                refused_at_entry = isinstance(r, dict) and 'err' in r
                if not refused_at_entry and not (isinstance(r, dict) and 'ok' in r and r['ok']['stage'].startswith('refused: deadline')):
                    diffs.append({'op': i, 'kind': kind, 'reply': 'deadline did not pass at commit: ' + str(r)[:160]})
                if refused_at_entry:   # e.g. nothing to fill: refused before any payment; release the unused hold
                    e.call(GOV, tin, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), []))
            else: r = e.swap(tr, tin, amt, [pid + 1000], tout)
            e.settle(hold=hold)
            if not LOCKSTEP:
                h1 = canon_hash(e)
                if h1 != h0: diffs.append({'op': i, 'kind': kind, 'reply': str(r)[:200]})
            else:
                replies.append(str(r)[:200])
            if not e.books_ok(): books_bad.append(f'{i}-inj')
    books_bad += clock_bad      # a clock past its slot is a harness finding, red like a books difference
    if LOCKSTEP:
        # past every deadline, then no round open: carried rests are filled or returned in both runs
        e.p.set_time(T0 + (len(ops) + 2) * 600 * 10 ** 9); e.run(3)
        if not e.settle(rounds=400, hold=False): books_bad.append('final: work still open after the drain')
        if not e.books_ok(): books_bad.append('final')
        return canon_hash(e), diffs, books_bad, len(ops), syncs, plan, replies
    return canon_hash(e), diffs, books_bad, len(ops)


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    H = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    N = int(sys.argv[3]) if len(sys.argv) > 3 else 60
    SEED = int(sys.argv[4]) if len(sys.argv) > 4 else 20261126
    t = time.time()
    rep = []
    for h in range(H):
        s = SEED + h
        if LOCKSTEP:
            ha, da, ba, n, sa, pa, _ = run(s, N, False)
            hb, db, bb, _, sb, pb, rb = run(s, N, True)
            if pa != pb: bb.append(f'the two runs drew different injections: {pa[:5]} / {pb[:5]}')
            # a sync point that differs where the one before it was equal: charged to the injection between them
            for k in range(1, len(sa)):
                if sa[k] != sb[k] and sa[k - 1] == sb[k - 1]: db.append({'op': k - 1, 'kind': pb[k - 1], 'reply': f'sync hash differs before op {k}; the request: {rb[k - 1] if k - 1 < len(rb) else None}'})
            if sa and sa[0] != sb[0]: db.append({'op': -1, 'kind': 'none', 'reply': 'the first sync point differs'})
        else:
            ha, da, ba, n = run(s, N, False)
            hb, db, bb, _ = run(s, N, True)
        row = {'seed': s, 'ops': n, 'final_equal': ha == hb, 'injected_diffs': db, 'books_bad_plain': ba, 'books_bad_injected': bb}
        rep.append(row)
        print(f'history {h} seed {s}: final equal={ha == hb} injected diffs={len(db)} books bad={len(ba) + len(bb)}', flush=True)
    fe = sum(not r['final_equal'] for r in rep); di = sum(len(r['injected_diffs']) for r in rep); bk = sum(len(r['books_bad_plain']) + len(r['books_bad_injected']) for r in rep)
    ok = fe == 0 and di == 0 and bk == 0
    print(f'RESULT {"PASS" if ok else "FAIL"}: histories {H} x {N} ops; final differences {fe}; injected-request differences {di}; books differences {bk}  ({time.time() - t:.0f}s)')
    json.dump({'pass': ok, 'histories': rep}, open(os.path.join(run_dir, 'diff4.json'), 'w'), indent=1)
