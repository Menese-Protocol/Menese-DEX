"""Gate 1: reserves (pass line in docs/TESTS.md). PocketIC.

12 listed tokens (9 honest, 2 lying on 20% of their calls in every gate 8 mode, 1 refusing every payout),
50 pools at all three fee levels, 10 launches (4 run to graduation), 1,000,000 seeded operations in 50 parts
of 20,000 on one PocketIC.
Proof 1, after every operation (once the exchange's calls for it are answered): books = ledger balance per
token, every pool audit holds, no reply is a trap.
Proof 2, every 10,000 operations and at the end: per pool, v3ref.py amounts of every position at the price
plus their uncollected fees plus the DAO's part fit in the reserves; per launch, curveref.py rebuilds the
curve from its buys and sells and matches the exchange; the ledgers' blocks match the journal (the same
rules as blockcheck.py, read incrementally; the full blockcheck.py runs once at the end).
  python3 test/py/gate1.py <run_dir> [parts=50] [ops_per_part=20000] [seed=20261126]"""
import json, os, random, re, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from gate_g import *
import blockcheck as BC
import curveref as CR
import v3ref as R
from launchx import opening_with_removal

E = 10 ** 8
FEE = 10_000
MODES = [{'rejectBefore': None}, {'applyThenReject': None}, {'applyThenErr': None}, {'okWithoutApply': None}, {'dupLie': None},
         {'errBusy': None}, {'delay': 3}, {'errGeneric': None}, {'applyThenFalseErr': None}]
METHODS = ['icrc2_transfer_from', 'icrc1_transfer', 'icrc3_get_blocks']
SPACING = {500: 10, 3000: 60, 10000: 200}
N_POOLS, N_LAUNCHES, N_GRAD = 50, 10, 4
PROOF2_EVERY = 10_000
MIN_POSITION = 1_000      # each token's smallest position; op_refused's adds put in at most 50 units of each
LIMIT_DF_GB, LIMIT_TASKS = 100, 5400
P1, P2, NOTES = [], [], []


def f1(x):
    P1.append(x[:400]); print('  P1', x[:300], flush=True)


def f2(x):
    P2.append(x[:400]); print('  P2', x[:300], flush=True)


def box_ok():
    st = os.statvfs(ROOT)
    free = st.f_bavail * st.f_frsize / 1e9
    tasks = int(subprocess.run('ps -eLf | wc -l', shell=True, capture_output=True, text=True).stdout.strip() or 0)
    return free >= LIMIT_DF_GB and tasks <= LIMIT_TASKS, free, tasks


def wait_for_box(keep=None):
    """the box limits: heavy work holds (PocketIC state stays in memory) until they are back. The PocketIC server
    shuts down 60 s after its last operation (pocket-ic-server --ttl, default 60), so while holding, keep() (a read
    of the instance's time) runs every 20 s"""
    ok, free, tasks = box_ok()
    while not ok:
        NOTES.append(f'held for the box limits: {free:.0f} GB free, {tasks} tasks')
        print(f'  HOLD: {free:.0f} GB free, {tasks} tasks', flush=True)
        for _ in range(3):
            time.sleep(20)
            if keep: keep()
        ok, free, tasks = box_ok()


# ── the world ────────────────────────────────────────────────────────────────────────────────────────────

class World:
    def __init__(self, seed):
        self.rng = rng = random.Random(seed)
        self.users = [who(1000 + i) for i in range(40)]
        self.e = e = GEnv(self.users, ntokens=12)
        self.T = e.ledgers                                   # sorted; T[0] is the launch quote token (honest)
        order = list(range(1, 12)); rng.shuffle(order)
        self.hostile = [self.T[order[0]], self.T[order[1]]]
        self.refusing = self.T[order[2]]
        self.noallow = self.users[-1]
        self.unlisted = e.extra_ledger('UNL')
        self.pools = {}        # pid -> {t0, t1, fee, sp}
        self.positions = {}    # position id -> owner (every position the exchange made: the test's and the launches')
        self.launches = {}     # lid -> {'model': Curve, 'orders': [(row, gross, minOut)], 'stage', 'grad': bool}
        self.round_rows = {}   # row -> owner, large orders waiting in a round
        self.approved = set()  # (user, launch ledger)
        self.last_total = {}   # token -> books total at its last check against the ledger
        self.ops = 0
        self.counts = {}

    def call(self, u, m, *tv, most=400):
        """submit, then run PocketIC (time held) until the reply; a reject or trap is a proof 1 finding"""
        e = self.e
        msg = e.submit(u, e.x, m, *tv)
        for _ in range(most):
            e.run(1)
            st = e.status(msg)
            if st is not None: break
        else:
            f1(f'op {self.ops} {m}: no reply after {most} rounds'); return None
        if isinstance(st, dict) and 'reject' in st:
            f1(f'op {self.ops} {m}: reply is a trap or reject: {st["reject"][:200]}'); return None
        return st

    def quiet(self, most=300):
        """run PocketIC with time held until no ledger call of the exchange is in flight"""
        for k in range(most):
            if all(b['inFlight'] == 0 for b in self.e.q(self.e.x, 'books')): return True
            self.e.run(1)
        return False

    def tokens(self):
        return [pstr(b['token']) for b in self.e.q(self.e.x, 'books')]


# Diagnostic only, off unless set: GATE1_PROBE=n reads stateText as a query every n ops and
# writes whether it answered and its size; GATE1_STOP_AT=n ends the run after op n (the end checks still run).
PROBE = int(os.environ.get('GATE1_PROBE', '0'))
STOP_AT = int(os.environ.get('GATE1_STOP_AT', '0'))


PROBE_REF = os.environ.get('GATE1_PROBE_REF') == '1'
PROBES = {'n': 0, 'page_failures': 0, 'mismatches': 0, 'largest_page': 0, 'whole_refused_from': None}


def probe_state_text(w):
    """SJ-2: every page at take 200 answers; with GATE1_PROBE_REF=1 (the reference build), SJ-1: the pages equal
    stateText byte for byte while stateText answers"""
    e = w.e; PROBES['n'] += 1
    pages, largest = [], 0
    try:
        for k in range(6):
            after = []
            while True:
                r = e.q(e.x, 'stateTextPage', (Nat, k), (Opt(Nat), after), (Nat, 200))
                pages.append(r['text']); largest = max(largest, len(r['text'].encode()))
                if not r['next']: break
                after = [r['next'][0]]
        st = 'every page answered'
    except Exception as ex:
        PROBES['page_failures'] += 1
        st = 'a page refused at the limit' if 'exceeded the limit' in str(ex) else f'a page error: {str(ex)[:120]}'
        f1(f'op {w.ops}: stateTextPage: {st}')
    PROBES['largest_page'] = max(PROBES['largest_page'], largest)
    line = f'  PROBE op {w.ops}: pages {st}, {len(pages)} pages, largest {largest} bytes, total {sum(len(p.encode()) for p in pages)} bytes'
    if PROBE_REF:
        try: whole = e.q(e.x, 'stateText'); ws = f'stateText answered, {len(whole.encode())} bytes'
        except Exception as ex:
            whole = None; ws = 'stateText refused at the limit' if 'exceeded the limit' in str(ex) else f'stateText error: {str(ex)[:120]}'
            if PROBES['whole_refused_from'] is None: PROBES['whole_refused_from'] = w.ops
        line += f'; {ws}'
        if whole is not None:
            takes = (1, 7, 200, 500) if PROBES['n'] % 4 == 1 else (7, 200, 500)
            for t in takes:
                txt = e.state_text(take=t)
                if txt != whole:
                    PROBES['mismatches'] += 1
                    i = next((j for j, (a, b) in enumerate(zip(txt, whole)) if a != b), min(len(txt), len(whole)))
                    f2(f'op {w.ops}: pages at take {t} differ from stateText at character {i}: {txt[i:i + 80]!r} / {whole[i:i + 80]!r}')
            line += f'; pages equal stateText at take {takes}' if not PROBES['mismatches'] else ''
    print(line + f'; pools {len(w.pools)}, positions known {len(w.positions)}', flush=True)


def setup(seed):
    w = World(seed)
    e, rng, T, U = w.e, w.rng, w.T, w.users
    lp = U[0]
    # a smallest position of MIN_POSITION units per token, so the refused add below the smallest position is refused
    # (Env lists each token with 0; listing a listed token again sets its smallest position)
    for l in T:
        e.list_token(l, MIN_POSITION)
    # 50 pools: every token in at least two, all three fee levels, distinct (pair, fee)
    seen = set()

    def open_one(i, j, fee):
        a, b = sorted([T[i], T[j]], key=lambda c: c.bytes)
        if i == j or (a.to_str(), b.to_str(), fee) in seen: return
        seen.add((a.to_str(), b.to_str(), fee))
        sp = SPACING[fee]; lo, hi = -(887272 // sp) * sp, (887272 // sp) * sp
        r = e.call(lp, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': a.to_str(), 'tokenB': b.to_str(), 'fee': fee,
                                                                          'sqrtPriceX96': R.getSqrtRatioAtTick(rng.randint(-20000, 20000))}],
                                                      'lower': lo, 'upper': hi, 'amount0': 10 ** 25, 'amount1': 10 ** 25, 'minLiquidity': 0,
                                                      'deadlineSec': [], 'fromSubaccount': []}))
        if 'ok' not in r: raise AssertionError(f'open {fee} {i}-{j}: {r}')
        pid = [p['id'] for p in e.q(e.x, 'listPools') if pstr(p['token0']) == a.to_str() and pstr(p['token1']) == b.to_str() and p['fee'] == fee][0]
        w.pools[pid] = {'t0': a, 't1': b, 'fee': fee, 'sp': sp}
        w.positions[pos_id(r['ok'])] = lp

    for i in range(12):
        open_one(i, (i + 1) % 12, [500, 3000, 10000][i % 3])
        open_one(i, (i + 5) % 12, [10000, 500, 3000][i % 3])
    while len(w.pools) < N_POOLS:
        i, j = rng.sample(range(12), 2); open_one(i, j, rng.choice([500, 3000, 10000]))
    # chosen ranges on every pool
    for pid, pl in w.pools.items():
        tick = e.pool(pid)['tick']; sp = pl['sp']
        for k in range(3):
            lo = (tick // sp - rng.randint(1, 300)) * sp; hi = (tick // sp + rng.randint(1, 300)) * sp
            u = U[1 + rng.randrange(len(U) - 2)]
            r = e.add(u, pid, lo, hi, 10 ** 22, 10 ** 22)
            if 'ok' in r: w.positions[pos_id(r['ok'])] = u
    e.settle()
    # 10 launches
    launch_module(e, U[1])
    for k in range(N_LAUNCHES):
        lr = e.launch(U[2 + k], f'Gate one {k}', f'GO{k}', FEE)
        if 'ok' not in lr: raise AssertionError(f'launch {k}: {lr}')
        lid = lr['ok']['id']
        w.launches[lid] = {'model': None, 'orders': [], 'stage': None, 'grad': k < N_GRAD, 'events': []}
    for _ in range(200):
        e.p.advance_time(2 * 10 ** 9); e.run(3)
        if all(e.view(l)['stage'] in ('opening round', 'live') for l in w.launches): break
    for lid, L in w.launches.items():
        v = e.view(lid)
        if not v['ledger']: raise AssertionError(f'launch {lid} has no ledger: {v["stage"]}')
        e.launch_ledgers[v['ledger'][0]] = FEE
        L['ledger'] = v['ledger'][0]
        L['model'] = CR.Curve(v['q0'], v['t0'], v['s'], v['feeBps'])
        L['stage'] = v['stage']
    # the person with no allowance, then the faults
    for l in w.T:
        e.call(w.noallow, l, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(e.x), 'amount': 0, 'expected_allowance': [],
                                                              'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
    faults_on(w, seed)
    w.check_total_all = True
    return w


def faults_on(w, seed):
    for i, l in enumerate(w.hostile):
        w.e.call(GOV, l, 'setRandomFaults', (Nat, seed + i), (Nat, 200), (Vec(Mode), MODES), (Vec(Text), METHODS))
    w.e.call(GOV, w.refusing, 'setRandomFaults', (Nat, seed + 7), (Nat, 1000), (Vec(Mode), [{'errGeneric': None}]), (Vec(Text), ['icrc1_transfer']))


def faults_off(w):
    for l in w.hostile:
        w.e.call(GOV, l, 'setRandomFaults', (Nat, 0), (Nat, 0), (Vec(Mode), []), (Vec(Text), []))


# ── operations ───────────────────────────────────────────────────────────────────────────────────────────

def route_from(w, rng):
    """a walk over 1 to 3 distinct pools: (route, token in, token out)"""
    pid = rng.choice(list(w.pools)); pl = w.pools[pid]
    tin, cur = (pl['t0'], pl['t1']) if rng.random() < 0.5 else (pl['t1'], pl['t0'])
    route = [pid]
    for _ in range(rng.choice([0, 0, 1, 2])):
        nxt = [p for p, x in w.pools.items() if p not in route and cur.to_str() in (x['t0'].to_str(), x['t1'].to_str())]
        nxt = [p for p in nxt if (w.pools[p]['t1'] if w.pools[p]['t0'].to_str() == cur.to_str() else w.pools[p]['t0']).to_str() != tin.to_str()]
        if not nxt: break
        p = rng.choice(nxt); x = w.pools[p]
        cur = x['t1'] if x['t0'].to_str() == cur.to_str() else x['t0']
        route.append(p)
    return route, tin, cur


def amount(rng):
    """dust to larger than the pool (pools open with 10^25 of each token)"""
    return max(1, int(10 ** (rng.uniform(0, 23) if rng.random() < 0.97 else rng.uniform(23, 27))))


def op_swap(w, rng, u):
    e = w.e
    route, tin, tout = route_from(w, rng)
    amt = amount(rng)
    min_out, deadline = 0, None
    k = rng.random()
    if k < 0.08:
        q = e.q(e.x, 'quote', (Prin, tin.to_str()), (Nat, amt), (Vec(Nat), route), (Opt(Nat), []))
        if 'ok' in q: min_out = q['ok']['out'] + 1 + rng.randrange(10 ** 6)     # minimum above the quote
    elif k < 0.12:
        deadline = 0                                                              # deadline passes at once
    r = w.call(u, 'swap', (SwapArgs, e.swap_args(u, tin, amt, route, tout, min_out=min_out, deadline=deadline)))
    if isinstance(r, dict) and 'ok' in r and r['ok'].get('stage', '').startswith('in round'):
        w.round_rows[r['ok']['row']] = u
    return {tin.to_str(), tout.to_str()} | {t.to_str() for p in route for t in (w.pools[p]['t0'], w.pools[p]['t1'])}


def op_refused(w, rng, u):
    """a request that must be refused: no allowance, unlisted token, below the smallest position"""
    e = w.e
    k = rng.randrange(3)
    pid = rng.choice(list(w.pools)); pl = w.pools[pid]
    if k == 0:
        w.call(w.noallow, 'swap', (SwapArgs, e.swap_args(w.noallow, pl['t0'], 10 ** 12, [pid], pl['t1'])))
    elif k == 1:
        w.call(u, 'swap', (SwapArgs, e.swap_args(u, w.unlisted, 10 ** 12, [pid], pl['t1'])))
    else:
        sp = pl['sp']; tick = e.pool(pid)['tick']
        r = w.call(u, 'addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': (tick // sp - 1) * sp, 'upper': (tick // sp + 1) * sp,
                                                  'amount0': rng.randint(1, 50), 'amount1': rng.randint(1, 50), 'minLiquidity': 0,
                                                  'deadlineSec': [], 'fromSubaccount': []}))
        if not (isinstance(r, dict) and 'err' in r):
            f1(f'op {w.ops}: an add below the smallest position was not refused at entry: {str(r)[:160]}')
            if isinstance(r, dict) and 'ok' in r: w.pending_adds.append((r['ok']['row'], u))   # its position is still counted
    return {pl['t0'].to_str(), pl['t1'].to_str()}


def op_add(w, rng, u):
    e = w.e
    pid = rng.choice(list(w.pools)); pl = w.pools[pid]; sp = pl['sp']
    if rng.random() < 0.2:
        lo, hi = -(887272 // sp) * sp, (887272 // sp) * sp
    else:
        tick = e.pool(pid)['tick']
        lo = (tick // sp + rng.randint(-400, 200)) * sp; hi = lo + rng.choice([1, 2, 10, 50, 300]) * sp
        lo, hi = max(lo, -(887272 // sp) * sp), min(hi, (887272 // sp) * sp)
    r = w.call(u, 'addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': lo, 'upper': hi, 'amount0': amount(rng), 'amount1': amount(rng),
                                              'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
    if isinstance(r, dict) and 'ok' in r:
        rid = r['ok']['row']
        for _ in range(3):
            m = re.match(r'position (\d+) liquidity', r['ok'].get('result', ''))
            if m: w.positions[int(m.group(1))] = u; break
            v = e.q(e.x, 'getRow', (Nat, rid)); r = {'ok': v[0]} if v else r
            e.run(2)
        else:
            w.pending_adds.append((rid, u))
    return {pl['t0'].to_str(), pl['t1'].to_str()}


def mine(w, u):
    return [p for p, o in w.positions.items() if o.to_str() == u.to_str()]


def op_remove(w, rng, u):
    e = w.e
    ps = mine(w, u)
    if not ps: return op_add(w, rng, u)
    pos = rng.choice(ps); v = e.position(pos)
    if v is None or v['liquidity'] == 0: return set()
    part = [] if rng.random() < 0.5 else [max(1, v['liquidity'] * rng.randint(1, 99) // 100)]
    w.call(u, 'removeLiquidity', (Nat, pos), (Opt(Nat), part), (Opt(Account), []))
    pl = w.pools[v['pool']]
    return {pl['t0'].to_str(), pl['t1'].to_str()}


def op_collect(w, rng, u):
    e = w.e
    ps = mine(w, u)
    if not ps: return op_swap(w, rng, u)
    pos = rng.choice(ps); v = e.position(pos)
    if v is None: return set()
    w.call(u, 'collectFees', (Nat, pos), (Opt(Account), []))
    pl = w.pools[v['pool']]
    return {pl['t0'].to_str(), pl['t1'].to_str()}


def launch_seen(w, lid):
    """the exchange's stage now; an opening round that cleared since the last look is applied to the model"""
    L = w.launches[lid]; v = w.e.view(lid)
    if L['stage'] == 'opening round' and v['stage'] != 'opening round':
        fills, left, plan, c = opening_with_removal(L['model'], L['orders'])
        L['model'] = c; L['events'].append(('opening', len(L['orders']), len(left))); L['orders'] = []
    L['stage'] = v['stage']
    return v


def op_buy(w, rng, u):
    e = w.e
    lid = rng.choice(list(w.launches)); L = w.launches[lid]
    v = launch_seen(w, lid)
    tgt = G7.TARGET
    if L['grad']:
        gross = int(10 ** rng.uniform(5, 9.6))
    else:
        room = int(tgt * 0.6) - (L['model'].q - L['model'].Q0)
        if room <= 10 ** 5: return op_sell(w, rng, u)
        gross = min(int(10 ** rng.uniform(5, 8.5)), room)
    min_out = 0 if rng.random() < 0.9 else 10 ** 30
    r = w.call(u, 'launchBuy', (BuyArgs, {'launch': lid, 'amountIn': gross, 'minOut': min_out, 'deadlineSec': [3600], 'to': [], 'fromSubaccount': []}))
    v2 = launch_seen(w, lid)
    if isinstance(r, dict) and 'ok' in r:
        res = r['ok'].get('result', '')
        if res.startswith('in the opening round'):
            L['orders'].append((r['ok']['row'], gross, min_out))
        else:
            m = re.match(r'bought (\d+) for (\d+)', res)
            if m:
                out, used, back, fee, grad = L['model'].buy(gross)
                L['events'].append(('buy', gross))
                if (out, used) != (int(m.group(1)), int(m.group(2))):
                    f2(f'op {w.ops} launch {lid}: curveref buy({gross}) gives {out} for {used}, the exchange {res}')
            elif not res.startswith('refused') and r['ok'].get('stage') not in ('refunded', 'done') and 'refund' not in res:
                NOTES.append(f'launch buy reply not read: {res[:80]} {r["ok"].get("stage")}')
    return {e.quote.to_str(), L['ledger'].to_str()}


def op_sell(w, rng, u):
    e = w.e
    lid = rng.choice(list(w.launches)); L = w.launches[lid]
    launch_seen(w, lid)
    led = L['ledger']
    held = e.bal(led, u)
    if held <= 2 * FEE: return op_buy(w, rng, u) if rng.random() < 0.5 else set()
    if (u.to_str(), led.to_str()) not in w.approved:
        e.approve(u, led); w.approved.add((u.to_str(), led.to_str()))
        held = e.bal(led, u)
        if held <= FEE: return set()
    n = max(1, held * rng.randint(1, 100) // 100)
    r = w.call(u, 'launchSell', (SellArgs, {'launch': lid, 'amount': n, 'minOut': 0, 'deadlineSec': [], 'to': [], 'fromSubaccount': []}))
    launch_seen(w, lid)
    if isinstance(r, dict) and 'ok' in r:
        m = re.match(r'sold (\d+) for (\d+)', r['ok'].get('result', ''))
        if m:
            out, fee = L['model'].sell(n)
            L['events'].append(('sell', n))
            if out != int(m.group(2)): f2(f'op {w.ops} launch {lid}: curveref sell({n}) gives {out}, the exchange {r["ok"]["result"]}')
    return {e.quote.to_str(), led.to_str()}


def op_cancel(w, rng, u):
    e = w.e
    live = [(rid, o) for rid, o in w.round_rows.items()]
    opening = [(rid, lid) for lid, L in w.launches.items() for rid, _, _ in L['orders']]
    if opening and rng.random() < 0.3:
        rid, lid = rng.choice(opening)
        launch_seen(w, lid)
        owner = BC.r_owner(e, rid)
        r = w.call(Principal.from_str(owner), 'cancelOrder', (Nat, rid))
        if isinstance(r, dict) and 'ok' in r:
            L = w.launches[lid]; L['orders'] = [o for o in L['orders'] if o[0] != rid]
        return {e.quote.to_str()}
    if not live: return op_swap(w, rng, u)
    rid, owner = rng.choice(live)
    w.call(owner, 'cancelOrder', (Nat, rid))
    w.round_rows.pop(rid, None)
    row = e.q(e.x, 'getRow', (Nat, rid))
    return {pstr(g['token']) for g in row[0]['legs']} if row else set()


def op_claim(w, rng, u):
    e = w.e
    cl = [c for c in e.q(e.x, 'myClaims', (Prin, u.to_str())) if c['state'].startswith('claim')]
    if not cl: return op_swap(w, rng, u)
    c = rng.choice(cl)
    if rng.random() < 0.5: w.call(u, 'takeClaim', (Nat, c['id']), (Opt(Account), []))
    else: w.call(u, 'mergeClaims', (Prin, pstr(c['token'])), (Opt(Account), []))
    return {pstr(c['token'])}


OPS = [(op_swap, 40), (op_add, 10), (op_remove, 9), (op_collect, 6), (op_buy, 12), (op_sell, 7), (op_cancel, 4), (op_claim, 4), (op_refused, 8)]


# ── proof 1 ──────────────────────────────────────────────────────────────────────────────────────────────

PULL_FINAL = ('credited', 'failed')
LEG_FINAL = ('paid', 'merged', 'returned', 'claim')


def doubt_scan(w):
    """The pulls and payouts the books do not hold as final. Rows are read once when new; a row stays watched while it
    has an item not final, is still open, or holds a claim the sweeper may retry (any claim but "below the ledger
    fee", which is never retried: Exchange.mo, the sweeper's claim retries). Returns ([pull views], [leg views])."""
    e = w.e
    if not hasattr(w, 'watch'): w.watch, w.scan_next = set(), 1
    n = e.q(e.x, 'rowCount')
    pulls, legs, keep = [], [], set()
    for rid in sorted(w.watch) + list(range(w.scan_next, n)):
        r = e.q(e.x, 'getRow', (Nat, rid))
        if not r: continue
        ps = [p for p in e.q(e.x, 'getPulls', (Nat, rid)) if not p['state'].startswith(PULL_FINAL)]
        gs = [g for g in r[0]['legs'] if not g['state'].startswith(LEG_FINAL)]
        retry = any(g['state'].startswith('claim') and g['state'] != 'claim: below the ledger fee' for g in r[0]['legs'])
        pulls += ps; legs += gs
        if ps or gs or retry or r[0]['stage'].startswith(('pulling', 'in round', 'committing', 'paying')): keep.add(rid)
    w.watch, w.scan_next = keep, max(w.scan_next, n)
    return pulls, legs


def in_doubt(w, tok):
    """For one token: the payouts the ledger applied that the books still hold as owed, and the pulls the ledger
    applied that the books have not credited, each matched by its memo in the ledger's own block log (the test
    ledger's icrc3_get_blocks_q, which no fault touches). The exchange counts a reply only after its block check, so
    at a quiet point the ledger balance is books - the first + the second, exactly (docs/TESTS.md, gate 1 method)."""
    e = w.e
    applied = {}
    for b in BC.parse(e, Principal.from_str(tok)):
        m = b['memo']
        if m and len(m) == 11 and m[:2] == b'MX': applied.setdefault((m[2], int.from_bytes(m[3:], 'big')), []).append(b)
    pulls, legs = doubt_scan(w)
    out_legs = sum(b['amt'] + b['fee'] for g in legs if g['token'].to_str() == tok for b in applied.get((BC.PAY, g["id"]), []))
    in_pulls = sum(b['amt'] for p in pulls if p['token'].to_str() == tok for b in applied.get((BC.PULL, p['id']), []))
    n_legs = sum(1 for g in legs if g['token'].to_str() == tok and applied.get((BC.PAY, g['id'])))
    n_pulls = sum(1 for p in pulls if p['token'].to_str() == tok and applied.get((BC.PULL, p['id'])))
    return out_legs, in_pulls, n_legs, n_pulls

def proof1(w, touched):
    e = w.e
    if not w.quiet():
        NOTES.append(f'op {w.ops}: calls still in flight after 300 rounds; checked at the next quiet point')
        w.carry |= touched
        return
    touched = touched | w.carry; w.carry = set()
    books = {pstr(b['token']): b['total'] for b in e.q(e.x, 'books')}
    for tok, total in books.items():
        if tok in touched or w.last_total.get(tok) != total or w.check_total_all:
            lb = e.q(Principal.from_str(tok), 'icrc1_balance_of', (Account, acct(e.x)))
            if lb != total:
                out_legs, in_pulls, nl, npl = in_doubt(w, tok)
                if lb != total - out_legs + in_pulls:
                    f1(f'op {w.ops}: token {tok[:5]} books {total} ledger {lb}; in doubt: payouts applied {out_legs}, pulls applied {in_pulls}')
                else:
                    w.doubt_points = getattr(w, 'doubt_points', 0) + 1
                    if w.doubt_points <= 200: NOTES.append(f'op {w.ops}: token {tok[:5]} books - ledger = {total - lb}, all in doubt ({nl} payouts, {npl} pulls the ledger applied)')
            w.last_total[tok] = total
    w.check_total_all = False
    bad = [p for p, a in e.q(e.x, 'audits') if not a]
    if bad: f1(f'op {w.ops}: pool audits fail {bad}')


# ── proof 2 ──────────────────────────────────────────────────────────────────────────────────────────────

def settle(w):
    """faults off on the lying ledgers, time forward until nothing is open (the doubt window included)"""
    e = w.e
    faults_off(w)
    for k in range(400):
        ow = e.q(e.x, 'openWork')
        rounds = [p for p in w.pools if e.q(e.x, 'getRound', (Nat, p))]
        openings = [l for l in w.launches if e.view(l)['stage'] == 'opening round']
        if ow['pulls'] == 0 and not rounds and not openings:
            # a claim stays among the open payouts until its owner takes it (Exchange.mo, the sweeper's claim
            # retries), so the payouts are done when every open one is a claim
            if ow['legs'] == 0 or not doubt_scan(w)[1]: break
        e.p.advance_time((3600 if k % 10 == 9 else 6) * 10 ** 9); e.run(3)
    else:
        f2(f'op {w.ops}: open work did not finish: {e.q(e.x, "openWork")}')
    for l in w.launches: launch_seen(w, l)
    for rid in list(w.round_rows):
        v = e.q(e.x, 'getRow', (Nat, rid))
        if v and not v[0]['stage'].startswith('in round'): w.round_rows.pop(rid)
    w.quiet()


def pool_reserves_check(w):
    e = w.e
    by_pool = {}
    for pos in list(w.positions):
        v = e.position(pos)
        if v is None: w.positions.pop(pos); continue
        by_pool.setdefault(v['pool'], []).append(v)
    for lid, L in w.launches.items():
        lv = e.view(lid)
        if lv['position']:
            pid = lv['position'][0]
            if pid not in w.positions:
                v = e.position(pid)
                if v: w.positions[pid] = v['owner']; by_pool.setdefault(v['pool'], []).append(v)
            if lv['pool'] and lv['pool'][0] not in w.pools:
                pv = e.pool(lv['pool'][0])
                w.pools[lv['pool'][0]] = {'t0': Principal.from_str(pstr(pv['token0'])), 't1': Principal.from_str(pstr(pv['token1'])), 'fee': pv['fee'],
                                          'sp': SPACING[pv['fee']], 'launch': lid}
    for pid in w.pools:
        pv = e.pool(pid)
        ps = by_pool.get(pid, [])
        if len(ps) != pv['positions']: f2(f'op {w.ops} pool {pid}: {len(ps)} positions known, the pool holds {pv["positions"]}')
        s = pv['sqrtPriceX96']
        need0 = need1 = 0
        for v in ps:
            a, b, L = R.getSqrtRatioAtTick(v['lower']), R.getSqrtRatioAtTick(v['upper']), v['liquidity']
            if L:
                if s <= a: need0 += R.getAmount0Delta(a, b, L, False)
                elif s < b: need0 += R.getAmount0Delta(s, b, L, False); need1 += R.getAmount1Delta(a, s, L, False)
                else: need1 += R.getAmount1Delta(a, b, L, False)
            need0 += v['earned0']; need1 += v['earned1']
        need0 += pv['dao0']; need1 += pv['dao1']
        if need0 > pv['reserve0'] or need1 > pv['reserve1']:
            f2(f'op {w.ops} pool {pid}: positions + fees + DAO need ({need0}, {need1}), reserves ({pv["reserve0"]}, {pv["reserve1"]})')


def curve_check(w):
    e = w.e
    for lid, L in w.launches.items():
        v = e.view(lid); m = L['model']
        if L['orders'] and v['stage'] == 'opening round': continue
        if (m.q, m.t, m.sold) != (v['q'], v['t'], v['sold']) or m.q - m.Q0 != v['realQuote']:
            f2(f'op {w.ops} launch {lid}: curveref (q {m.q}, t {m.t}, sold {m.sold}, real {m.q - m.Q0}) the exchange (q {v["q"]}, t {v["t"]}, sold {v["sold"]}, real {v["realQuote"]})')
        if m.q < m.Q0: f2(f'op {w.ops} launch {lid}: real quote reserve negative')
        if L['grad'] and w.final and v['stage'] != 'graduated': f2(f'launch {lid} meant to graduate is {v["stage"]}')


class Blocks:
    """blockcheck.py's rules read incrementally: new blocks are read once, a row whose every pull and payout is
    final (credited, failed, paid, merged, returned) is checked once; claims and open rows every time."""
    FINAL = ('credited', 'failed', 'paid', 'merged', 'returned')

    def __init__(self, w):
        self.w = w; self.n = {}; self.by_memo = {}; self.bal = {}; self.done_rows = set(); self.seen = set(); self.next_row = 1

    def fetch(self, ledger, me):
        e = self.w.e; tok = ledger.to_str()
        meth = 'icrc3_get_blocks' if me else 'icrc3_get_blocks_q'
        n = e.q(ledger, meth, (GetBlocks, [{'start': 0, 'length': 0}]))['log_length']
        start = self.n.get(tok, 0)
        X = (e.x.to_str(), b'')
        for s0 in range(start, n, 1000):
            got = e.q(ledger, meth, (GetBlocks, [{'start': s0, 'length': min(1000, n - s0)}]))['blocks']
            if [b['id'] for b in got] != list(range(s0, s0 + len(got))) or len(got) != min(1000, n - s0):
                f2(f'ledger {tok[:5]}: blocks {s0}.. not returned in full'); return
            for b in got:
                v = BC.val(b['block']); tx = v.get('tx', {})
                fee = v.get('fee', tx.get('fee', 0)) or 0
                blk = {'i': b['id'], 'amt': tx.get('amt', 0), 'fee': fee, 'from': BC.acct_of(tx.get('from')), 'to': BC.acct_of(tx.get('to')), 'memo': tx.get('memo')}
                m = blk['memo']
                if m and len(m) == 11 and m[:2] == b'MX':
                    key = (tok, m[2], int.from_bytes(m[3:], 'big'))
                    self.by_memo.setdefault(key, []).append(blk)
                    if len(self.by_memo[key]) == 2: f2(f'moved twice: token {tok[:5]} kind {hex(m[2])} id {key[2]} blocks {[x["i"] for x in self.by_memo[key]]}')
                if blk['to'] == X: self.bal[tok] = self.bal.get(tok, 0) + blk['amt']
                if blk['from'] == X: self.bal[tok] = self.bal.get(tok, 0) - blk['amt'] - blk['fee']
        self.n[tok] = n

    def check(self):
        w, e = self.w, self.w.e
        X = (e.x.to_str(), b'')
        fees = {l.to_str(): FEE for l in w.T}; fees.update({l.to_str(): f for l, f in e.launch_ledgers.items()})
        for l in w.T: self.fetch(l, False)
        for l in e.launch_ledgers: self.fetch(l, True)
        nrow = e.q(e.x, 'rowCount')
        claims_by_owner = {}
        to_read = [r for r in range(1, nrow) if r not in self.done_rows]
        for rid in to_read:
            r = e.q(e.x, 'getRow', (Nat, rid))
            if not r: self.done_rows.add(rid); continue
            r = r[0]; final = True; keys = []
            for p in e.q(e.x, 'getPulls', (Nat, rid)):
                tok = pstr(p['token']); key = (tok, BC.PULL, p['id']); keys.append(key)
                bs = self.by_memo.get(key, []); st = p['state']
                if st.startswith('credited'):
                    idx = int(st.split()[1])
                    if not (len(bs) == 1 and bs[0]['i'] == idx and bs[0]['amt'] == p['amount'] and bs[0]['to'] == X and bs[0]['from'] == BC.acct_key(p['from'])):
                        f2(f'pull {p["id"]} credited at {idx} but ledger shows {[(b["i"], b["amt"]) for b in bs]}')
                elif st.startswith('failed'):
                    if bs: f2(f'pull {p["id"]} marked failed but the ledger applied it at {[b["i"] for b in bs]}')
                else:
                    f2(f'pull {p["id"]} unfinished: {st}'); final = False
            for g in r['legs']:
                tok = pstr(g['token']); key = (tok, BC.PAY, g['id']); keys.append(key)
                bs = self.by_memo.get(key, []); st = g['state']
                if st.startswith('paid'):
                    idx = int(st.split()[1])
                    if not (len(bs) == 1 and bs[0]['i'] == idx and bs[0]['amt'] + fees[tok] == g['amount'] and bs[0]['to'] == BC.acct_key(g['to']) and bs[0]['from'] == X):
                        f2(f'payout {g["id"]} paid at {idx} but ledger shows {[(b["i"], b["amt"]) for b in bs]}')
                elif st.startswith('returned'):
                    if bs: f2(f'payout {g["id"]} returned to the DAO book but the ledger paid it at {[b["i"] for b in bs]}')
                elif st.startswith('claim') or st.startswith('merged'):
                    if bs: f2(f'payout {g["id"]} is a {st.split(":")[0]} but the ledger paid it at {[b["i"] for b in bs]}')
                    if st.startswith('claim'):
                        final = False
                        owner = BC.r_owner(e, rid)
                        if owner is None: f2(f'claim {g["id"]}: row {rid} names no owner (no pull and no leg to read it from)'); continue
                        if owner not in claims_by_owner: claims_by_owner[owner] = {c['id'] for c in e.q(e.x, 'myClaims', (Prin, owner))}
                        if g['id'] not in claims_by_owner[owner]: f2(f'claim {g["id"]} not listed for its owner')
                else:
                    f2(f'payout {g["id"]} unfinished: {st}'); final = False
            self.seen.update(keys)
            if final: self.done_rows.add(rid)
        for k in self.by_memo:
            if k not in self.seen: f2(f'unknown exchange memo on the ledger: kind {hex(k[1])} id {k[2]}')
        books = {pstr(b['token']): b['total'] for b in e.q(e.x, 'books')}
        for tok in list(fees):
            bal = self.bal.get(tok, 0)
            lb = e.q(Principal.from_str(tok), 'icrc1_balance_of', (Account, acct(e.x)))
            if bal != lb: f2(f'token {tok[:5]}: balance from blocks {bal} != ledger balance {lb}')
            if books.get(tok, 0) != bal: f2(f'token {tok[:5]}: books {books.get(tok, 0)} != balance from blocks {bal}')
        return len(to_read)


def resolve_adds(w):
    """adds whose row has committed since: their position joins the known positions"""
    for rid, owner in list(w.pending_adds):
        v = w.e.q(w.e.x, 'getRow', (Nat, rid))
        m = re.match(r'position (\d+) liquidity', v[0]['result']) if v else None
        if m: w.positions[int(m.group(1))] = owner; w.pending_adds.remove((rid, owner))
        elif v and not v[0]['stage'].startswith(('pulling', 'committing', 'paying')): w.pending_adds.remove((rid, owner))


def proof2(w, seed):
    settle(w)
    resolve_adds(w)     # adds that committed while settle ran
    pool_reserves_check(w)
    curve_check(w)
    rows_read = w.blocks.check()
    faults_on(w, seed + w.ops)
    return rows_read


# ── the run ──────────────────────────────────────────────────────────────────────────────────────────────

def pick(rng):
    tot = sum(k for _, k in OPS); x = rng.randrange(tot)
    for f, k in OPS:
        if x < k: return f
        x -= k


def main():
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    parts = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    per = int(sys.argv[3]) if len(sys.argv) > 3 else 20_000
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 20261126
    t = time.time()
    wait_for_box()
    w = setup(seed)
    w.final = False; w.carry = set(); w.pending_adds = []; w.blocks = Blocks(w)
    print(f'set up: {len(w.pools)} pools, {len(w.launches)} launches, {len(w.positions)} positions ({time.time() - t:.0f}s)', flush=True)
    keep = lambda: w.e.p.get_time()
    proof2(w, seed)
    summary = []
    for part in range(parts):
        if STOP_AT and w.ops >= STOP_AT: break
        wait_for_box(keep)
        rng = random.Random(seed * 1000 + part)
        tp, p1_0, p2_0 = time.time(), len(P1), len(P2)
        for k in range(per):
            if k % 1000 == 999: wait_for_box(keep)
            w.e.p.advance_time(int(rng.uniform(0.2, 3.0) * 10 ** 9)); w.e.run(1)
            u = w.users[1 + rng.randrange(len(w.users) - 2)]
            f = pick(rng)
            w.counts[f.__name__] = w.counts.get(f.__name__, 0) + 1
            try:
                touched = f(w, rng, u)
            except Exception as ex:
                f1(f'op {w.ops} {f.__name__}: test error {type(ex).__name__}: {str(ex)[:200]}'); touched = set(w.tokens())
            w.ops += 1
            if PROBE and w.ops % PROBE == 0: probe_state_text(w)
            if STOP_AT and w.ops >= STOP_AT: break
            proof1(w, touched or set())
            resolve_adds(w)
            if w.ops % PROOF2_EVERY == 0:
                rows = proof2(w, seed)
                print(f'  op {w.ops}: proof 2 done, {rows} rows read; findings so far {len(P1)} + {len(P2)} ({time.time() - t:.0f}s)', flush=True)
        rec = {'part': part, 'ops': per, 'seconds': round(time.time() - tp), 'proof1_new': len(P1) - p1_0, 'proof2_new': len(P2) - p2_0}
        summary.append(rec)
        print(f'part {part + 1}/{parts}: {rec}', flush=True)
        json.dump({'parts': summary, 'counts': w.counts, 'proof1': P1[:300], 'proof2': P2[:300], 'notes': NOTES[-200:]},
                  open(os.path.join(run_dir, 'gate1-progress.json'), 'w'), indent=1)
    w.final = True
    proof2(w, seed)
    faults_off(w); settle(w)
    found, _ = BC.reconcile(w.e)      # the original second implementation, once over everything
    for x in found: f2(f'blockcheck.py: {x}')
    # Price history: every pool's hourly and daily candles recomputed from its swap log equal the stored
    # ones (test/py/history_check.py). GATE1_NO_HISTORY=1 leaves it out for a build without the kept history.
    hist = None
    if os.environ.get('GATE1_NO_HISTORY') != '1':
        import history_check as HC
        try:
            hf, hist = HC.check(w.e)
            for x in hf: f1(f'candles: {x}')
        except Exception as ex:
            f1(f'candles: test error {type(ex).__name__}: {str(ex)[:200]}')
        print(f'  kept history: {hist}', flush=True)
    ok = not P1 and not P2
    grads = sum(1 for l in w.launches if w.e.view(l)['stage'] == 'graduated')
    print(f'RESULT {"PASS" if ok else "FAIL"}: {w.ops} operations, {len(w.pools)} pools, {grads} launches graduated; '
          f'proof1 findings {len(P1)}; proof2 findings {len(P2)}  ({time.time() - t:.0f}s)')
    json.dump({'pass': ok, 'ops': w.ops, 'parts': summary, 'counts': w.counts, 'graduated': grads, 'history': hist, 'proof1': P1[:500], 'proof2': P2[:500], 'notes': NOTES[-500:]},
              open(os.path.join(run_dir, 'gate1.json'), 'w'), indent=1)


if __name__ == '__main__':
    main()
