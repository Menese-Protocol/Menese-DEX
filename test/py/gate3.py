"""Gate 3: rounding (pass line in docs/TESTS.md).

Proof 1 on the exchange (PocketIC): add-then-remove never gains, a split never beats the quote for the
whole, audits and books after every step. Proof 2: every operation replayed in order on v3-core's own
UniswapV3Pool on anvil through test/py/v3step.py (Part B step 1), compared after every operation: the
engine harness (the engine's own Pool module) on every word and every crossed tick, and the exchange's own state
(getPool, getPosition) and amounts after each operation of the book.
  python3 test/py/gate3.py <run_dir> [pairs=10000] [splits=10000] [seed=20261126]
The counts are over the three pools together; a run can be made in parts with different seeds."""
import json, os, random, re, subprocess, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from gate_g import *
import v3ref as R

E = 10 ** 8
M256 = 1 << 256
MAX128 = (1 << 128) - 1
ROW = 769
FEES = [(500, 10), (3000, 60), (10000, 200)]
P1, P2 = [], []


def f1(x): P1.append(x); print('  P1', x[:300], flush=True)
def f2(x): P2.append(x); print('  P2', x[:300], flush=True)


def signed(v): return v - M256 if v >> 255 else v


class Book:
    """one pool's operations in order, for v3-core, with what the exchange gave for each and its state after it"""
    def __init__(self, fee, sqrtP, dao):
        self.ops = [(9, fee, 0, 0, 0, sqrtP, dao)]; self.want = [None]; self.state = [None]; self.log = [None]

    def add(self, op, want, state=None, log=None):
        self.ops.append(op); self.want.append(want); self.state.append(state); self.log.append(log)


# Price history: the exchange's swap log row of each swap step, compared with v3-core's Swap event
# fields (amount0, amount1, sqrtPriceX96, liquidity, tick) for the same step.
LOG_CMP = [0]
GATE3_LOG = os.environ.get('GATE3_NO_LOG') != '1'


def new_log_rows(e, pool):
    p = e.q(e.x, 'swapsPage', (Nat, pool['pid']), (Opt(Nat), [] if pool.get('logseq') is None else [pool['logseq']]), (Nat, 50))
    if p['rows']: pool['logseq'] = p['rows'][-1]['seq']
    return p['rows'], p['count']


def variant(v): return next(iter(v)) if isinstance(v, dict) else v


def ex_state(e, pid, pos=None):
    """the exchange's state after an operation, in v3-core's row words: {word index: value}"""
    v = e.pool(pid)
    s = {2: v['sqrtPriceX96'], 3: v['tick'], 4: v['liquidity'], 5: v['fg0'], 6: v['fg1'], 7: v['dao0'], 8: v['dao1'], 22: v['reserve0'], 23: v['reserve1']}
    if pos is not None:
        q = e.position(pos)
        s.update({9: q['liquidity'], 12: q['owed0'], 13: q['owed1']} if q else {9: 0, 12: 0, 13: 0})
    return s


def out_of(rcpt):
    m = re.match(r'out (\d+)', rcpt.get('result', ''))
    return int(m.group(1)) if m else None


def leg_sum(rcpt, token, why, into=None):
    """the legs' sum; with `into` (folded_into), each leg's own amount: its amount less the below-fee claims folded
    into it"""
    into = into or {}
    return sum(g['amount'] - into.get(g['id'], 0) for g in rcpt['legs'] if pstr(g['token']) == token.to_str() and g['why'] == why)


# a below-fee claim kept by E-01 is folded into its owner's next payout in that token
#. Every leg gate 3 sees comes from one of its own receipts; LEG_ROW maps each leg to its row, so
# the state of a claim after an operation ("merged into N") names the leg it joined.
LEG_ROW = {}
FOLD = os.environ.get('GATE3_NO_FOLD') != '1'
FOLDED = []          # (operation, leg, amount folded in): information


def note_legs(rcpt):
    for g in rcpt.get('legs', []): LEG_ROW[g['id']] = rcpt['row']


def dust(e, u):
    """the user's claims kept below the ledger fee: {leg id: amount}"""
    if not FOLD: return {}
    return {l['id']: l['amount'] for l in e.q(e.x, 'myClaims', (Prin, u.to_str())) if l['state'].startswith('claim') and 'ledger fee' in l['state']}


def folded_into(e, before, where):
    """{leg id: amount folded into it} for the claims in `before` that this operation folded"""
    into = {}
    for lid, amt in before.items():
        row = LEG_ROW.get(lid)
        if row is None: f1(f'{where}: below-fee claim {lid} of unknown row'); continue
        v = e.q(e.x, 'getRow', (Nat, row))
        st = next((g['state'] for g in (v[0]['legs'] if v else []) if g['id'] == lid), '')
        m = re.match(r'merged into (\d+)', st)
        if m:
            into[int(m.group(1))] = into.get(int(m.group(1)), 0) + amt
            FOLDED.append((where, int(m.group(1)), amt))
    return into


def check_step(e, where):
    if not all(a for _, a in e.q(e.x, 'audits')): f1(f'{where}: pool audit failed')
    if not e.books_ok(): f1(f'{where}: books {e.books_check()}')


def setup(seed):
    rng = random.Random(seed)
    users = [who(300 + i) for i in range(8)]
    e = GEnv(users, ntokens=6)
    T = e.ledgers
    # every pull spends allowance; 10,000 pairs of log-uniform amounts up to 10^29 spend more than the
    # 10^30 the environment approves (G-run5 stopped on that), so each user approves APPROVE. ORIGINAL
    # is kept to record which pulls the original approval would have refused (info, not a finding)
    for u in users:
        for l in T:
            e.call(u, l, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(e.x), 'amount': APPROVE, 'expected_allowance': [],
                                                        'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
    lp = users[0]
    pools = []
    for k, (fee, sp) in enumerate(FEES):
        a, b = T[2 * k], T[2 * k + 1]
        tick0 = rng.randint(-20000, 20000) // sp * sp + rng.choice([0, sp // 2])
        sqrtP = R.getSqrtRatioAtTick(tick0)
        pre = dust(e, lp)
        r = e.call(lp, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': a.to_str(), 'tokenB': b.to_str(), 'fee': fee, 'sqrtPriceX96': sqrtP}],
                                                       'lower': -(887272 // sp * sp), 'upper': 887272 // sp * sp, 'amount0': 10 ** 27, 'amount1': 10 ** 27,
                                                       'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
        if 'ok' not in r: raise AssertionError(f'open {fee}: {r}')
        pid = [p for p in e.q(e.x, 'listPools') if p['fee'] == fee][0]['id']
        pv = e.pool(pid)
        book = Book(fee, pv['sqrtPriceX96'], e.q(e.x, 'getSettings')['daoFeeDen'])   # v3's protocol fee 1/daoFeeDen
        pool = {'pid': pid, 'fee': fee, 'sp': sp, 't0': a, 't1': b, 'book': book, 'ticks': {-(887272 // sp * sp), 887272 // sp * sp}}
        if not re.match(r'position (\d+) liquidity (\d+)', r['ok'].get('result', '')):
            e.settle(); v = e.q(e.x, 'getRow', (Nat, r['ok']['row'])); r = {'ok': v[0]} if v else r
        note_legs(r['ok'])
        log_add(e, pool, r['ok'], -(887272 // sp * sp), 887272 // sp * sp, 10 ** 27, 10 ** 27, folded_into(e, pre, f'setup open {fee}'))
        for j in range(20):
            lo = (pv['tick'] // sp + rng.randint(-400, 0)) * sp; hi = (pv['tick'] // sp + rng.randint(1, 400)) * sp
            pre = dust(e, lp)
            r = e.add(lp, pid, lo, hi, 10 ** 24, 10 ** 24)
            if 'ok' in r:
                if not re.match(r'position (\d+) liquidity (\d+)', r['ok'].get('result', '')):
                    e.settle(); v = e.q(e.x, 'getRow', (Nat, r['ok']['row'])); r = {'ok': v[0]} if v else r
                note_legs(r['ok'])
                log_add(e, pool, r['ok'], lo, hi, 10 ** 24, 10 ** 24, folded_into(e, pre, f'setup add {fee}')); pool['ticks'] |= {lo, hi}
        pools.append(pool)
    e.settle()
    return e, users, pools, rng


def log_add(e, pool, rcpt, lo, hi, a0, a1, into=None):
    m = re.match(r'position (\d+) liquidity (\d+)', rcpt.get('result', ''))
    if not m:
        e.settle(); v = e.q(e.x, 'getRow', (Nat, rcpt['row'])); rcpt = v[0] if v else rcpt
        m = re.match(r'position (\d+) liquidity (\d+)', rcpt.get('result', ''))
    if not m: raise AssertionError(f'add result {rcpt}')
    pos, L = int(m.group(1)), int(m.group(2))
    note_legs(rcpt)
    taken0 = a0 - leg_sum(rcpt, pool['t0'], 'unused deposit', into); taken1 = a1 - leg_sum(rcpt, pool['t1'], 'unused deposit', into)
    pool['book'].add((0, pos, lo, hi, L, 0, 0), ('mint', taken0, taken1), ex_state(e, pool['pid'], pos))
    return pos, L, taken0, taken1


def edge_range(rng, pool):
    sp = pool['sp']; ts = sorted(pool['ticks'])
    lo_t, hi_t = -(887272 // sp * sp), 887272 // sp * sp
    for _ in range(50):
        A, B = sorted(rng.sample(ts, 2))
        lo = A + rng.choice([0, sp, -sp]); hi = B + rng.choice([0, -sp, sp])
        lo, hi = max(lo, lo_t), min(hi, hi_t)
        if lo < hi: return lo, hi
    return lo_t, hi_t


def amount(rng): return int(10 ** rng.uniform(4, 29))


APPROVE, ORIGINAL = 10 ** 40, BIG
EXHAUSTED = []   # (row, user, token, spent before, amount): pulls the original approval would have refused
AllowArgs = Rec({'account': Account, 'spender': Account})


def note_allowance(e, u, tok, amt, row_of):
    a = e.q(tok, 'icrc2_allowance', (AllowArgs, {'account': acct(u), 'spender': acct(e.x)}))['allowance']
    spent = APPROVE - a
    # read after the add: spent includes this pull
    if spent > ORIGINAL and len(EXHAUSTED) < 50: EXHAUSTED.append((row_of, u.to_str()[:11], tok.to_str()[:11], spent, amt))


def pair(e, u, pool, rng):
    lo, hi = edge_range(rng, pool)
    a0, a1 = amount(rng), amount(rng)
    pending = [(pool['t0'], a0), (pool['t1'], a1)]
    pre = dust(e, u)
    r = e.add(u, pool['pid'], lo, hi, a0, a1)
    if 'ok' in r:
        for tok, amt in pending: note_allowance(e, u, tok, amt, r['ok']['row'])
    if 'ok' not in r: return False   # refused at entry (nothing taken): not a pair
    if 'result' in r['ok'] and not re.match(r'position (\d+) liquidity (\d+)', r['ok'].get('result', '')):
        e.settle(); v = e.q(e.x, 'getRow', (Nat, r['ok']['row'])); r = {'ok': v[0]} if v else r
    note_legs(r['ok'])
    pos, L, k0, k1 = log_add(e, pool, r['ok'], lo, hi, a0, a1, folded_into(e, pre, f'add row {r["ok"]["row"]}'))
    check_step(e, f'add {pos}')
    pre = dust(e, u)
    rr = e.remove(u, pos)
    if 'ok' not in rr: f1(f'remove {pos}: {rr}'); return True
    note_legs(rr['ok'])
    into = folded_into(e, pre, f'remove row {rr["ok"]["row"]}')
    b0, b1 = leg_sum(rr['ok'], pool['t0'], 'withdrawal', into), leg_sum(rr['ok'], pool['t1'], 'withdrawal', into)
    pool['book'].add((1, pos, lo, hi, L, 0, 0), None)
    pool['book'].add((2, pos, lo, hi, 0, MAX128, MAX128), ('collect', b0, b1), ex_state(e, pool['pid'], pos))
    if b0 > k0 or b1 > k1: f1(f'pair {pos} on fee {pool["fee"]}: took ({k0}, {k1}), paid back ({b0}, {b1})')
    check_step(e, f'remove {pos}')
    return True


def move_bps(before, after): return abs(after * after * 10_000 // (before * before) - 10_000)


def split(e, u, pool, rng, large_bps):
    z = rng.random() < 0.5
    tin, tout = (pool['t0'], pool['t1']) if z else (pool['t1'], pool['t0'])
    before = e.pool(pool['pid'])['sqrtPriceX96']
    amt = int(10 ** rng.uniform(6, 24))
    for _ in range(80):
        q = e.q(e.x, 'quote', (Prin, tin.to_str()), (Nat, amt), (Vec(Nat), [pool['pid']]), (Opt(Nat), []))
        if 'ok' in q and q['ok']['hops'] and not q['ok']['hops'][0]['capped'] and q['ok']['out'] > 0 \
                and move_bps(before, q['ok']['hops'][0]['sqrtPriceAfter']) < large_bps * 9 // 10:
            break
        amt //= 3
        if amt < 10 ** 4: return False
    else:
        return False
    whole = q['ok']['out']
    lim = R.MIN_SQRT_RATIO + 1 if z else R.MAX_SQRT_RATIO - 1
    pool['book'].add((4, int(z), 0, 0, amt, lim, 0), ('swap', whole))
    k = rng.randint(2, 10)
    # every part and its quoted output above the ledger fee. A part's quoted output is the quote
    # of its cumulative amount less the quote of the amount before it, on the state before the split; up to 100 draws
    fee_in = e.q(tin, 'icrc1_fee'); fee_out = e.q(tout, 'icrc1_fee')
    qcache = {}
    def qout(a):
        if a == 0: return 0
        if a not in qcache:
            qq = e.q(e.x, 'quote', (Prin, tin.to_str()), (Nat, a), (Vec(Nat), [pool['pid']]), (Opt(Nat), []))
            qcache[a] = qq['ok']['out'] if 'ok' in qq else -1
        return qcache[a]
    parts = None
    for _ in range(100):
        # k - 1 distinct cut points in 1..amt-1 (amounts reach 10^29, past what random.sample can index)
        if amt > k:
            cut_set = set()
            while len(cut_set) < k - 1: cut_set.add(rng.randint(1, amt - 1))
            cuts = sorted(cut_set)
        else:
            cuts = list(range(1, k))
        ends = cuts + [amt]
        cand = [b - a for a, b in zip([0] + cuts, ends)]
        if all(p > fee_in for p in cand) and all(qout(b) - qout(a) > fee_out for a, b in zip([0] + cuts, ends)):
            parts = cand
            break
    if parts is None: return False
    got = 0
    for part in parts:
        r = e.swap(u, tin, part, [pool['pid']], tout)
        if 'ok' not in r: f1(f'part swap refused: {r}'); return True
        note_legs(r['ok'])
        o = out_of(r['ok'])
        if o is None: f1(f'part swap not instant: {r["ok"]["stage"]} {r["ok"]["result"]}'); return True
        got += o
        log = None
        if GATE3_LOG:
            rows, count = new_log_rows(e, pool)
            pool['swaps'] = pool.get('swaps', 0) + 1
            if len(rows) != 1 or rows[0]['row'] != r['ok']['row'] or variant(rows[0]['kind']) != 'swap':
                f1(f'log row: swap row {r["ok"]["row"]} on fee {pool["fee"]} wrote {len(rows)} log rows {[(x["row"], x["kind"]) for x in rows][:3]}')
            else: log = rows[0]
            if count != pool['swaps']: f1(f'log row: fee {pool["fee"]} has {count} log rows after {pool["swaps"]} swaps')
        pool['book'].add((3, int(z), 0, 0, part, lim, 0), ('swap', o), ex_state(e, pool['pid']), log)
        check_step(e, f'swap part on fee {pool["fee"]}')
    if got > whole: f1(f'split on fee {pool["fee"]}: {k} parts got {got}, the whole quotes {whole}')
    return True


def replay(pool, io):
    """v3-core on anvil, op by op (v3step.py): the engine harness on every word and crossed tick, and the exchange's
    amounts and state after each operation of the book, to the unit"""
    import v3step
    d = os.path.join(io, f'p{pool["fee"]}'); os.makedirs(d, exist_ok=True)
    w = lambda v: (v % M256).to_bytes(32, 'big')
    open(os.path.join(d, 'ops.bin'), 'wb').write(b''.join(w(v) for op in pool['book'].ops for v in op))   # kept for a replay
    book, fee, n = pool['book'], pool['fee'], [0]

    def on_row(i, row, _mo):
        op, want, st, lg = book.ops[i], book.want[i], book.state[i], book.log[i]
        word = lambda k: int.from_bytes(row[1 + 32 * k:33 + 32 * k], 'big')
        if row[0] != 1: f2(f'fee {fee} op {i} {op[:5]}: v3-core reverted'); return
        if want is None: return
        n[0] += 1
        if want[0] in ('mint', 'collect'):
            if (word(0), word(1)) != (want[1], want[2]): f2(f'fee {fee} op {i} {want[0]}: v3-core ({word(0)}, {word(1)}), exchange ({want[1]}, {want[2]})')
        else:
            out = -signed(word(1)) if op[1] else -signed(word(0))
            used = word(0) if op[1] else word(1)
            if out != want[1] or used != op[4]: f2(f'fee {fee} op {i} {"quote" if op[0] == 4 else "swap"}: v3-core out {out} used {used}, exchange out {want[1]} in {op[4]}')
        if lg is not None:
            LOG_CMP[0] += 1
            ev = {'amount0': signed(word(0)), 'amount1': signed(word(1)), 'sqrtPriceX96': word(2), 'tick': signed(word(3)), 'liquidity': word(4)}
            for k, v in ev.items():
                if lg[k] != v: f2(f'log row: fee {fee} op {i}: the log\'s {k} is {lg[k]}, v3-core\'s Swap event {v}'); break
        for k, v in (st or {}).items():
            x = signed(word(k)) if k == 3 else word(k)
            if x != v: f2(f'fee {fee} op {i} {op[:5]}: the exchange\'s {v3step.NAMES[k]} is {v}, v3-core {x}')

    stp = v3step.Step(os.path.join(RUN_DIR, f'v3step-p{fee}'))
    stp.on_row = on_row
    r = stp.run(book.ops, f'p{fee}')
    RESULTS.append(r)
    print('  v3step ' + json.dumps(r), flush=True)
    if r['first_difference']: f2(f'fee {fee}: engine and v3-core differ at op {r["first_difference"]["op_index"]}: {r["first_difference"]}')
    if r['out_of_domain_from'] is not None: f2(f'fee {fee}: the book left the exchange domain at op {r["out_of_domain_from"]}')
    if r['compared'] != len(book.ops) and not r['first_difference']: f2(f'fee {fee}: {r["compared"]} of {len(book.ops)} ops compared')
    return n[0]


RESULTS = []
RUN_DIR = '.'



if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True); RUN_DIR = run_dir
    n_pairs = int(sys.argv[2]) if len(sys.argv) > 2 else 10_000
    n_splits = int(sys.argv[3]) if len(sys.argv) > 3 else 10_000
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 20261126
    t = time.time()
    done_pairs = done_splits = compared = 0
    try:
        e, users, pools, rng = setup(seed)
        large = e.q(e.x, 'getSettings')['largeOrderBps']
        while done_pairs < n_pairs or done_splits < n_splits:
            pool = pools[rng.randrange(3)]; u = users[1 + rng.randrange(7)]
            if done_pairs < n_pairs and (done_splits >= n_splits or rng.random() < 0.5):
                done_pairs += pair(e, u, pool, rng)
            else:
                done_splits += split(e, u, pool, rng, large)
            if (done_pairs + done_splits) % 500 == 0:
                e.settle(5); print(f'  {done_pairs} pairs, {done_splits} splits ({time.time() - t:.0f}s)', flush=True)
        e.settle()
        check_step(e, 'end')
        io = os.path.join(ROOT, '.tmp', 'oracle-io', f'gate3-{seed}')
        for pool in pools: compared += replay(pool, io)
    except Exception as ex:
        import traceback; traceback.print_exc()
        f1(f'exception {type(ex).__name__}: {str(ex)[:300]}')
    ok = not P1 and not P2
    log_n = sum(p.get('swaps', 0) for p in pools) if 'pools' in dir() else 0
    if GATE3_LOG and LOG_CMP[0] != log_n: f2(f'log row: {LOG_CMP[0]} log rows compared with v3-core of {log_n} swaps'); ok = False
    print(f'RESULT {"PASS" if ok else "FAIL"}: {done_pairs} pairs, {done_splits} splits, {compared} operations compared with v3-core, {LOG_CMP[0]} log rows; '
          f'proof1 findings {len(P1)}; proof2 findings {len(P2)}  ({time.time() - t:.0f}s)')
    json.dump({'pass': ok, 'pairs': done_pairs, 'splits': done_splits, 'compared': compared, 'log_rows_compared': LOG_CMP[0],
               'log_findings': [x for x in P1 + P2 if x.startswith('log row')][:50], 'proof1': P1[:200], 'proof2': P2[:200], 'original_approval_exhausted': EXHAUSTED,
               'v3step': RESULTS},
              open(os.path.join(run_dir, 'gate3.json'), 'w'), indent=1)
