"""Standing orders (docs/TESTS.md, SO-1 to SO-8).

  python3 test/py/standing.py <case> <run_dir> [args]      the exchange wasm is XC_WASM
Cases: so1 (the walk: SO-1, SO-2 a, SO-3 a, SO-6, SO-7 iii), diag (the same walk, small: harness development, not a
gate line).
The walk's time: each step sets the time to a whole second and runs replica rounds inside that second, so every
message of a step sees that second (docs/TESTS.md, the reading of the walk's time)."""
import gzip, json, math, os, random, sys, time
from standingx import *
import standingref as REF
import blockcheck as BC
from load11 import open_pair

Q96 = 2 ** 96
LP = who(2101)
SIDE = 10 ** 12
STEP_ROUNDS = 8
FUND = 10 ** 13
LEDGER_FEE = 10_000
FEES = ((3000, 887220), (500, 887270), (10000, 887200))
A_COST, P_COST, B_COST, C_COST, MSG_MAX = 5 * 10 ** 6, 25 * 10 ** 5, 4 * 10 ** 6, 15 * 10 ** 5, 20 * 10 ** 9   # docs/TESTS.md, the SO-7 constants


def sub_from(i): return bytes([0xD0, i % 256, i // 256]) + bytes(29)
def sub_to(i): return bytes([0xD1, i % 256, i // 256]) + bytes(29)
def sqrt_at(t): return REF.sqrt_at(t)
def pkey(p): return p.to_str() if hasattr(p, 'to_str') else str(p)


class World:
    def __init__(self, ntok, npools, owners, traders=8, side=SIDE, min_interval=300, extra=None, subs=True, fresh=False):
        """fresh: the settings are applied (and their delay passed) before the pools open, so the pools are new when
        the case starts and have no average for their first window"""
        self.owners = [who(2200 + i) for i in range(owners)]
        self.tr = [who(2150 + i) for i in range(traders)]
        self.e = e = Env(ntok, [LP] + self.owners + self.tr)
        ch = {'standingMinIntervalSec': min_interval}
        if extra: ch.update(extra)
        if fresh: e.set_settings(**ch)
        led = sorted(e.ledgers, key=lambda c: c.bytes)
        pairs = [(a, b) for i, a in enumerate(led) for b in led[i + 1:]]
        slots = [(a, b, fee, w) for a, b in pairs for fee, w in FEES][:npools]
        assert len(slots) == npools, 'not enough pairs for the pools asked'
        for a, b, fee, w in slots:
            r = open_pair(e, LP, a, b, fee, -w, w, side, side); assert 'ok' in r, r
        e.settle()
        self.pools = {}
        for p in sorted(e.q(e.x, 'listPools'), key=lambda p: p['id']):
            t0 = next(l for l in led if l.to_str() == pstr(p['token0'])); t1 = next(l for l in led if l.to_str() == pstr(p['token1']))
            self.pools[p['id']] = (t0, t1, p['fee'])
        if subs:
            for i, u in enumerate(self.owners):
                for l in e.ledgers: fund_sub(e, u, l, sub_from(i), FUND)
        if not fresh: e.set_settings(**ch)
        self.st = e.q(e.x, 'getStandingSettings')['current']
        for k, v in ch.items(): assert self.st[k] == v, (k, self.st[k], v)
        self.window = self.st['standingAvgWindowSec']
        self.sec = e.now() // 10 ** 9 + 1
        self.start = {pid: ring(e, pid)[0][0] for pid in self.pools}
        self.tick0 = {pid: e.pool(pid)['tick'] for pid in self.pools}
        self.path = {pid: [] for pid in self.pools}          # (second, tick at the end of it), one per step

    def step(self, dt=5, act=None, rounds=STEP_ROUNDS):
        """one step: the time set to a whole second, act() inside it, replica rounds, then each pool's tick"""
        self.sec += dt
        self.e.p.set_time(self.sec * 10 ** 9)
        if act: act()
        self.e.run(rounds)
        if self.e.now() >= (self.sec + 1) * 10 ** 9: raise AssertionError(f'a step crossed its second ({self.sec})')
        for pid in self.pools: self.path[pid].append((self.sec, self.e.pool(pid)['tick']))

    def swap(self, u, pid, zero, amt):
        t0, t1, _ = self.pools[pid]
        return self.e.swap(u, t0 if zero else t1, amt, [pid], t1 if zero else t0, deadline=3_600)

    def tick(self, pid):
        return self.e.pool(pid)['tick']


LN = math.log(1.0001)
def off_ticks(off): return int(math.log(1 + off) / LN)


def gen_order(rng, w, pid, spot):
    """one seeded order on pool pid at spot tick: (tokenIn, amount, kind, keep, zero), the SO-1 mix"""
    t0, t1, _ = w.pools[pid]
    zero = rng.random() < 0.5
    large = rng.random() < 0.1
    amount = 3 * 10 ** 10 if large else rng.randrange(10 ** 7, 10 ** 8)
    d = off_ticks(rng.uniform(0.005, 0.15))
    x = rng.random()
    if x < 0.25:      # limit: sell token0 above, token1 below
        kind = kind_limit(sqrt_at(spot + d if zero else spot - d))
    elif x < 0.50:    # stop-loss: sell token0 below, token1 above
        kind = kind_stop(sqrt_at(spot - d if zero else spot + d), rng.randrange(0, 301))
    elif x < 0.70:
        kind = kind_trailing(rng.randrange(50, 1501), rng.randrange(0, 301))
    elif x < 0.85:
        n = rng.randrange(2, 7)
        kind = kind_dca(n, rng.choice((300, 600, 900)), rng.randrange(100, 1001))
    else:
        kind = kind_at((w.sec + rng.randrange(60, 7001)) * 10 ** 9, rng.randrange(100, 1001))
    return (t0 if zero else t1, amount, kind, rng.random() < 0.5, zero)


def pages(e, method, start):
    """reads a log query (from, limit) to its end"""
    out, s = [], start
    while True:
        r = e.q(e.x, method, (Nat, s), (Nat, 1000))
        out += r
        if len(r) < 1000: return out
        s = r[-1][0] + 1


class Walk:
    """drives a world step by step and records what the analysis reads (docs/TESTS.md SO-1, 'what is recorded')"""

    def __init__(self, w):
        self.w = w; self.e = e = w.e
        self.orders = {}           # id -> placement parameters, 'view' (the last read)
        self.runs = {}             # run -> the run log entry, its step and second
        self.pchecks = []          # (run, pool, average)
        self.fires = []            # (run, id, fire record)
        self.arms = []             # {'check', 'id', 'how', 'nextAt', 'sec'}: armed before run check + 1
        self.ends = []             # {'id', 'sec', 'run_next', 'state'}
        self.xrows = {}            # execution row -> standingExec record (the last read)
        self.steps = []
        self.findings = []
        self.books_reads = 0
        self.step_no = 0
        self.phase = 'walk'
        self.watch = set()
        self.run_seq = meters(e)['checks'] + 1
        pre = pages(e, 'standingPoolChecks', 0); self.pc_seq = pre[-1][0] + 1 if pre else 0
        pre = pages(e, 'standingFireLog', 0); self.fire_seq = pre[-1][0] + 1 if pre else 0
        self.ticks = {pid: w.tick(pid) for pid in w.pools}

    def find(self, s):
        if len(self.findings) < 2000: self.findings.append(s)
        else: self.findings[-1] = f'{s} (and more)'

    def quiet(self, limit=60):
        """rounds inside the second until no transfer is between its send and the exchange's record of it
        (transfersSending: no leg and no pull in #sending)"""
        e = self.e
        for k in range(limit):
            ts = e.q(e.x, 'transfersSending')
            if ts['legs'] == 0 and ts['pulls'] == 0: return k
            e.run(1)
        self.find(f'transfers still sending after {limit} rounds (step {self.step_no}): {ts}')
        return limit

    def books(self, where):
        self.quiet()
        bc = self.e.books_check(); self.books_reads += 1
        bad = {t: v for t, v in bc.items() if v[0] != v[1]}
        if bad: self.find(f'books differ from the ledgers after {where} (step {self.step_no}): {bad}')
        return bc

    def place(self, i, pid, tin, amount, kind, keep, zero, life=None):
        u = self.w.owners[i]
        r = place(self.e, u, pid, tin, amount, kind, keep, life=life, sub=sub_from(i), to=acct(u, sub_to(i)))
        self.books('a placement')
        if 'ok' not in r: self.find(f'placement refused: {str(r)[:200]}'); return None
        v = r['ok']
        self.orders[v['id']] = {'id': v['id'], 'i': i, 'pool': pid, 'zero': zero, 'kind': kind, 'keep': keep, 'total': amount,
                                'created': v['created'], 'nextAt0': opt(v['nextAt']), 'view': v, 'sec': self.w.sec, 'step': self.step_no}
        if v['state'] != 'active': self.find(f'order {v["id"]} placed in state {v["state"]}')
        self.arms.append({'check': v['armedCheck'], 'id': v['id'], 'how': 'place', 'nextAt': opt(v['nextAt']), 'sec': self.w.sec, 'start': opt(v['trailStart'])})
        return v['id']

    def step(self, dt=5, act=None):
        self.step_no += 1
        self.w.step(dt, act)
        self.ticks = {pid: self.w.path[pid][-1][1] for pid in self.w.pools}
        self.after()

    def after(self):
        e = self.e
        new_runs = []
        for n, r in pages(e, 'standingRuns', self.run_seq):
            if n != self.run_seq: self.find(f'run log gap: expected run {self.run_seq}, read {n}')
            self.runs[n] = dict(r, step=self.step_no, sec=self.w.sec, phase=self.phase); self.run_seq = n + 1; new_runs.append(n)
        for sq, run, pid, a in pages(e, 'standingPoolChecks', self.pc_seq):
            self.pchecks.append((run, pid, opt(a))); self.pc_seq = sq + 1
        fired = set()
        for sq, oid in pages(e, 'standingFireLog', self.fire_seq):
            self.fire_seq = sq + 1; fired.add(oid)
        lo = new_runs[0] if new_runs else self.run_seq
        for oid in sorted(fired):
            v = get(e, oid)
            for f in v['fires']:
                if f['check'] >= lo: self.fires.append((f['check'], oid, f))
            self.watch.add(oid)
        now = e.now()
        for oid, o in self.orders.items():
            if oid not in self.watch and not o['view']['state'].startswith('ended') and o['view']['expires'] <= now: self.watch.add(oid)
        for oid in sorted(self.watch):
            v = get(e, oid); o = self.orders[oid]
            if v['armedCheck'] != o['view']['armedCheck']:
                self.arms.append({'check': v['armedCheck'], 'id': oid, 'how': 'rearm', 'nextAt': opt(v['nextAt']), 'sec': self.w.sec, 'start': opt(v['trailStart'])})
            if v['state'].startswith('ended') and not o['view']['state'].startswith('ended'):
                self.ends.append({'id': oid, 'sec': self.w.sec, 'run_next': self.run_seq, 'state': v['state']})
            o['view'] = v
            done = True
            for row in v['rows']:
                x = self.xrows.get(row)
                if x is not None and x['settled']: continue
                x = e.q(e.x, 'standingExec', (Nat, row))[0]
                x['sec_seen'] = self.w.sec
                self.xrows[row] = x
                if not x['settled']: done = False
            if done and (v['state'] == 'active' or v['state'].startswith('ended')): self.watch.discard(oid)
        bc = self.books('a step')
        need = {}
        for o in self.orders.values():
            v = o['view']
            if not v['state'].startswith('ended'): k = pkey(v['tokenIn']); need[k] = need.get(k, 0) + v['left']
        for x in self.xrows.values():
            if not x['settled']: k = pkey(self.orders[x['order']]['view']['tokenIn']); need[k] = need.get(k, 0) + x['reserve']
        for k, n in need.items():
            if bc[k][3] < n: self.find(f'escrow of {k[:5]} is {bc[k][3]}, below the orders\' left and open executions {n} (step {self.step_no})')
        self.steps.append({'step': self.step_no, 'sec': self.w.sec, 'phase': self.phase, 'runs': new_runs, 'fired': len(fired), 'watch': len(self.watch)})


def build_walk(seed, n_orders, pools, owners, during, extra=None):
    rng = random.Random(seed)
    w = World(7, pools, owners, traders=10, extra=extra)
    wk = Walk(w)
    for _ in range(4): wk.step(100)
    pids = sorted(w.pools)
    plan = [(k % owners, rng.choice(pids)) for k in range(n_orders)]
    rng.shuffle(plan)
    nb = n_orders - during
    t = time.time()
    for k, (oi, pid) in enumerate(plan[:nb]):
        tin, amount, kind, keep, zero = gen_order(rng, w, pid, wk.ticks[pid])
        wk.place(oi, pid, tin, amount, kind, keep, zero)
        if k % 1000 == 999: print(f'  {k + 1} orders placed ({time.time() - t:.0f}s)', flush=True)
    return rng, w, wk, plan[nb:]


def run_walk(rng, w, wk, scheduled, steps, upgrade_at=None, wasm=None):
    pids = sorted(w.pools)
    drift = {pid: rng.choice((-1, 1)) for pid in pids}
    big = {k: rng.choice(pids) for k in range(300, steps, 300)}
    sched = {}
    for j, item in enumerate(scheduled): sched.setdefault(j * steps // max(1, len(scheduled)), []).append(item)
    t = time.time()
    for k in range(steps):
        def act():
            for _ in range(rng.randrange(0, 4)):
                pid = rng.choice(pids)
                w.swap(w.tr[rng.randrange(len(w.tr))], pid, rng.random() < 0.5 - 0.1 * drift[pid], rng.randrange(10 ** 8, 2 * 10 ** 9))
            if k in big: w.swap(w.tr[0], big[k], rng.random() < 0.5, 53 * 10 ** 9)
            for oi, pid in sched.get(k, []):
                tin, amount, kind, keep, zero = gen_order(rng, w, pid, wk.ticks[pid])
                wk.place(oi, pid, tin, amount, kind, keep, zero)
        wk.step(5, act)
        if upgrade_at is not None and k == upgrade_at: upgrade_walk(w, wk, wasm)
        if k % 100 == 99: print(f'  step {k + 1}: run {wk.run_seq - 1}, {len(wk.fires)} fires, {len(wk.watch)} watched ({time.time() - t:.0f}s)', flush=True)
    wk.phase = 'drain'
    wk.walk_end_run = wk.run_seq - 1
    for _ in range(240):
        ow = w.e.q(w.e.x, 'openWork')
        if not wk.watch and ow['pulls'] == 0 and ow['legs'] == 0: break
        if not walk_rows_open(w, wk): break
        wk.step(5)
    left = walk_rows_open(w, wk)
    if left: wk.find(f'after the drain: rows fired during the walk not settled and paid: {left[:20]}')
    # SO-2 (a) and SO-3 proof 2 read the legs of every settled execution row, including rows fired in the drain:
    # the drain continues until each of those has its legs paid (or held as a claim below the ledger fee)
    for _ in range(60):
        if not settled_rows_unpaid(w, wk): break
        wk.step(5)
    unpaid = settled_rows_unpaid(w, wk)
    if unpaid: wk.find(f'after the drain: settled rows with a leg not paid: {unpaid[:20]}')
    ow = w.e.q(w.e.x, 'openWork')
    wk.drain_end = {'open work': ow, 'orders executing (fired in the drain)': sorted(wk.watch)}


def upgrade_walk(w, wk, wasm):
    """SO-8: stop, upgrade to the same build and start, inside the step's second; the snapshots either side"""
    wk.snap_before = snapshot(w, wk)
    e = w.e
    m = e.mgmt_submit('stop_canister', e.x)
    for _ in range(400):
        if e.status(m) is not None: break
        e.p.advance_time(10 ** 6); e.run(1)
    st = e.status(m)
    assert st is not None and not (isinstance(st, dict) and 'reject' in st), f'stop: {st}'
    e.pic.upgrade(e.x, wasm or os.environ.get('XC_UPGRADE_WASM') or e.xw, enc((Rec({'governance': Prin}), {'governance': GOV.to_str()})))
    m2 = e.mgmt_submit('start_canister', e.x)
    for _ in range(20):
        if e.status(m2) is not None: break
        e.run(1)
    assert e.now() < (w.sec + 1) * 10 ** 9, 'the upgrade crossed its second'
    wk.snap_after = snapshot(w, wk)


def all_orders(w):
    e = w.e
    out = {}
    for u in w.owners:
        s0 = 0
        while True:
            pg = e.q(e.x, 'listMyStanding', (Prin, u.to_str()), (Nat, s0), (Nat, 100))
            for v in pg['items']: out[v['id']] = v
            if not pg['next']: break
            s0 = pg['next'][0]
    return out


def snapshot(w, wk):
    """the standing state SO-8 compares across an upgrade: orders, rings, trailing groups, the fired queue"""
    e = w.e
    return {'orders': {k: json.dumps(v, default=str, sort_keys=True) for k, v in all_orders(w).items()},
            'rings': {pid: ring(e, pid) for pid in w.pools}, 'trails': {pid: (trail(e, pid, True), trail(e, pid, False)) for pid in w.pools},
            'queue': queue(e)}


# ---------------------------------------------------------------- the analysis

def replay(w, wk, avg_pool, avg_time, start_of):
    """the fires and popped counts the design's rules give, check by check: {(run, id): (trigger, avg)}, {run: popped}.
    avg_pool(run, pool) and avg_time(run, id, pool) give the average used (the exchange's, or the replay's own)."""
    pools = {pid: REF.PoolReplay() for pid in w.pools}
    arms = sorted(wk.arms, key=lambda a: a['check'])
    ends = sorted(wk.ends, key=lambda x: x['run_next'])
    by_run = {}
    for run, pid, _ in wk.pchecks: by_run.setdefault(run, []).append(pid)
    timed, slices, notes = {}, {}, []
    # drawn slice times: every DCA execution's due time (standingExec.due), per order, in order
    dues = {}
    for x in wk.xrows.values():
        d_ = x.get('due')
        d_ = d_[0] if isinstance(d_, list) and d_ else (d_ if isinstance(d_, int) else None)
        if d_ is not None: dues.setdefault(x['order'], []).append(d_)
    for v_ in dues.values(): v_.sort()
    def exec_seen(oid, due_):
        # when the walk saw the execution of the slice due at due_ (its sec_seen), in ns
        s_ = [x.get('sec_seen') for x in wk.xrows.values() if x['order'] == oid and (x.get('due') == [due_] or x.get('due') == due_)]
        return s_[0] * 10 ** 9 if s_ and s_[0] else None
    def next_due(oid, after):
        return next((d_ for d_ in dues.get(oid, []) if d_ > after), None)
    def due_fired_after(oid, check):
        # the due of the order's first execution fired after this check: a slice that fired and came back (#keep)
        # within the re-arm's own second is not the re-armed one
        ds = []
        for x in wk.xrows.values():
            if x['order'] != oid or not x.get('fire') or x['fire'].get('check', -1) <= check: continue
            d_ = x.get('due'); d_ = d_[0] if isinstance(d_, list) and d_ else (d_ if isinstance(d_, int) else None)
            if d_ is not None: ds.append(d_)
        return min(ds) if ds else None
    pred, popped, rearmed = {}, {}, {}
    ai = ei = 0
    minint = w.st['standingMinIntervalSec'] * 10 ** 9
    for R in sorted(wk.runs):
        while ai < len(arms) and arms[ai]['check'] < R:
            a = arms[ai]; ai += 1
            o = wk.orders[a['id']]; name, k = next(iter(o['kind'].items()))
            if name in ('limit', 'stop', 'trailing'):
                pools[o['pool']].add(a['id'], o['kind'], o['zero'], rearm=a['how'] == 'rearm', start=start_of(a, o) if name == 'trailing' else None)
            elif a['how'] == 'place':
                t = o['created'] if name == 'dca' else k['time']
                if a['nextAt'] != t: notes.append(f'order {a["id"]}: placed with nextAt {a["nextAt"]}, the rule gives {t}')
                timed[a['id']] = t; slices[a['id']] = 0
            else:
                lo, hi = a['sec'] * 10 ** 9, (a['sec'] + 1) * 10 ** 9
                if name == 'dca':
                    back = sum(1 for x in wk.xrows.values() if x['order'] == a['id'] and x['kept'] > 0 and x.get('sec_seen') == a['sec'])
                    slices[a['id']] = max(0, slices[a['id']] - max(back, 1))
                    if a['id'] in timed: continue
                    # drawn slice times: after a #keep return at r the next due is drawn in [r + T - j, r + T]
                    I_ = k['intervalSec'] * 10 ** 9; j_ = (k['intervalSec'] // 2) * 10 ** 9
                    nd = due_fired_after(a['id'], a['check'])
                    if nd is not None and not (lo + I_ - j_ <= nd < hi + I_): notes.append(f'order {a["id"]}: re-armed due {nd}, the draw gives [{lo + I_ - j_}, {hi + I_})')
                    if nd is not None: timed[a['id']] = nd
                    continue
                    gap = k['intervalSec'] * 10 ** 9
                else:
                    gap = minint
                t = a['nextAt']
                if t is None or not (lo + gap <= t < hi + gap): notes.append(f'order {a["id"]}: re-armed with nextAt {t}, the rule gives [{lo + gap}, {hi + gap})')
                timed[a['id']] = t
        while ei < len(ends) and ends[ei]['run_next'] <= R:
            x = ends[ei]; ei += 1
            pools[wk.orders[x['id']]['pool']].drop(x['id']); timed.pop(x['id'], None)
        m = r = 0
        for pid in by_run.get(R, []):
            avg = avg_pool(R, pid)
            if avg is None: continue
            f, mm, rr = pools[pid].check(avg)
            m += mm; r += rr
            for oid, trig in f.items(): pred[(R, oid)] = (trig, avg)
        popped[R] = m; rearmed[R] = r
        at = wk.runs[R]['at']
        for oid, t in sorted(timed.items(), key=lambda x: (x[1], x[0])):
            if t > at: continue
            o = wk.orders[oid]; name, k = next(iter(o['kind'].items()))
            del timed[oid]
            avg = avg_time(R, oid, o['pool'])
            if avg is None: timed[oid] = at + w.window * 10 ** 9; continue
            pred[(R, oid)] = (avg, avg)
            if name == 'dca':
                slices[oid] += 1
                if slices[oid] < k['slices']:
                    # drawn slice times: the next slice's due is drawn in [t + T - j, t + T], read from the next
                    # execution's standingExec(row).due
                    I_ = k['intervalSec'] * 10 ** 9; j_ = (k['intervalSec'] // 2) * 10 ** 9
                    nd = next_due(oid, t)
                    # max(base - d, now): past the base only when this slice executed after it, then within 30 s
                    ex_ = exec_seen(oid, t)
                    clamped = nd is not None and nd > t + I_ and ex_ is not None and ex_ > t + I_ and nd <= ex_ + 30 * 10 ** 9
                    if nd is not None and not (t + I_ - j_ <= nd <= t + I_) and not clamped: notes.append(f'order {oid}: next slice due {nd}, the draw gives [{t + I_ - j_}, {t + I_}]')
                    if nd is not None: timed[oid] = nd
    incons = sum(p.inconsistent for p in pools.values())
    return pred, (popped, rearmed), notes, incons


def ceil_div(a, b): return -(-a // b)


def small_claim(g, bs, want_to):
    """a swap-output leg at or below the ledger fee: no transfer can pay it, so the exchange holds it as a claim to the
    same account (state "claim: below the ledger fee", in owed). No block may pay it."""
    return (g['state'] == 'claim: below the ledger fee' and g['amount'] <= LEDGER_FEE and not bs and BC.acct_key(g['to']) == want_to)


def pay_blocks(e):
    """the exchange's payouts on every ledger: (token, leg id) -> [block]"""
    out = {}
    for l in e.ledgers:
        for b in BC.parse(e, l):
            m = b['memo']
            if m and len(m) == 11 and m[:2] == b'MX' and m[2] == BC.PAY:
                out.setdefault((l.to_str(), int.from_bytes(m[3:], 'big')), []).append(b)
    return out


def analyze(w, wk):
    e = w.e
    W = w.window
    res = {}
    oracle = {pid: REF.Oracle(w.start[pid], w.tick0[pid]) for pid in w.pools}
    for pid, path in w.path.items():
        for s, t in path: oracle[pid].at(s, t)
    sec_of = {R: r['at'] // 10 ** 9 for R, r in wk.runs.items()}
    ex_avg, dup = {}, 0
    for run, pid, a in wk.pchecks:
        if (run, pid) in ex_avg: dup += 1
        ex_avg[(run, pid)] = a
    avg_diff = [(R, pid, a, oracle[pid].average(sec_of[R], W)) for (R, pid), a in ex_avg.items() if a != oracle[pid].average(sec_of[R], W)]
    actual, twice = {}, 0
    for R, oid, f in wk.fires:
        if (R, oid) in actual: twice += 1
        actual[(R, oid)] = (f['triggerTick'], f['avgTick'])
    price = lambda oid: kind_name(wk.orders[oid]['kind']) in ('limit', 'stop', 'trailing')
    unseen = [(R, oid) for (R, oid) in actual if R not in wk.runs or (price(oid) and (R, wk.orders[oid]['pool']) not in ex_avg)]
    avg_mismatch = [(R, oid) for (R, oid), (tr, av) in actual.items() if price(oid) and ex_avg.get((R, wk.orders[oid]['pool'])) != av]
    # proof 1: the exchange's own averages (and the value each trailing order reports it joined at)
    p1, (pop1, re1), notes1, inc1 = replay(w, wk, lambda R, pid: ex_avg[(R, pid)], lambda R, oid, pid: actual.get((R, oid), (0, 0))[1],
                                           lambda a, o: a['start'])
    # proof 2: the replay's averages from the tick path; a trailing order joins at the average of the second it was armed in
    def start2(a, o):
        x = oracle[o['pool']].average(a['sec'], W)
        return None if x is None else (x if o['zero'] else -x)
    p2, (pop2, re2), notes2, inc2 = replay(w, wk, lambda R, pid: oracle[pid].average(sec_of[R], W), lambda R, oid, pid: oracle[pid].average(sec_of[R], W), start2)
    start_diff = [(a['id'], a['how'], a['start'], start2(a, wk.orders[a['id']])) for a in wk.arms
                  if kind_name(wk.orders[a['id']]['kind']) == 'trailing' and a['start'] != start2(a, wk.orders[a['id']])]

    def cmp(pred):
        miss = sorted(k for k in pred if k not in actual)
        extra = sorted(k for k in actual if k not in pred)
        diff = sorted(k for k in pred if k in actual and pred[k] != actual[k])
        return miss, extra, diff
    m1, x1, d1 = cmp(p1); m2, x2, d2 = cmp(p2)
    kinds = {}
    for (R, oid) in actual: kn = kind_name(wk.orders[oid]['kind']); kinds[kn] = kinds.get(kn, 0) + 1
    res['SO-1'] = {
        'checks': len(ex_avg), 'runs': len(wk.runs), 'fires': len(actual), 'fires by kind': kinds, 'orders': len(wk.orders),
        'orders that fired': len({oid for _, oid in actual}), 'arms': len(wk.arms), 're-arms': sum(1 for a in wk.arms if a['how'] == 'rearm'),
        'proof 1': {'missing': len(m1), 'extra': len(x1), 'trigger or average differs': len(d1), 'fire names an unseen check': len(unseen),
                    'fire average differs from its check': len(avg_mismatch), 'pool checked twice in one run': dup, 'two fires in one run': twice,
                    'schedule notes': len(notes1), 'trailing stack and highs disagree': inc1,
                    'samples': [m1[:5], x1[:5], d1[:5], unseen[:5], avg_mismatch[:5], notes1[:5]]},
        'proof 2': {'average differences': len(avg_diff), 'trailing start differs': len(start_diff), 'missing': len(m2), 'extra': len(x2),
                    'trigger or average differs': len(d2), 'trailing stack and highs disagree': inc2,
                    'samples': [avg_diff[:5], start_diff[:5], m2[:5], x2[:5], d2[:5]]},
    }
    res['SO-1']['pass'] = (len(m1) + len(x1) + len(d1) + len(unseen) + len(avg_mismatch) + dup + twice + len(notes1) + inc1 == 0 and
                           len(avg_diff) + len(start_diff) + len(m2) + len(x2) + len(d2) + inc2 == 0)
    # SO-7 (iii): the line at every check, and the counts against the replay's
    def line(r): return A_COST + P_COST * r['pools'] + B_COST * (r['fired'] + r['rearmed'] + r['expired']) + C_COST * r['popped']
    over = [(R, r['instructions'], line(r), r['pools'], r['fired'], r['popped']) for R, r in wk.runs.items() if r['instructions'] > line(r)]
    big = [R for R, r in wk.runs.items() if r['instructions'] > MSG_MAX]
    fired_n = {}
    for (R, _) in p2: fired_n[R] = fired_n.get(R, 0) + 1
    kdiff = [(R, r['fired'], fired_n.get(R, 0)) for R, r in wk.runs.items() if r['fired'] != fired_n.get(R, 0)]
    mdiff = [(R, r['popped'], pop2.get(R, 0)) for R, r in wk.runs.items() if r['popped'] != pop2.get(R, 0)]
    rdiff = [(R, r['rearmed'], re2.get(R, 0)) for R, r in wk.runs.items() if r['rearmed'] != re2.get(R, 0)]
    mt = meters(e)
    worst = max(wk.runs.items(), key=lambda x: x[1]['instructions'] / line(x[1]))
    res['SO-7 iii'] = {'runs': len(wk.runs), 'over the line': len(over), 'above 20e9': len(big), 'execMax': mt['execMax'], 'checkMax': mt['checkMax'],
                       'fired count differs': len(kdiff), 'popped count differs': len(mdiff), 're-armed count differs': len(rdiff),
                       'popped total': sum(r['popped'] for r in wk.runs.values()), 're-armed total': sum(r['rearmed'] for r in wk.runs.values()),
                       'worst run (share of its line)': [worst[0], worst[1], round(worst[1]['instructions'] / line(worst[1]), 3)],
                       'samples': [over[:5], kdiff[:5], mdiff[:5], rdiff[:5]]}
    res['SO-7 iii']['pass'] = not over and not big and mt['execMax'] <= MSG_MAX and not kdiff and not mdiff and not rdiff
    # SO-2 (a) and SO-3 (a): every execution row
    pb = pay_blocks(e)
    fl2, fl1, lg, below_net, n_exec, claims = [], [], [], 0, 0, []
    two_rows, bad_cons, bad_sum, slice_bad, lost, unexec = [], [], [], [], [], []
    final = all_orders(w)
    fires_of, end_run = {}, {x['id']: x['run_next'] for x in wk.ends}
    for run, oid, f in wk.fires: fires_of.setdefault(oid, []).append(f['check'])
    canon = lambda v: json.dumps(v, default=str, sort_keys=True)
    stale = [oid for oid, v in final.items() if canon(v) != canon(wk.orders[oid]['view'])]
    for oid, o in wk.orders.items():
        v = final[oid]
        name, k = next(iter(o['kind'].items()))
        rows = v['rows']
        checks = [wk.xrows[r]['fire']['check'] for r in rows if r in wk.xrows]
        # at most one execution row per firing (docs/TESTS.md, SO-3 proof 1). A firing with no row is read as the order ending
        # before its execution could start (its refund, an expiry or a cancel) only when it is the order's last
        # firing and the order has ended; any other firing with no row was lost while its order stayed open.
        if len(set(checks)) != len(checks) or len(checks) != len(rows) or len(rows) > v['firings']: two_rows.append(oid)
        fc = sorted(fires_of.get(oid, []))
        norow = [c for c in fc if c not in set(checks)]
        for c in norow:
            if c == fc[-1] and v['state'].startswith('ended') and end_run.get(oid, 0) > c: unexec.append((oid, c, v['state']))
            else: lost.append((oid, c))
        inflight = sum(wk.xrows[r]['gross'] for r in rows if r in wk.xrows and not wk.xrows[r]['settled'])
        if o['total'] != v['left'] + inflight + v['used'] + v['fees'] + v['returned']: bad_cons.append((oid, o['total'], v['left'], inflight, v['used'], v['fees'], v['returned']))
        if sum(wk.xrows[r]['used'] for r in rows if r in wk.xrows) != v['used'] or sum(wk.xrows[r]['fee'] for r in rows if r in wk.xrows) != v['fees']: bad_sum.append(oid)
        if name == 'dca':
            # each #keep return gives input back to the order (kept > 0); two can come back in one step under design P,
            # where the walk writes one rearm record
            keeps = sum(1 for r in rows if r in wk.xrows and wk.xrows[r]['kept'] > 0)
            if v['slicesDone'] != len(rows) - keeps or v['slicesDone'] > k['slices']: slice_bad.append((oid, v['slicesDone'], len(rows), keeps))
        for r in rows:
            x = wk.xrows.get(r)
            if x is None or not x['settled']: continue
            n_exec += 1
            ref = REF.floor_of(o['kind'], x['input'], o['zero'], x['fire'])
            if ref != x['minOut']: fl2.append((oid, r, x['minOut'], ref))
            rc = e.q(e.x, 'getRow', (Nat, r))[0]
            legs = [g for g in rc['legs'] if g['why'] == 'swap output']
            out = sum(g['amount'] for g in legs)
            share = ceil_div(x['minOut'] * x['used'], x['input']) if x['input'] else x['minOut']
            if (x['used'] > 0 and out < share) or (x['used'] == 0 and out != 0): fl1.append((oid, r, out, share, x['used'], x['input']))
            got = 0
            want_to = BC.acct_key(acct(w.owners[o['i']], sub_to(o['i'])))
            for g in legs:
                bs = pb.get((pkey(g['token']), g['id']), [])
                if small_claim(g, bs, want_to): claims.append((oid, r, g['id'], g['amount'])); continue
                if len(bs) != 1 or bs[0]['amt'] + LEDGER_FEE != g['amount'] or bs[0]['to'] != want_to or BC.acct_key(g['to']) != want_to:
                    lg.append((oid, r, g['id'], g['state'], g['amount'], [(b['i'], b['amt']) for b in bs]))
                else: got += bs[0]['amt']
            if x['used'] > 0 and got < share: below_net += 1
    res['SO-2 a'] = {'executions': n_exec, 'proof 1: output below its minimum (prorated to the input used)': len(fl1),
                     'proof 2: minOut differs from the independent floor': len(fl2), 'proof 2: swap-output legs not paid once, exactly, to `to`': len(lg),
                     'information: executions whose ledger-received amount alone (net of the ledger fee) is below the minimum': below_net,
                     'swap-output legs at or below the ledger fee, held as claims to `to`': len(claims), 'claims': claims[:10],
                     'samples': [fl1[:5], fl2[:5], lg[:5]]}
    res['SO-2 a']['pass'] = n_exec > 0 and not fl1 and not fl2 and not lg
    twice_paid = [k for k, bs in pb.items() if len(bs) > 1]
    books_bad = sum(1 for f in wk.findings if f.startswith('books differ'))
    res['SO-3 a'] = {'orders': len(wk.orders), 'rows not one per firing': len(two_rows), 'firings lost while the order stayed open': len(lost),
                     'information: last firings not executed, the order having ended first': len(unexec), 'lost samples': lost[:10], 'not executed samples': unexec[:10], 'conservation differs': len(bad_cons),
                     'row sums differ from the order totals': len(bad_sum), 'DCA slices differ': len(slice_bad),
                     'books differ from the ledgers (steps and calls)': books_bad, 'payouts paid twice': len(twice_paid),
                     'final reading differs from the last recorded': len(stale),
                     'samples': [two_rows[:5], bad_cons[:5], bad_sum[:5], slice_bad[:5], stale[:5]]}
    res['SO-3 a']['pass'] = not two_rows and not lost and not bad_cons and not bad_sum and not slice_bad and not twice_paid and not stale and books_bad == 0
    # SO-6, the walk part: escrow equals the orders' left once nothing is executing
    bc = e.books_check()
    need = {}
    for v in final.values():
        if not v['state'].startswith('ended'): need[pkey(v['tokenIn'])] = need.get(pkey(v['tokenIn']), 0) + v['left']
    # an execution still open holds its reserve and the input its round has not used: the carry's left, or all of
    # its input before its first fill; once committed, only the reserve (settled when the row is)
    open_rows, inflight = 0, []
    held = {}   # output held in escrow for carried rows (carry-once), per output token
    for r, x in wk.xrows.items():
        if x['settled']: continue
        open_rows += 1
        k = pkey(wk.orders[x['order']]['view']['tokenIn'])
        st = e.q(e.x, 'getRow', (Nat, r))[0]['stage']
        if st.startswith('in round'):
            c = e.q(e.x, 'getCarry', (Nat, r)); part = x['reserve'] + (c[0]['left'] if c else x['input'])
            if c and c[0].get('held', 0):
                ko = pkey(wk.orders[x['order']]['view']['tokenOut'])
                need[ko] = need.get(ko, 0) + c[0]['held']; held[ko] = held.get(ko, 0) + c[0]['held']
        else: part = x['reserve']
        need[k] = need.get(k, 0) + part; inflight.append((x['order'], r, st, part))
    # escrow also holds the input of every other swap in or waiting for a round: what its carry has left, or what
    # was pulled for it before its first fill
    others = []
    for pid in w.pools:
        rd = e.q(e.x, 'getRound', (Nat, pid)); nx = e.q(e.x, 'getNextRound', (Nat, pid))
        for r in (rd[0]['orders'] if rd else []) + nx['waiting']:
            if e.q(e.x, 'standingExec', (Nat, r)): continue
            c = e.q(e.x, 'getCarry', (Nat, r))
            for pl in e.q(e.x, 'getPulls', (Nat, r)):
                k = pkey(pl['token']); part = c[0]['left'] if c else pl['amount']
                need[k] = need.get(k, 0) + part; others.append((r, pid, part))
                if c and c[0].get('held', 0):
                    a_, b_, _ = w.pools[pid]; ko = pkey(b_ if k == pkey(a_) else a_)
                    need[ko] = need.get(ko, 0) + c[0]['held']; held[ko] = held.get(ko, 0) + c[0]['held']
    esc = {k: (bc[k][3], need.get(k, 0)) for k in bc}
    res['SO-6 walk'] = {'books read': wk.books_reads, 'escrow, orders\' left (per token, at the end)': esc, 'open executions at the end': open_rows,
                        'open executions (order, row, stage, escrow part)': inflight[:20], 'other swaps in or waiting for a round (row, pool, escrow part)': others[:20], 'findings': [f for f in wk.findings if 'escrow' in f][:10]}
    res['SO-6 walk']['held output counted (per token)'] = held
    res['SO-6 walk']['pass'] = all(a == b for a, b in esc.values()) and not res['SO-6 walk']['findings'] and books_bad == 0
    res['harness findings'] = wk.findings[:50]
    res['drain end'] = getattr(wk, 'drain_end', None)
    res['harness findings count'] = len(wk.findings)
    return res


# ---------------------------------------------------------------- SO-6: cancels, cancels while paused, expiries

def blocks_since(e, ledger, start):
    n = log_len(e, ledger)
    out = []
    for s0 in range(start, n, 1000):
        for b in e.q(ledger, 'icrc3_get_blocks_q', (GetBlocks, [{'start': s0, 'length': min(1000, n - s0)}]))['blocks']:
            v = BC.val(b['block']); tx = v.get('tx', {})
            out.append({'i': b['id'], 'amt': tx.get('amt', 0), 'to': BC.acct_of(tx.get('to')), 'from': BC.acct_of(tx.get('from')), 'memo': tx.get('memo')})
    return out


def log_len(e, ledger):
    return e.q(ledger, 'icrc3_get_blocks_q', (GetBlocks, [{'start': 0, 'length': 0}]))['log_length']


def is_pay(b): return bool(b['memo']) and len(b['memo']) == 11 and b['memo'][:2] == b'MX' and b['memo'][2] == BC.PAY


def so6_tail(w, wk, rng, n_cancel=200, n_paused=100, n_expire=50):
    e = w.e
    wk.phase = 'so6'
    res = {'cancels': 0, 'paused cancels': 0, 'expiries': 0}
    bad = []
    led_of = {l.to_str(): l for l in e.ledgers}
    owners = {u.to_str() for u in w.owners}

    def one_cancel(oid, paused):
        o = wk.orders[oid]; u = w.owners[o['i']]
        v0 = get(e, oid)
        tok = pkey(v0['tokenIn'])
        n0 = {k: log_len(e, l) for k, l in led_of.items()}
        r = cancel(e, u, oid)
        e.run(4)
        wk.books('a cancel' + (' while paused' if paused else ''))
        if 'ok' not in r: bad.append((oid, 'cancel refused', str(r)[:120])); return False
        new = {k: blocks_since(e, l, n0[k]) for k, l in led_of.items()}
        mine = [b for b in new[tok] if b['to'] == (u.to_str(), sub_from(o['i'])) and is_pay(b)]
        default = [b for k in new for b in new[k] if b['to'] == (u.to_str(), b'')]
        if v0['left'] > 0 and (len(mine) != 1 or mine[0]['amt'] != v0['left'] - LEDGER_FEE):
            bad.append((oid, 'from did not receive left - fee', v0['left'], [(b['i'], b['amt']) for b in mine]))
        if default: bad.append((oid, 'the default account received', [(b['i'], b['amt']) for b in default]))
        v1 = get(e, oid)
        if not v1['state'].startswith('ended'): bad.append((oid, 'not ended after its cancel', v1['state']))
        o['view'] = v1
        wk.ends.append({'id': oid, 'sec': w.sec, 'run_next': wk.run_seq, 'state': v1['state']})
        return True

    def candidates():
        c = sorted(oid for oid, o in wk.orders.items() if o['view']['state'] == 'active' and oid not in wk.watch)
        rng.shuffle(c); return c
    for oid in candidates()[:n_cancel]: res['cancels'] += one_cancel(oid, False)
    wk.step(5)
    e.call(GOV, e.x, 'dao_pause', (Bool, True)); e.run(2)
    for oid in candidates()[:n_paused]: res['paused cancels'] += one_cancel(oid, True)
    e.call(GOV, e.x, 'dao_pause', (Bool, False)); e.run(2)
    wk.step(5)
    # 50 orders with a 1-day life, from owners with room, on triggers that do not fire
    opened = {}
    for v in all_orders(w).values():
        if not v['state'].startswith('ended'): opened[pkey(v['owner'])] = opened.get(pkey(v['owner']), 0) + 1
    room = [i for i, u in enumerate(w.owners) if opened.get(u.to_str(), 0) < w.st['maxStandingPerOwner']]
    rng.shuffle(room)
    pids = sorted(w.pools)
    exp = []
    for i in room[:n_expire]:
        pid = rng.choice(pids); t0, t1, _ = w.pools[pid]
        oid = wk.place(i, pid, t0, rng.randrange(10 ** 7, 10 ** 8), kind_limit(sqrt_at(wk.ticks[pid] + 40_000)), True, True, life=86_400)
        if oid is not None: exp.append(oid)
    if len(exp) < n_expire: bad.append(('expiry orders placed', len(exp)))
    v_before = {oid: get(e, oid) for oid in exp}
    n0 = {k: log_len(e, l) for k, l in led_of.items()}
    wk.step(86_400 + 10)
    for _ in range(6): wk.step(5)
    new = {k: blocks_since(e, l, n0[k]) for k, l in led_of.items()}
    for oid in exp:
        o = wk.orders[oid]; u = w.owners[o['i']]; v0 = v_before[oid]; v1 = get(e, oid)
        tok = pkey(v0['tokenIn'])
        if v1['state'] != 'ended: expired': bad.append((oid, 'not expired', v1['state'])); continue
        res['expiries'] += 1
        got = [b for b in new[tok] if b['to'] == (u.to_str(), sub_from(o['i'])) and is_pay(b) and b['amt'] == v0['left'] - LEDGER_FEE]
        if not got: bad.append((oid, 'from did not receive left - fee at expiry', v0['left']))
    pb = pay_blocks(e)
    to_default = [(k, b['i']) for k, bs in pb.items() for b in bs if b['to'] and b['to'][0] in owners and b['to'][1] == b'']
    res['payouts to an owner\'s default account (whole run)'] = len(to_default)
    res['findings'] = bad[:30]
    res['findings count'] = len(bad)
    res['books findings'] = [f for f in wk.findings if f.startswith('books differ') or 'escrow' in f][:10]
    res['pass'] = not bad and not to_default and not res['books findings'] and res['cancels'] == n_cancel and \
        res['paused cancels'] == n_paused and res['expiries'] == n_expire
    return res


def save(run_dir, name, w, wk, res):
    json.dump(res, open(os.path.join(run_dir, f'{name}-result.json'), 'w'), indent=1, default=str)
    rec = {'orders': wk.orders, 'runs': wk.runs, 'pchecks': wk.pchecks, 'fires': wk.fires, 'arms': wk.arms, 'ends': wk.ends,
           'xrows': wk.xrows, 'steps': wk.steps, 'path': w.path, 'start': w.start, 'tick0': w.tick0, 'findings': wk.findings}
    with gzip.open(os.path.join(run_dir, f'{name}-record.json.gz'), 'wt') as f: json.dump(rec, f, default=str)


def walk_case(run_dir, name, seed, n_orders, pools, owners, during, steps, tail=True):
    t = time.time()
    rng, w, wk, scheduled = build_walk(seed, n_orders, pools, owners, during)
    print(f'built: {len(wk.orders)} orders on {len(w.pools)} pools ({time.time() - t:.0f}s)', flush=True)
    run_walk(rng, w, wk, scheduled, steps)
    print(f'walked: {len(wk.runs)} runs, {len(wk.fires)} fires ({time.time() - t:.0f}s)', flush=True)
    print(f'drain: {getattr(wk, "drain_end", None)}', flush=True)
    res = analyze(w, wk)
    print(json.dumps({k: v.get('pass') if isinstance(v, dict) else v for k, v in res.items()}, default=str), flush=True)
    if tail:
        res['SO-6'] = so6_tail(w, wk, rng)
        res['SO-6']['pass'] = res['SO-6']['pass'] and res['SO-6 walk']['pass']
    res['seconds'] = round(time.time() - t)
    save(run_dir, name, w, wk, res)
    print(json.dumps(res, indent=1, default=str)[:12000])
    return res


def exec_check(w, wk, oids, pb=None):
    """SO-2's proofs on the execution rows of these orders: minOut equals the independent floor, the output meets it
    (prorated to the input used), and each swap-output leg is paid once, exactly, to `to`"""
    e = w.e
    pb = pb if pb is not None else pay_blocks(e)
    out = {'executions': 0, 'below minimum': [], 'minOut differs': [], 'below the independent floor': [], 'legs': []}
    for oid in oids:
        o = wk.orders[oid]; v = get(e, oid)
        want_to = BC.acct_key(acct(w.owners[o['i']], sub_to(o['i'])))
        for r in v['rows']:
            x = e.q(e.x, 'standingExec', (Nat, r))[0]
            if not x['settled']: continue
            out['executions'] += 1
            ref = REF.floor_of(o['kind'], x['input'], o['zero'], x['fire'])
            if ref != x['minOut']: out['minOut differs'].append((oid, r, x['minOut'], ref))
            legs = [g for g in e.q(e.x, 'getRow', (Nat, r))[0]['legs'] if g['why'] == 'swap output']
            got = sum(g['amount'] for g in legs)
            if x['used'] > 0 and got < ceil_div(x['minOut'] * x['used'], x['input']): out['below minimum'].append((oid, r, got, x['minOut'], x['used']))
            if x['used'] > 0 and got < ceil_div(ref * x['used'], x['input']): out['below the independent floor'].append((oid, r, got, ref, x['used']))
            if x['used'] == 0 and got != 0: out['below minimum'].append((oid, r, got, 'paid with no input used'))
            for g in legs:
                bs = pb.get((pkey(g['token']), g['id']), [])
                if small_claim(g, bs, want_to): out.setdefault('claims', []).append((oid, r, g['id'], g['amount'])); continue
                if len(bs) != 1 or bs[0]['amt'] + LEDGER_FEE != g['amount'] or bs[0]['to'] != want_to: out['legs'].append((oid, r, g['id'], g['state']))
    return out


def received_from(w, o, pb):
    """what an order's `from` subaccount received from the exchange in its token: (sum of block amounts, blocks)"""
    tok = pkey(o['view']['tokenIn']); want = (w.owners[o['i']].to_str(), sub_from(o['i']))
    bs = [b for (t, _), lst in pb.items() if t == tok for b in lst if b['to'] == want]
    return sum(b['amt'] for b in bs), len(bs)


def before_average(w, wk, margin=20):
    """steps to `margin` seconds before the pools have an average. Price orders placed then cannot fire until the
    first check that has one, so a placement loop cannot be split by a check run between its calls"""
    target = max(w.start.values()) + w.window - margin
    assert w.sec < target, (w.sec, target)
    wk.step(target - w.sec)
    return margin + 1


def drop_ticks(p): return int(-math.log(1 - p) / LN)


def row_stage(e, r):
    v = e.q(e.x, 'getRow', (Nat, r))
    return v[0]['stage'] if v else None


def large_until_done(w, wk, u, pid, zero, amt, limit=400, settle=False):
    """one large order from u, stepped until its row leaves the round (carry fills it over rounds, at most the band a
    round): (row, steps, seconds, ticks seen at each step)"""
    r = w.swap(u, pid, zero, amt)
    assert 'ok' in r, r
    row = r['ok']['row']; t0 = w.sec; seen = []
    for k in range(limit):
        wk.step(5); seen.append(wk.ticks[pid])
        st = row_stage(w.e, row)
        if not st.startswith('in round'):
            # settle (SO-4): carry-once pays a carried order in one leg when it ends, so the order counts as done once
            # none of its legs is queued, sending or unknown
            for _ in range(60 if settle else 0):
                legs = w.e.q(w.e.x, 'getRow', (Nat, row))[0]['legs']
                if not any(l['state'].split(' ')[0] in ('queued', 'sending', 'unknown') for l in legs): break
                wk.step(5); seen.append(wk.ticks[pid])
            else:
                if settle: raise AssertionError(f'row {row}: legs not settled 60 steps after it left its round')
            return row, k + 1, w.sec - t0, seen, st
    raise AssertionError(f'row {row} still in a round after {limit} steps')


def push_amount(w, pid, zero, frac):
    """the input that takes a full-range pool's price down (zero) or up by frac, gross of the pool fee"""
    p = w.e.pool(pid); L = p.get('liquidity') or SIDE; s0 = p['sqrtPriceX96'] / Q96; fee = w.pools[pid][2] / 1e6
    if zero: s1 = s0 * math.sqrt(1 - frac); d = L * (1 / s1 - 1 / s0)
    else: s1 = s0 / math.sqrt(1 - frac); d = L * (s1 - s0)
    return int(d / (1 - fee))


def so4_world(seed, run_dir):
    rng = random.Random(seed)
    w = World(2, 1, 200, traders=2)
    wk = Walk(w); e = w.e; pid = next(iter(w.pools)); t0, t1, _ = w.pools[pid]
    for _ in range(4): wk.step(100)
    spot = wk.ticks[pid]
    stops = {}
    for j in range(100):
        pct = 0.03 + 0.07 * j / 99
        lv0 = spot - drop_ticks(pct); lv1 = spot + drop_ticks(pct)
        a = wk.place(j, pid, t0, rng.randrange(10 ** 7, 10 ** 8), kind_stop(sqrt_at(lv0), 300), True, True); stops[a] = (True, pct, lv0)
        b = wk.place(100 + j, pid, t1, rng.randrange(10 ** 7, 10 ** 8), kind_stop(sqrt_at(lv1), 300), True, False); stops[b] = (False, pct, lv1)
    for _ in range(3): wk.step(5)
    return w, wk, pid, stops, spot


def so4(run_dir):
    """SO-4: stops 3% to 10% from the price both ways; pushes of 10% and 30% each way, each undone as soon as the
    exchange takes the undoing order (carry: a large order fills at most the band a round, so a push lasts the rounds
    it needs); then the real move of 10%, held"""
    t = time.time()
    w, wk, pid, stops, spot = so4_world(20261190, run_dir)
    e = w.e; att = w.tr[0]; t0, t1, _ = w.pools[pid]
    res = {'pool fee': w.pools[pid][2], 'spot': spot, 'pushes': []}
    pushinfo = []   # A4: per push, what proof 1's three properties read
    for zero, frac in ((True, 0.10), (True, 0.30), (False, 0.10), (False, 0.30)):
        n0 = len(wk.fires); s0 = w.sec; run0 = wk.run_seq
        ab0 = (e.bal(t0, att), e.bal(t1, att)); s_start = e.pool(pid)['sqrtPriceX96']
        b0 = e.bal(t1 if zero else t0, att)
        amt = push_amount(w, pid, zero, frac)
        row, n1, sec1, seen1, st1 = large_until_done(w, wk, att, pid, zero, amt, settle=True)
        got = e.bal(t1 if zero else t0, att) - b0
        row2, n2, sec2, seen2, st2 = large_until_done(w, wk, att, pid, not zero, got)
        # the average needs one window to forget the push: watch it that long
        for _ in range(w.window // 5 + 2): wk.step(5)
        fired = [(R, oid) for R, oid, f in wk.fires[n0:] if oid in stops]
        pushinfo.append({'zero': zero, 'frac': frac, 'fired': fired, 'ab0': ab0, 'ab1': (e.bal(t0, att), e.bal(t1, att)), 's_start': s_start})
        avgs = [a for (R, p_, a) in wk.pchecks if R >= run0 and p_ == pid and a is not None]
        far = min(avgs) - spot if zero else max(avgs) - spot
        res['pushes'].append({'way': 'down' if zero else 'up', 'size': frac, 'input': amt, 'push rounds (steps)': n1, 'push seconds': sec1,
                              'push stage': st1, 'undo steps': n2, 'undo seconds': sec2, 'undo stage': st2,
                              'spot reached (ticks from the start)': (min(seen1) if zero else max(seen1)) - spot,
                              'average reached (ticks from the start)': far, 'stops fired': len(fired), 'fired': fired[:20],
                              'deepest stop the average passed (pct)': max([pct for oid, (z, pct, lv) in stops.items() if z == zero and REF.level_cond(not z, lv, spot + far)], default=None)})
    res['information: stops fired through the pushes'] = sum(p['stops fired'] for p in res['pushes'])
    # A4 proof 1: (a) every fire on a push has its level passed by the replay's average at its
    # firing check; (b) the hunter's net over each push and undo, at the start price and after adding the fired stops'
    # losses at that price (what the hunter could at most take from them), is below 0; (c) every fired stop's
    # execution fills at or above its floor (prorated to the input it used) or uses nothing and comes back
    orc = REF.Oracle(w.start[pid], w.tick0[pid])
    for sec_, tk in w.path[pid]: orc.at(sec_, tk)
    sec_of = {R: r['at'] // 10 ** 9 for R, r in wk.runs.items()}
    a_exc, b_rows, c_exc = [], [], []
    for pi in pushinfo:
        fired_set = set(pi['fired'])
        for R, oid in pi['fired']:
            z, pct, lv = stops[oid]
            av = orc.average(sec_of[R], w.window)
            if av is None or not REF.level_cond(not z, lv, av): a_exc.append({'run': R, 'order': oid, 'pct': pct, 'level': lv, 'average': av})
        s2 = pi['s_start'] * pi['s_start']
        val = lambda d0, d1: d0 + d1 * Q96 * Q96 // s2          # in token0 at the push's start price
        net = val(pi['ab1'][0] - pi['ab0'][0], pi['ab1'][1] - pi['ab0'][1])
        loss = 0
        for row, x in wk.xrows.items():
            if (x['fire']['check'], x['order']) not in fired_set: continue
            rv = e.q(e.x, 'getRow', (Nat, row))[0]
            outp = sum(l['amount'] for l in rv['legs'] if l['why'] == 'swap output')
            tin0 = pkey(wk.orders[x['order']]['view']['tokenIn']) == pkey(t0)
            used = x['used']          # the input it used; 'kept' is input the order keeps, not spent
            l_ = (used - outp * Q96 * Q96 // s2) if tin0 else (used * Q96 * Q96 // s2 - outp)
            loss += max(l_, 0)
            floor = -(-x['minOut'] * x['used'] // x['input']) if x['input'] else x['minOut']
            if x['used'] > 0 and outp < max(floor, 1): c_exc.append({'row': row, 'order': x['order'], 'used': x['used'], 'out': outp, 'floor': floor})
        b_rows.append({'way': 'down' if pi['zero'] else 'up', 'size': pi['frac'], 'hunter net': net, 'stops loss added': loss, 'sum': net + loss})
    res['proof 1 (a): fires on a push whose level the average had not passed'] = a_exc[:20]
    res['proof 1 (b): hunter net per push and undo, plus the stops\' losses'] = b_rows
    res['proof 1 (c): fired executions below their floor'] = c_exc[:20]
    res['proof 1'] = {'a': len(a_exc), 'b positive': sum(1 for b in b_rows if b['sum'] >= 0), 'c': len(c_exc)}
    # proof 2, the real move: a fresh world, the price moved 10% down and held for two windows
    w2, wk2, pid2, stops2, spot2 = so4_world(20261190, run_dir)
    run0 = wk2.run_seq
    large_until_done(w2, wk2, w2.tr[0], pid2, True, push_amount(w2, pid2, True, 0.10))
    for _ in range(2 * w2.window // 5 + 4): wk2.step(5)
    oracle = REF.Oracle(w2.start[pid2], w2.tick0[pid2])
    for sec_, tk in w2.path[pid2]: oracle.at(sec_, tk)
    sec_of = {R: r['at'] // 10 ** 9 for R, r in wk2.runs.items()}
    pool_runs = sorted(R for R, p_, a in wk2.pchecks if p_ == pid2 and R >= run0)
    fire_of = {oid: R for R, oid, f in wk2.fires if oid in stops2}
    late, wrong, reached = [], [], 0
    for oid, (z, pct, lv) in stops2.items():
        above = not z
        first = next((R for R in pool_runs if (lambda a: a is not None and REF.level_cond(above, lv, a))(oracle.average(sec_of[R], w2.window))), None)
        if first is None:
            if oid in fire_of: wrong.append((oid, pct, fire_of[oid]))
            continue
        reached += 1
        i = pool_runs.index(first)
        ok_runs = pool_runs[i:i + 2]
        if fire_of.get(oid) not in ok_runs: late.append((oid, pct, first, fire_of.get(oid)))
    res['proof 2'] = {'stops the average passed': reached, 'not fired within two checks': late[:20], 'fired though the average never passed': wrong[:20],
                      'counts': [len(late), len(wrong)]}
    res['books findings'] = [f for f in wk.findings + wk2.findings if f.startswith('books') or 'escrow' in f or 'in flight' in f or 'sending' in f][:10]
    res['pass'] = (res['proof 1'] == {'a': 0, 'b positive': 0, 'c': 0} and not late and not wrong and reached > 0
                   and not res['books findings'])
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'so4-result.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


def so5_seed(seed, with_dca, size=None):
    """gate 6's large sandwich around a known DCA slice time: the attacker's large order joins the round in the second
    before the slice is due, the slice joins it, and the attacker sells back once paid. Baseline (with_dca False): the
    same order is placed and cancelled after its first slice, so the pool's path up to the slice time is the same and
    only the slice the attacker trades around is missing"""
    rng = random.Random(seed)
    w = World(2, 1, 1, traders=2)
    wk = Walk(w); e = w.e; pid = next(iter(w.pools)); t0, t1, _ = w.pools[pid]; att = w.tr[0]
    for _ in range(4): wk.step(100)
    # a slice small enough to fill inside its own maxDeviationBps (500) on its own; the attacker's order is the larger
    slice_amt = rng.randint(50, 200) * 10 ** 8
    a = rng.randint(200, 600) * 10 ** 8
    if size is not None: a = size                       # A5: the attacker's size is swept (the slice's draw is kept)
    oid = wk.place(0, pid, t0, 2 * slice_amt, kind_dca(2, 300, 500), True, True)
    created_ns = get(e, oid)['created']
    # slice 2 is due at created + 300 s to the nanosecond; the first whole second at or after it is the check that
    # fires it (a placement is made inside a second, so this is one second past created's own second + 300)
    T = -(-(created_ns + 300 * 10 ** 9) // 10 ** 9)
    while (get(e, oid)['slicesDone'] < 1 or wk.watch) and w.sec < T - 6: wk.step(5)
    v1 = get(e, oid)
    # drawn slice times: slice 2's time is drawn in [created + 150, created + 300] and hidden, so the attacker
    # aims at the window's end (its best public guess); slice 2 may already have fired (information)
    early = not (v1['slicesDone'] == 1 and not wk.watch and len(v1['rows']) == 1)
    if not with_dca:
        assert 'ok' in cancel(e, w.owners[0], oid), 'baseline cancel'; e.run(4)
        wk.watch.add(oid)                                   # the walk reads the cancelled order again at its next step
    wk.step(T - 1 - w.sec)                              # the second before the slice is due
    b0 = [e.bal(l, att) for l in (t0, t1)]
    r = w.swap(att, pid, True, a); row = r['ok']['row']
    joined = r['ok']['stage'].startswith('in round')
    sp_open = e.q(e.x, 'getRound', (Nat, pid))[0]['openSqrt']
    wk.step(1)                                          # the slice's check (with the DCA)
    v = get(e, oid)
    slice_row = v['rows'][-1] if with_dca and len(v['rows']) >= 2 else None
    slice_stage = row_stage(e, slice_row) if slice_row is not None else None
    slice_result = e.q(e.x, 'getRow', (Nat, slice_row))[0]['result'] if slice_row is not None else None
    n = 0
    while row_stage(e, row).startswith('in round') and n < 200: wk.step(5); n += 1
    for _ in range(4): wk.step(5)
    got1 = e.bal(t1, att) - b0[1]
    r2 = w.swap(att, pid, False, got1); row2 = r2['ok']['row']
    n2 = 0
    while row_stage(e, row2).startswith('in round') and n2 < 200: wk.step(5); n2 += 1
    for _ in range(4): wk.step(5)
    b1 = [e.bal(l, att) for l in (t0, t1)]
    value = (b1[0] - b0[0]) + (b1[1] - b0[1]) * Q96 * Q96 // (sp_open * sp_open)
    out = {'seed': seed, 'with dca': with_dca, 'attacker joined a round': joined, 'attacker value at the opening price': value,
           'attacker input': a, 'slice': slice_amt, 'slice row': slice_row, 'slice stage after its check': slice_stage, 'slice result': slice_result,
           'attacker rounds (steps)': n, 'sell-back steps': n2,
           'findings': [f for f in wk.findings if f.startswith('books') or 'escrow' in f or 'sending' in f][:5]}
    if with_dca:
        x = e.q(e.x, 'standingExec', (Nat, slice_row))[0] if slice_row is not None else None
        out['slice used, minOut'] = (x['used'], x['minOut']) if x else None
        out['slice input'] = x['input'] if x else None
        out['slice output'] = sum(g['amount'] for g in e.q(e.x, 'getRow', (Nat, slice_row))[0]['legs'] if g['why'] == 'swap output') if slice_row is not None else None
    return out


def so5(run_dir):
    """A5: over 5 seeds x 8 attacker sizes from 1e10 to 1e11, the attacker's value at the
    opening price is at most 0 with the slice, and every slice fill is at or above its prorated floor. The value over
    the no-slice baseline is information."""
    t = time.time()
    res = {'runs': []}
    sizes = [10 ** 10 + k * 9 * 10 ** 10 // 7 for k in range(8)]
    for seed in range(20261191, 20261196):
        for size in sizes:
            d = so5_seed(seed, True, size); b = so5_seed(seed, False, size)
            x = d.get('slice used, minOut')
            used, mo = x if x else (0, 0)
            out = d.get('slice output') or 0
            floor_ok = used == 0 or out >= max(-(-mo * used // max(d.get('slice input') or used, 1)), 1)
            res['runs'].append({'seed': seed, 'size': size, 'value': d['attacker value at the opening price'],
                                'information: value minus baseline': d['attacker value at the opening price'] - b['attacker value at the opening price'],
                                'slice used': used, 'slice output': out, 'slice floor met': floor_ok, 'joined': d['attacker joined a round'] and b['attacker joined a round'],
                                'slice in a round': (d['slice stage after its check'] or '').startswith('in round'), 'findings': d['findings'] + b['findings']})
            print(json.dumps(res['runs'][-1], default=str), flush=True)
    bad_value = [(r['seed'], r['size']) for r in res['runs'] if r['value'] > 0]
    bad_floor = [(r['seed'], r['size']) for r in res['runs'] if not r['slice floor met']]
    res['proof 1: slices not in a round'] = [(r['seed'], r['size']) for r in res['runs'] if not r['slice in a round']]
    res['proof 2 (a): runs where the attacker gained'] = bad_value
    res['proof 2 (b): slice fills below their prorated floor'] = bad_floor
    res['findings'] = [f for r in res['runs'] for f in r['findings']][:10]
    res['information (drawn slice times): runs where the slice was not in the attack\'s round'] = res.pop('proof 1: slices not in a round')
    res['pass'] = (not bad_value and not bad_floor and all(r['joined'] for r in res['runs'])
                   and not res['findings'])
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'so5-result.json'), 'w'), indent=1, default=str)
    print(json.dumps({k: v for k, v in res.items() if k != 'runs'}, indent=1, default=str))


def so5_before_a5(run_dir):
    t = time.time()
    res = {'seeds': []}
    for seed in range(20261191, 20261196):
        d = so5_seed(seed, True); b = so5_seed(seed, False)
        res['seeds'].append({'seed': seed, 'dca': d, 'baseline': b, 'value minus baseline': d['attacker value at the opening price'] - b['attacker value at the opening price']})
        print(json.dumps(res['seeds'][-1], default=str), flush=True)
    p1 = [x['seed'] for x in res['seeds'] if not (x['dca']['slice stage after its check'] or '').startswith('in round')]
    p2 = [x['seed'] for x in res['seeds'] if x['value minus baseline'] > 0]
    res['proof 1: slices not in a round'] = p1
    res['proof 2: seeds where the attacker gained over the baseline'] = p2
    res['information: attacker value at most 0 with the DCA'] = all(x['dca']['attacker value at the opening price'] <= 0 for x in res['seeds'])
    res['findings'] = [f for x in res['seeds'] for f in x['dca']['findings'] + x['baseline']['findings']][:10]
    res['pass'] = not p1 and not p2 and all(x['dca']['attacker joined a round'] and x['baseline']['attacker joined a round'] for x in res['seeds']) and not res['findings']
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'so5-result.json'), 'w'), indent=1, default=str)
    print(json.dumps({k: v for k, v in res.items() if k != 'seeds'}, indent=1, default=str))


def so2b(run_dir):
    """SO-2 (b): 40 orders on one pool, 20 #keep and 20 #refund, fire into a round that a large sale entered first"""
    t = time.time()
    w = World(2, 1, 40, traders=2, fresh=True)
    wk = Walk(w); e = w.e; pid = next(iter(w.pools)); t0, t1, _ = w.pools[pid]
    dt = before_average(w, wk)
    spot = wk.ticks[pid]
    lv = spot - off_ticks(0.005)                       # sell token0 at 0.5% below the price: due at the first check with an average
    ids = [wk.place(i, pid, t0, 3 * 10 ** 10, kind_limit(sqrt_at(lv)), i % 2 == 0, True) for i in range(40)]
    before = {oid: get(e, oid) for oid in ids}
    # the large sale joins the round first (the older row), then the check fires the 40 orders into the same round
    wk.step(dt, act=lambda: w.swap(w.tr[0], pid, True, 3 * 10 ** 11))
    fired_at = {oid: get(e, oid)['firings'] for oid in ids}
    joined = {oid: e.q(e.x, 'getRow', (Nat, get(e, oid)['rows'][0]))[0]['stage'] if get(e, oid)['rows'] else None for oid in ids}
    for _ in range(12): wk.step(5)
    run_walk_drain(w, wk)
    pb = pay_blocks(e)
    res = {'orders': len(ids), 'fired in the first step': sum(1 for v in fired_at.values() if v == 1), 'stage after firing': sorted(set(map(str, joined.values())))}
    keep_bad, refund_bad, miss = [], [], 0
    for oid in ids:
        o = wk.orders[oid]; v = get(e, oid); b = before[oid]
        xs = [e.q(e.x, 'standingExec', (Nat, r))[0] for r in v['rows']]
        if not xs or xs[0]['used'] != 0: continue
        miss += 1
        if o['keep']:
            if v['state'] != 'active' or v['left'] != b['left'] - v['used'] - v['fees'] or v['firings'] < 1: keep_bad.append((oid, v['state'], v['left'], b['left'], v['used'], v['fees']))
            got, n = received_from(w, o, pb)
            if got != 0: keep_bad.append((oid, 'from received', got))
        else:
            got, n = received_from(w, o, pb)
            rest = b['left'] - v['used'] - v['fees']
            if not v['state'].startswith('ended') or v['left'] != 0 or v['returned'] != rest or got + n * LEDGER_FEE != rest:
                refund_bad.append((oid, v['state'], v['returned'], rest, got, n))
    res['executions that missed their floor (used nothing)'] = miss
    res['proof 1: #keep orders not active with left = before - used - fee, or paid'] = keep_bad
    res['proof 1 and 2: #refund orders not ended with the whole rest returned to from'] = refund_bad
    ec = exec_check(w, wk, ids, pb)
    res['executions'] = ec['executions']
    res['proof 1: output below minimum'] = ec['below minimum'][:10]
    res['proof 2: minOut differs from the independent floor'] = ec['minOut differs'][:10]
    res['proof 2: output below the independent floor'] = ec['below the independent floor'][:10]
    res['proof 2: legs not paid once to to'] = ec['legs'][:10]
    res['books findings'] = [f for f in wk.findings if f.startswith('books') or 'escrow' in f or 'in flight' in f][:10]
    res['pass'] = (res['fired in the first step'] == 40 and miss == 40 and not keep_bad and not refund_bad and not ec['below minimum'] and
                   not ec['minOut differs'] and not ec['below the independent floor'] and not ec['legs'] and not res['books findings'])
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'so2b-result.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


def walk_rows_open(w, wk):
    """execution rows of fires up to the walk's last run that are not settled, or have a leg not paid:
    [(order, row, what)]. A row seen settled with every leg paid is not read again."""
    e, out = w.e, []
    done = wk.__dict__.setdefault('rows_done', set())
    for oid in sorted(wk.watch):
        if wk.orders[oid]['view']['fires'][-1]['check'] <= wk.walk_end_run: out.append((oid, None, 'executing'))
    for r, x in wk.xrows.items():
        if r in done or x['fire']['check'] > wk.walk_end_run: continue
        if not x['settled']: out.append((x['order'], r, 'not settled')); continue
        bad = [(g['id'], g['state']) for g in e.q(e.x, 'getRow', (Nat, r))[0]['legs'] if not (g['state'].startswith('paid') or g['state'].startswith('returned') or (g['state'] == 'claim: below the ledger fee' and g['amount'] <= LEDGER_FEE))]
        if bad: out.append((x['order'], r, bad))
        else: done.add(r)
    return out


def settled_rows_unpaid(w, wk):
    """settled execution rows (any firing) with a leg neither paid, returned nor held as a claim below the ledger
    fee: [(order, row, [(leg, state)])]. A row seen settled with every leg paid is not read again."""
    e, out = w.e, []
    done = wk.__dict__.setdefault('rows_paid', set())
    for r, x in wk.xrows.items():
        if r in done or not x['settled']: continue
        bad = [(g['id'], g['state']) for g in e.q(e.x, 'getRow', (Nat, r))[0]['legs'] if not (g['state'].startswith('paid') or g['state'].startswith('returned') or (g['state'] == 'claim: below the ledger fee' and g['amount'] <= LEDGER_FEE))]
        if bad: out.append((x['order'], r, bad))
        else: done.add(r)
    return out


def run_walk_drain(w, wk, limit=240):
    for _ in range(limit):
        ow = w.e.q(w.e.x, 'openWork')
        if not wk.watch and ow['pulls'] == 0 and ow['legs'] == 0: return
        wk.step(5)
    wk.find(f'after the drain: {len(wk.watch)} orders executing, open work {w.e.q(w.e.x, "openWork")}')


def so3b(run_dir):
    """SO-3 (b): 200 orders fire on one pool in one check at standingExecPerCheck 50; stop, upgrade to S and start
    after the first check's executions and before the second's"""
    t = time.time()
    rng = random.Random(20261129)
    w = World(2, 1, 200, traders=2, fresh=True)
    wk = Walk(w); e = w.e; pid = next(iter(w.pools)); t0, t1, _ = w.pools[pid]
    assert w.st['standingExecPerCheck'] == 50
    dt = before_average(w, wk)
    lv = wk.ticks[pid] - 100
    ids = [wk.place(i, pid, t0, rng.randrange(10 ** 7, 10 ** 8), kind_limit(sqrt_at(lv)), True, True) for i in range(200)]
    # one second at a time up to the check that fires them: the standing timer runs every second, so a longer step
    # would let a second check run (and start its executions) inside the same step
    for _ in range(dt + 10):
        wk.step(1)
        if any(wk.runs[R]['fired'] for R in wk.steps[-1]['runs']): break
    r1 = [wk.runs[R] for R in wk.steps[-1]['runs']]
    done1 = [oid for oid in ids if get(e, oid)['rows']]
    q1 = len(queue(e))
    upgrade_walk(w, wk, os.environ['XC_WASM'])
    same = wk.snap_before == wk.snap_after
    for _ in range(10): wk.step(5)
    run_walk_drain(w, wk)
    res = {'first step runs': [(x['fired'], x['pools']) for x in r1], 'executed before the upgrade': len(done1), 'queue before the upgrade': q1,
           'state equal across the upgrade': same}
    bad_rows, bad_cons, not_done = [], [], []
    for oid in ids:
        o = wk.orders[oid]; v = get(e, oid)
        if len(v['rows']) != 1 or v['firings'] != 1: bad_rows.append((oid, v['rows'], v['firings']))
        if not v['rows']: not_done.append((oid, v['state']))
        if o['total'] != v['left'] + v['used'] + v['fees'] + v['returned']: bad_cons.append(oid)
    pb = pay_blocks(e)
    twice = [k for k, bs in pb.items() if len(bs) > 1]
    ec = exec_check(w, wk, ids, pb)
    res.update({'orders': len(ids), 'proof 1: not one row per firing': bad_rows[:10], 'proof 1: no execution row': not_done[:10],
                'proof 1: conservation differs': bad_cons[:10], 'proof 2: payouts paid twice': len(twice), 'legs not paid once to to': ec['legs'][:10],
                'books findings': [f for f in wk.findings if f.startswith('books') or 'escrow' in f or 'in flight' in f][:10],
                'checks after the first': [(wk.runs[R]['fired'], wk.runs[R]['pools']) for st in wk.steps[-12:] for R in st['runs']]})
    fired_runs = sorted({f['check'] for oid in ids for f in get(e, oid)['fires']})
    res['runs the 200 fired in'] = fired_runs
    res['information: executions that came back below the floor (#keep, active again)'] = sum(1 for oid in ids if get(e, oid)['state'] == 'active')
    res['information: executions that filled'] = sum(1 for oid in ids if get(e, oid)['state'].startswith('ended: executed'))
    res['pass'] = (len(fired_runs) == 1 and len(done1) == 50 and same and not bad_rows and not not_done and not bad_cons and not twice and not ec['legs'] and not res['books findings'])
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'so3b-result.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


def so3c(run_dir):
    """SO-3 (c), on the test build standing_trap_one (XC_WASM): 4 pools fire together, one of them at fee 500"""
    t = time.time()
    rng = random.Random(20261130)
    w = World(3, 4, 40, traders=2, fresh=True)
    wk = Walk(w); e = w.e
    dt = before_average(w, wk)
    ids, by_pool = [], {}
    for k, pid in enumerate(sorted(w.pools)):
        t0, t1, fee = w.pools[pid]
        for j in range(10):
            oid = wk.place(k * 10 + j, pid, t0, rng.randrange(10 ** 7, 10 ** 8), kind_limit(sqrt_at(wk.ticks[pid] - 100)), True, True)
            ids.append(oid); by_pool.setdefault(fee, []).append((pid, oid))
    first_run = wk.run_seq
    wk.step(dt)
    for _ in range(2): wk.step(5)
    res = {'pools': {fee: len(v) for fee, v in by_pool.items()}, 'fees': sorted(w.pools[p][2] for p in w.pools)}
    stopped_bad, other_bad, came_back = [], [], []
    pb0 = pay_blocks(e)
    for pid, oid in by_pool.get(500, []):
        v = get(e, oid)
        if not v['state'].startswith('stopped: the execution failed') or v['left'] != v['total'] or v['rows']: stopped_bad.append((oid, v['state'], v['left'], v['rows']))
    for fee, lst in by_pool.items():
        if fee == 500: continue
        for pid, oid in lst:
            v = get(e, oid)
            runs = [f['check'] for f in v['fires']]
            if len(v['rows']) != 1 or v['firings'] != 1 or not runs or runs[0] > first_run + 2: other_bad.append((oid, v['state'], v['rows'], runs))
            if v['state'] == 'active': came_back.append((oid, fee))
    esc_before = {k: v[3] for k, v in e.books_check().items()}
    # the stopped orders are cancellable: each returns its whole left to `from`
    cancel_bad = []
    for pid, oid in by_pool.get(500, []):
        o = wk.orders[oid]; v0 = get(e, oid)
        n0 = log_len(e, w.pools[pid][0])
        r = cancel(e, w.owners[o['i']], oid); e.run(4)
        if 'ok' not in r: cancel_bad.append((oid, str(r)[:100])); continue
        new = [b for b in blocks_since(e, w.pools[pid][0], n0) if b['to'] == (w.owners[o['i']].to_str(), sub_from(o['i'])) and is_pay(b)]
        if len(new) != 1 or new[0]['amt'] != v0['left'] - LEDGER_FEE: cancel_bad.append((oid, v0['left'], [(b['i'], b['amt']) for b in new]))
        wk.books('a cancel')
    run_walk_drain(w, wk)
    pb = pay_blocks(e)
    twice = [k for k, bs in pb.items() if len(bs) > 1]
    res.update({'proof 1: fee-500 orders not stopped with their escrow whole': stopped_bad[:10], 'proof 1: other orders not executed once within 3 checks': other_bad[:10],
                'proof 1: stopped orders not cancellable to from': cancel_bad[:10], 'proof 2: payouts paid twice': len(twice),
                'books findings': [f for f in wk.findings if f.startswith('books') or 'escrow' in f or 'in flight' in f][:10],
                'stopped': sum(1 for _, oid in by_pool.get(500, []) if True), 'escrow before the cancels': esc_before,
                'information: executions that came back below the floor (#keep, active again), by pool fee': {f: sum(1 for _, x in came_back if x == f) for f in sorted({x for _, x in came_back})}})
    res['pass'] = 500 in by_pool and not stopped_bad and not other_bad and not cancel_bad and not twice and not res['books findings']
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'so3c-result.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


def so7_report(w, wk, name, run_dir, extra):
    res = analyze(w, wk)
    r = {'SO-7': res['SO-7 iii'], 'SO-1 proofs on this case': {k: res[k].get('pass') for k in ('SO-1', 'SO-2 a', 'SO-3 a') if k in res},
         'harness findings': wk.findings[:20]}
    runs = list(wk.runs.values())
    r['largest k (fired + re-armed + expired) in one check'] = max((x['fired'] + x['rearmed'] + x['expired'] for x in runs), default=0)
    r['largest m in one check'] = max((x['popped'] for x in runs), default=0)
    r['largest check (instructions)'] = max((x['instructions'] for x in runs), default=0)
    idle = [x['instructions'] for x in runs if x['fired'] + x['rearmed'] + x['expired'] + x['popped'] == 0]
    r['checks with k = m = 0'] = len(idle); r['largest such check'] = max(idle, default=0)
    r.update(extra)
    r['pass'] = r['SO-7']['pass'] and not [f for f in wk.findings if f.startswith('books') or 'escrow' in f or 'sending' in f]
    save(run_dir, name, w, wk, r)
    print(json.dumps(r, indent=1, default=str)[:8000])
    return r


def so7i(run_dir):
    """SO-7 (i): 10,000 limit orders in one pool (maxStandingPerPool set to 10,000 through dao_settings); checks with
    k = 0, then a move whose average sweeps the levels, up to 500 firing in a check (standingExecPerCheck 500)"""
    t = time.time()
    rng = random.Random(20261131)
    w = World(2, 1, 20, traders=2, extra={'maxStandingPerPool': 10_000, 'maxStandingPerOwner': 500, 'standingExecPerCheck': 500})
    wk = Walk(w); e = w.e; pid = next(iter(w.pools)); t0, t1, _ = w.pools[pid]
    for _ in range(4): wk.step(100)
    spot = wk.ticks[pid]
    for j in range(10_000):
        wk.place(j % 20, pid, t0, rng.randrange(10 ** 6, 10 ** 7), kind_limit(sqrt_at(spot + 1 + j // 30)), True, True)
        if j % 1000 == 999: print(f'  placed {j + 1} ({time.time() - t:.0f}s)', flush=True)
    for _ in range(20): wk.step(5)                     # k = 0 checks with every order waiting
    idle_end = wk.run_seq
    large_until_done(w, wk, w.tr[0], pid, False, push_amount(w, pid, False, 0.06))
    for _ in range(150):
        wk.step(5)
        if not any(not v['view']['state'].startswith('ended') for v in wk.orders.values()) and not wk.watch: break
    wk.phase = 'drain'; wk.walk_end_run = wk.run_seq - 1
    run_walk_drain(w, wk)
    ended = sum(1 for v in wk.orders.values() if v['view']['state'].startswith('ended'))
    so7_report(w, wk, 'so7i', run_dir, {'orders': len(wk.orders), 'ended': ended, 'idle checks before the move end at run': idle_end,
                                        'seconds': round(time.time() - t)})


def so7ii(run_dir):
    """SO-7 (ii), as read in docs/TESTS.md: 10,000 trailing orders on one pool (fee 10000), two placed each
    second while the average falls about a tick a second, so each pair is a group of its own; the price is then
    raised above every group, the exchange paused for one window and resumed, so one check pops every group the
    average passed meanwhile"""
    t = time.time()
    w = World(2, 3, 20, traders=2, extra={'maxStandingPerPool': 10_000, 'maxStandingPerOwner': 500})
    wk = Walk(w); e = w.e
    pid = next(p for p, v in w.pools.items() if v[2] == 10_000); t0, t1, _ = w.pools[pid]
    for _ in range(4): wk.step(100)
    trader = w.tr[1]
    def avg(): return average(e, pid)['tick']   # getAverage answers a record; the case compares ticks
    # the spot about 300 ticks below the average, so the average falls about a tick a second
    while wk.ticks[pid] > avg() - 300: wk.step(5, act=lambda: w.swap(trader, pid, True, 10 ** 10))
    n = 0
    while n < 10_000:
        def act():
            a = avg()
            if wk.ticks[pid] > a - 300: w.swap(trader, pid, True, 10 ** 9)
        wk.step(1, act=act)
        for _ in range(2):
            wk.place(n % 20, pid, t0, 10 ** 6, kind_trailing(5000, 0), True, True); n += 1
        if n % 1000 == 0: print(f'  placed {n}, average {avg()} ({time.time() - t:.0f}s)', flush=True)
    groups = len(trail(e, pid, True))
    hi = max(g[0] for g in trail(e, pid, True))
    target = hi + 200 - wk.ticks[pid]
    up_frac = 1 - 1 / math.exp(target * LN)
    run_push = wk.run_seq
    large_until_done(w, wk, w.tr[0], pid, False, push_amount(w, pid, False, up_frac))
    pops_during_push = sum(r['popped'] for R, r in wk.runs.items() if R >= run_push)
    left_groups = len(trail(e, pid, True))
    e.call(GOV, e.x, 'dao_pause', (Bool, True)); e.run(2)
    for _ in range(w.window // 5 + 2): wk.step(5)
    e.call(GOV, e.x, 'dao_pause', (Bool, False)); e.run(2)
    run_resume = wk.run_seq
    for _ in range(6): wk.step(5)
    resume = [r for R, r in wk.runs.items() if R >= run_resume]
    first = max(resume, key=lambda r: r['popped']) if resume else {}
    fired = sum(1 for v in wk.orders.values() if v['view']['fires'])
    wk.phase = 'drain'; wk.walk_end_run = wk.run_seq - 1
    so7_report(w, wk, 'so7ii', run_dir, {'orders': len(wk.orders), 'groups formed': groups, 'groups popped during the push': pops_during_push,
                                         'groups left at the pause': left_groups, 'the resume check': first, 'orders fired': fired,
                                         'seconds': round(time.time() - t)})


def final_state(w):
    e = w.e
    return {'stateText': e.state_text() if hasattr(e, 'state_text') else e.q(e.x, 'stateText'), 'orders': {k: json.dumps(v, default=str, sort_keys=True) for k, v in all_orders(w).items()},
            'rings': {pid: ring(e, pid) for pid in w.pools}}


def so8(run_dir):
    """SO-8 within S: the SO-1 walk twice with the same seed, once plain and once with stop, upgrade to S and start at
    step 720"""
    so8_case(run_dir, (20261128, 10_000, 30, 200, 2_000), 1_440, 720)


def so8diag(run_dir):
    """the same on the diagnostic walk (plants on a reduced case, as read in docs/TESTS.md)"""
    so8_case(run_dir, (7, 400, 3, 20, 100), 240, 120)


def so8_case(run_dir, build, steps, at):
    t = time.time()
    out = {}
    for name, up in (('plain', None), ('upgraded', at)):
        rng, w, wk, scheduled = build_walk(*build)
        run_walk(rng, w, wk, scheduled, steps, upgrade_at=up, wasm=os.environ['XC_WASM'])
        out[name] = (w, wk, final_state(w))
        print(f'{name}: {len(wk.runs)} runs, {len(wk.fires)} fires ({time.time() - t:.0f}s)', flush=True)
    wk = out['upgraded'][1]
    b, a = wk.snap_before, wk.snap_after
    diff1 = {k: (k in b and k in a and b[k] == a[k]) for k in ('orders', 'rings', 'trails', 'queue')}
    fp, fu = out['plain'][2], out['upgraded'][2]
    diff2 = {k: fp[k] == fu[k] for k in fp}
    od = [k for k in fp['orders'] if fp['orders'][k] != fu['orders'].get(k)][:10]
    res = {'proof 1: equal across the upgrade': diff1, 'proof 2: the two runs end equal': diff2, 'orders that differ': od,
           'runs': [len(out['plain'][1].runs), len(wk.runs)], 'fires': [len(out['plain'][1].fires), len(wk.fires)],
           'harness findings': (out['plain'][1].findings + wk.findings)[:20]}
    # A6: proof 1 exact; proof 2 runs SO-1's proofs, SO-3 (a) and the SO-6 walk checks on
    # the upgraded walk (0 findings), and its counts of orders, fires and ended orders must equal the plain walk's.
    # The end-state equality above is information.
    an = {nm: analyze(out[nm][0], out[nm][1]) for nm in out}
    counts = lambda k: {'orders': len(k.orders), 'fires': len(k.fires), 'ended': len(k.ends)}
    cp, cu = counts(out['plain'][1]), counts(wk)
    au = an['upgraded']
    p2 = {'SO-1': au['SO-1'].get('pass'), 'SO-3 a': au['SO-3 a'].get('pass'), 'SO-6 walk': au['SO-6 walk'].get('pass'),
          'counts plain': cp, 'counts upgraded': cu,
          # orders and ended orders must be equal; the fire count is reported for both walks
          'counts equal': cp['orders'] == cu['orders'] and cp['ended'] == cu['ended'],
          'information: fires (plain, upgraded)': (cp['fires'], cu['fires']),
          'plain walk (information)': {k: an['plain'][k].get('pass') for k in ('SO-1', 'SO-3 a', 'SO-6 walk')}}
    res['proof 2 (A6): the upgraded walk is as correct as the plain one'] = p2
    res['information: proof 2 as first written, the two runs end equal'] = res.pop('proof 2: the two runs end equal')
    res['pass'] = (all(diff1.values()) and p2['SO-1'] is True and p2['SO-3 a'] is True and p2['SO-6 walk'] is True and p2['counts equal']
                   and not [f for f in res['harness findings'] if f.startswith('books') or 'escrow' in f or 'sending' in f])
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'so8-result.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


def dca_return(run_dir):
    """A DCA slice that comes back after the order has moved on (docs/TESTS.md, the fix after SO-1 run 1).
    Slice 1 (1.5e11 on the fee-500 pool, maxDeviationBps 5000) is carried round after round until its deadline
    (defaultDeadlineSec 305) and comes back with #keep, after slice 2 (due 300 s after slice 1) has fired.
      DCA_RETURN=keep: thirty-two scheduled swaps on the other pool, due 10 s before slice 2, hold the fired queue
        (standingExecPerCheck 1), so slice 2 is still waiting fired when slice 1 comes back. Slice 2 must keep its
        turn: one row for each firing, and the slice after it due 300 s after slice 2's time.
      DCA_RETURN=stop: on a test build that traps every DCA execution after an order's first, slice 2 traps and
        stops the order before slice 1 comes back. The order must stay stopped, fire no more, and cancel whole."""
    mode = os.environ.get('DCA_RETURN', 'keep')
    t = time.time()
    w = World(2, 2, 6, traders=1, extra={'standingExecPerCheck': 1})   # owners 1 to 5 hold the blockers (drawn slice times)
    e = w.e
    e.set_settings(defaultDeadlineSec=305)
    w.sec = e.now() // 10 ** 9 + 1
    wk = Walk(w)
    pid = next(p for p, v in w.pools.items() if v[2] == 500); other = next(p for p in w.pools if p != pid)
    for _ in range(w.window // 5 + 2): wk.step(5)
    SL, N = 15 * 10 ** 10, 3
    x = wk.place(0, pid, w.pools[pid][0], SL * N, kind_dca(N, 300, 5000), True, True)
    assert x is not None, wk.findings
    created = wk.orders[x]['created']
    if mode == 'keep':
        for b_ in range(200):   # drawn slice times: they hold the queue across slice 2's whole window and past slice 1's return
            assert wk.place(1 + b_ % 5, other, w.pools[other][0], 10 ** 8, kind_at(created + 140 * 10 ** 9, 5000), True, True) is not None, wk.findings
    log = []
    def look():
        v = get(e, x)
        r1 = e.q(e.x, 'standingExec', (Nat, v['rows'][0]))[0] if v['rows'] else None
        log.append({'sec': w.sec, 'state': v['state'], 'slicesDone': v['slicesDone'], 'nextAt': opt(v['nextAt']), 'rows': list(v['rows']),
                    'firings': v['firings'], 'fires': [f['at'] for f in v['fires']], 'left': v['left'], 'slice1 settled': bool(r1 and r1['settled'])})
    look()
    while w.sec * 10 ** 9 < created + 700 * 10 ** 9:
        wk.step(5); look()
    back = next((i for i, l in enumerate(log) if l['slice1 settled']), None)
    res = {'mode': mode, 'order': x, 'created': created, 'slice 1 came back at': back is not None and log[back]['sec'], 'harness findings': wk.findings[:20]}
    if back is None:
        res['setup reached'] = False; res['pass'] = False
    else:
        before, after = log[back - 1], log[back]
        res['before the return'] = before; res['at the return'] = after
        v = get(e, x)
        rows = v['rows']; xs = {r: e.q(e.x, 'standingExec', (Nat, r))[0] for r in rows}
        fire_at = [f['at'] for f in v['fires']]
        row_fire = [xs[r]['fire']['at'] for r in rows]
        res['fires (ns)'] = fire_at; res['rows and the fire each ran'] = list(zip(rows, row_fire))
        if mode == 'keep':
            res['setup reached'] = before['firings'] == 2 and len(before['rows']) == 1
            res['state when slice 1 came back'] = after['state']
            res['fires with no row'] = [f for f in fire_at if f not in row_fire]
            res['rows for one fire'] = len(row_fire) - len(set(row_fire))
            s2 = next((l for l in log if len(l['rows']) >= 2), None)
            def due_of(r_):
                d_ = xs[r_].get('due'); return d_[0] if isinstance(d_, list) and d_ else (d_ if isinstance(d_, int) else None)
            due2 = due_of(rows[1]) if len(rows) >= 2 else None; due3 = due_of(rows[2]) if len(rows) >= 3 else None
            res['slice 2 due (ns)'] = due2; res['slice 3 due (ns)'] = due3
            res['slice 3 window (ns)'] = due2 and [due2 + 150 * 10 ** 9, due2 + 300 * 10 ** 9]
            # the design times the slice at max(base - d, now): past its base only when slice 2 executed after it, and then
            # within 30 s of that execution (the time of the draw)
            exec2 = next((l['sec'] for l in log if len(l['rows']) >= 2), None)
            base3 = due2 and due2 + 300 * 10 ** 9
            res['slice 2 executed (s)'] = exec2
            in_window = due3 is not None and due2 is not None and due2 + 150 * 10 ** 9 <= due3 <= base3
            clamped = (due3 is not None and base3 is not None and due3 > base3 and exec2 is not None and exec2 * 10 ** 9 > base3
                       and due3 <= (exec2 + 30) * 10 ** 9)
            res['slice 3 due: in its window, or clamped to the draw'] = 'window' if in_window else ('clamped' if clamped else 'neither')
            res['pass'] = (res['setup reached'] and after['state'] == 'fired' and not res['fires with no row'] and res['rows for one fire'] == 0
                           and (in_window or clamped))
        else:
            res['setup reached'] = before['state'].startswith('stopped') and len(before['rows']) == 1
            after_back = log[back:]
            res['states after the return'] = sorted({l['state'] for l in after_back})
            res['fires after the stop'] = [f for f in fire_at if f > created + 300 * 10 ** 9 + 60 * 10 ** 9]
            res['pass'] = res['setup reached'] and all(l['state'].startswith('stopped') for l in after_back) and not res['fires after the stop']
        # the order ends whole: cancel, the rows still out come back, and every unit is accounted for
        c = cancel(e, w.owners[0], x); res['cancel'] = str(c)[:200]
        for _ in range(100):
            wk.step(5)
            v = get(e, x)
            if all(e.q(e.x, 'standingExec', (Nat, r))[0]['settled'] for r in v['rows']) and v['state'].startswith('ended'): break
        v = get(e, x)
        res['end'] = {k: v[k] for k in ('state', 'left', 'used', 'fees', 'returned', 'slicesDone', 'firings')}
        res['conservation'] = SL * N == v['left'] + v['used'] + v['fees'] + v['returned']
        wk.quiet(); wk.books('the end')
        res['harness findings'] = wk.findings[:20]
        res['pass'] = res['pass'] and res['conservation'] and v['state'].startswith('ended') and not wk.findings
    res['log'] = log; res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, f'dca_return-{mode}.json'), 'w'), indent=1, default=str)
    print(json.dumps({k: v for k, v in res.items() if k != 'log'}, indent=1, default=str))


def exec_burst(run_dir):
    """Executions sent in waves (docs/TESTS.md, the fix after SO-7 (i)): 1,000 limit orders fire in one check
    at standingExecPerCheck 500, its upper bound. Pass: every order has one execution row within 4 steps of the
    firing step, standingMeters counts no refused send, and nothing is left in the fired queue."""
    t = time.time()
    w = World(2, 1, 2, traders=2, extra={'maxStandingPerPool': 10_000, 'maxStandingPerOwner': 500, 'standingExecPerCheck': 500})
    wk = Walk(w); e = w.e; pid = next(iter(w.pools)); t0, t1, _ = w.pools[pid]
    for _ in range(4): wk.step(100)
    spot = wk.ticks[pid]
    ids = [wk.place(j % 2, pid, t0, 10 ** 6, kind_limit(sqrt_at(spot - 5)), True, True) for j in range(1000)]
    wk.step(5)
    per_step = []
    for _ in range(20):
        wk.step(5); per_step.append(sum(1 for oid in ids if get(e, oid)['rows']))
    m = e.q(e.x, 'standingMeters')
    states = {}
    for oid in ids:
        v = get(e, oid); k = f"{v['state'].split(' in row')[0]}, rows {len(v['rows'])}"; states[k] = states.get(k, 0) + 1
    res = {'orders': len(ids), 'with a row after each step': per_step, 'states': states, 'sends refused': m.get('sendsRefused'),
           'last refusal': m.get('lastRefusal'), 'queued at the end': len(queue(e)), 'harness findings': wk.findings[:10]}
    res['pass'] = (len(per_step) >= 4 and per_step[3] == len(ids) and m.get('sendsRefused') == 0 and res['queued at the end'] == 0
                   and not [f for f in wk.findings if f.startswith('books') or 'escrow' in f])
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'exec_burst.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


def so1(run_dir):
    walk_case(run_dir, 'so1', 20261128, 10_000, 30, 200, 2_000, 1_440)


def diag(run_dir):
    walk_case(run_dir, 'diag', int(sys.argv[3]) if len(sys.argv) > 3 else 7, 400, 3, 20, 100, 240)


"""docs/TESTS.md, DCA slice times: slice times drawn from raw_rand.
  python3 test/py/standing.py draw_once <run_dir>        (added to standing.py by stage/apply_a20_tests.py)
Three DCA orders of 4 slices, interval 300 s (j = 150 s), on the walk's pools; the walk steps 5 s at a time until
each has executed its 4 slices or ended.
  (1) each executed slice's due (standingExec.due) lies in [base - j, base], base = the previous slice's due + I
  (2) while a drawn slice waits, getStanding shows nextAt null
  (3) each slice fires at the first standing check at or after its due: fire.at - due < 20 s
  (4) the draws spread: across the orders' slices at least one is due before its base"""


def draw_once(run_dir):
    t = time.time()
    w = World(2, 2, 3, traders=1)
    e = w.e; wk = Walk(w)
    for _ in range(w.window // 5 + 2): wk.step(5)
    pids = list(w.pools)
    orders = []
    for i in range(3):
        pid = pids[i % len(pids)]
        x = wk.place(i, pid, w.pools[pid][0], 4 * 10 ** 9, kind_dca(4, 300, 5000), True, True)
        if x is None: raise AssertionError(f'placement refused: {wk.findings[-1:]}')
        orders.append(x)
    I, J = 300 * 10 ** 9, 150 * 10 ** 9
    shown, f2 = [], []
    for _ in range(400):
        wk.step(5)
        for x in orders:
            v = get(e, x)
            if v['slicesDone'] >= 1 and v['state'] == 'active' and v['slicesDone'] < 4 and opt(v['nextAt']) is not None:
                shown.append((x, v['slicesDone'], opt(v['nextAt'])))
        if all(get(e, x)['state'].startswith('ended') for x in orders): break
    f1, f3, spread = [], [], 0
    rec = {}
    for x in orders:
        v = get(e, x)
        xs = [e.q(e.x, 'standingExec', (Nat, r))[0] for r in v['rows']]
        dues = [opt(xx.get('due')) for xx in xs]
        rec[x] = {'state': v['state'], 'dues': dues, 'fires': [xx['fire']['at'] for xx in xs]}
        for k in range(1, len(dues)):
            base = dues[k - 1] + I
            if dues[k] is None or not (base - J <= dues[k] <= base): f1.append((x, k, dues[k], base))
            elif dues[k] < base: spread += 1
        for k, xx in enumerate(xs):
            if dues[k] is not None and not (0 <= xx['fire']['at'] - dues[k] < 20 * 10 ** 9): f3.append((x, k, dues[k], xx['fire']['at']))
    res = {'orders': rec, '(1) due outside its window': f1, '(2) nextAt shown while a drawn slice waits': shown[:20],
           '(3) fired more than 20 s after its due': f3, '(4) slices due before their base': spread,
           'slices': sum(len(r['dues']) for r in rec.values()), 'harness findings': wk.findings[:10]}
    res['pass'] = not f1 and not shown and not f3 and spread >= 1 and not wk.findings
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'draw_once-result.json'), 'w'), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str)[:4000])


def pending_draws(run_dir):
    """DCA draws across an upgrade (docs/TESTS.md, SO-8 (c)): pending DCA draws survive an upgrade. Two runs of
    the same case, A without and B with an upgrade in the second the slice-1 returns are seen. 8 DCA orders of 2
    slices (300 s, j = 150 s), slice 1 carried to its deadline (305 s) and returned #keep after slice 2 has fired:
    the keep draws a replacement with base = return + 300 s. Pending at the upgrade = the replacement's due differs
    between A and B. Pass: in B every pending order's replacement executes with its due in [base - j, base] and fires
    within 20 s of it; the same in A for every returned order; at least 5 pending."""
    t = time.time()
    I, J = 300 * 10 ** 9, 150 * 10 ** 9

    def one(upgrade):
        w = World(2, 2, 6, traders=1)
        e = w.e
        e.set_settings(defaultDeadlineSec=305)
        w.sec = e.now() // 10 ** 9 + 1
        wk = Walk(w)
        pid = next(p for p, v in w.pools.items() if v[2] == 500)
        for _ in range(w.window // 5 + 2): wk.step(5)
        orders = []
        for i in range(8):
            x = wk.place(i % 6, pid, w.pools[pid][0], 2 * 15 * 10 ** 10, kind_dca(2, 300, 5000), True, True)
            assert x is not None, wk.findings
            orders.append(x)
        created = wk.orders[orders[0]]['created']

        def returned(x):
            v = get(e, x)
            if not v['rows']: return False
            r1 = e.q(e.x, 'standingExec', (Nat, v['rows'][0]))[0]
            return bool(r1['settled'] and r1['kept'] > 0)
        while w.sec * 10 ** 9 < created + 290 * 10 ** 9: wk.step(5)
        ret_sec, back = None, []
        for _ in range(240):
            wk.step(1)
            back = [x for x in orders if returned(x)]
            if back: ret_sec = w.sec; break
        if ret_sec is None: return {'returns seen': False, 'findings': wk.findings[:10]}
        if upgrade: upgrade_walk(w, wk, os.environ['XC_WASM'])
        while w.sec < ret_sec + 700: wk.step(5)
        out = {}
        for x in back:
            v = get(e, x)
            xs = [e.q(e.x, 'standingExec', (Nat, r))[0] for r in v['rows']]
            rep = None
            for xx in xs[1:]:
                if xx['fire']['at'] > ret_sec * 10 ** 9: rep = xx; break
            out[x] = {'state': v['state'], 'slicesDone': v['slicesDone'], 'rows': len(xs),
                      'replacement due': rep and opt(rep['due']), 'replacement fire': rep and rep['fire']['at']}
        return {'returns seen': True, 'return second': ret_sec, 'returned': back, 'orders': out, 'findings': wk.findings[:10]}

    A = one(False); B = one(True)
    res = {'A': A, 'B': B}
    if not (A.get('returns seen') and B.get('returns seen')) or A['return second'] != B['return second'] or A['returned'] != B['returned']:
        res['setup reached'] = False; res['pass'] = False
    else:
        r = A['return second'] * 10 ** 9
        lo, hi = r + I - J, r + 10 ** 9 + I
        def ok(o):
            d, f = o['replacement due'], o['replacement fire']
            return d is not None and lo <= d <= hi and f is not None and 0 <= f - d < 20 * 10 ** 9
        pending = [x for x in A['returned'] if A['orders'][x]['replacement due'] != B['orders'][x]['replacement due']]
        res['setup reached'] = True
        res['window (ns)'] = [lo, hi]
        res['pending at the upgrade'] = pending
        res['B: pending orders outside the line'] = [(x, B['orders'][x]) for x in pending if not ok(B['orders'][x])]
        res['A: returned orders outside the line'] = [(x, A['orders'][x]) for x in A['returned'] if not ok(A['orders'][x])]
        res['harness findings'] = A['findings'] + B['findings']
        res['pass'] = (len(pending) >= 5 and not res['B: pending orders outside the line'] and not res['A: returned orders outside the line']
                       and not res['harness findings'])
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'pending_draws-result.json'), 'w'), indent=1, default=str)
    print(json.dumps({k: v for k, v in res.items() if k not in ('A', 'B')}, indent=1, default=str)[:3000])


if __name__ == '__main__':
    case, run_dir = sys.argv[1], sys.argv[2]
    os.makedirs(run_dir, exist_ok=True)
    globals()[case](run_dir)
