"""Memory soak (docs/TESTS.md "Memory soak"): the real exchange module through its
public methods, a mixed workload of SOAK_OPS operations with one upgrade at SOAK_UPGRADE_AT, and its memory read
every 10,000 operations.

  python3 test/py/soak.py <run_dir> [ops] [upgrade_at] [seed]

The world is gate 1's (50 pools, ranged positions, 10 launches) with its faults off. Each step advances the clock 0.2
to 3 s and makes one operation: gate 1's mix (swaps, routed and large ones into rounds, adds, removes, collects,
launch buys and sells, cancels, claims, refused requests) or, about one step in eight, a standing order placed or
cancelled. Every 5,000 operations a full round of 200 large orders goes to one pool (gate 11's N_ROUND). The journal's
retention is set to one day, the smallest the settings allow, so compaction runs within the run."""
import os, sys, json, time, random, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate1 as G
from xc import *
from standingx import place, cancel, kind_limit, kind_stop, kind_trailing, kind_dca, kind_at
from standingref import sqrt_at
from lessons import rts, mem_size

MIB = 2 ** 20
PART = 32 * MIB
SAMPLE = 10_000
N_ROUND = 200
LN = math.log(1.0001)


def off_ticks(off): return int(math.log(1 + off) / LN)


class E_:   # the shape lessons.rts and lessons.mem_size read
    def __init__(self, e): self.p, self.pic, self.x = e.p, e.pic, e.x


def journal(e):
    j = e.q(e.x, 'getJournal')
    return {k: j.get(k) for k in ('rows', 'pulls', 'legs', 'forgotten', 'batches', 'held', 'retentionSec')}


def upgrade(e, wasm):
    """stop, upgrade to the same module, start (as SO-8's upgrade_walk)"""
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


def standing_op(w, rng, u, open_orders, counts):
    e = w.e
    if open_orders and rng.random() < 0.3:
        oid, owner = open_orders.pop(rng.randrange(len(open_orders)))
        r = cancel(e, owner, oid)
        counts['standing cancel'] = counts.get('standing cancel', 0) + 1
        return
    pid = rng.choice(list(w.pools)); pl = w.pools[pid]
    spot = e.pool(pid)['tick']
    zero = rng.random() < 0.5
    tin = pl['t0'] if zero else pl['t1']
    amount = rng.randrange(10 ** 18, 10 ** 21)
    d = off_ticks(rng.uniform(0.005, 0.15))
    x = rng.random()
    now_s = e.now() // 10 ** 9
    if x < 0.25: kind = kind_limit(sqrt_at(spot + d if zero else spot - d))
    elif x < 0.50: kind = kind_stop(sqrt_at(spot - d if zero else spot + d), rng.randrange(0, 301))
    elif x < 0.70: kind = kind_trailing(rng.randrange(50, 1501), rng.randrange(0, 301))
    elif x < 0.85: kind = kind_dca(rng.randrange(2, 7), rng.choice((3_600, 7_200, 14_400)), rng.randrange(100, 1001))   # the bounds the settings enforce: 1 h to 90 days
    else: kind = kind_at((now_s + rng.randrange(60, 7001)) * 10 ** 9, rng.randrange(100, 1001))
    name = list(kind.keys())[0]
    life = None if name in ('dca', 'at') else rng.choice((3_600, 86_400, None))   # a DCA's life must cover its slices
    r = place(e, u, pid, tin, amount, kind, keep=rng.random() < 0.5, life=life)
    if isinstance(r, dict) and 'ok' in r:
        oid = r['ok']['id'] if isinstance(r['ok'], dict) and 'id' in r['ok'] else r['ok']
        open_orders.append((oid, u))
        counts[f'standing {name}'] = counts.get(f'standing {name}', 0) + 1
    else:
        counts['standing refused'] = counts.get('standing refused', 0) + 1
        why = f"refused {name}: {str(r.get('err') if isinstance(r, dict) else r)[:50]}"
        counts[why] = counts.get(why, 0) + 1
    if len(open_orders) > 4000: open_orders[:] = open_orders[-4000:]


def full_round(w, rng, counts):
    """N_ROUND large orders on one pool, both ways, in one round (gate 11's full round)"""
    e = w.e
    pid = rng.choice(list(w.pools)); pl = w.pools[pid]
    joined = 0
    for k in range(N_ROUND):
        u = w.users[1 + k % (len(w.users) - 2)]
        tin, tout = (pl['t0'], pl['t1']) if k % 2 == 0 else (pl['t1'], pl['t0'])
        r = w.call(u, 'swap', (SwapArgs, e.swap_args(u, tin, 10 ** 23, [pid], tout)))
        if isinstance(r, dict) and 'ok' in r and r['ok'].get('stage', '').startswith('in round'): joined += 1
    counts['full rounds'] = counts.get('full rounds', 0) + 1
    counts['full round orders joined'] = counts.get('full round orders joined', 0) + joined


def standing_fires(e, cursor):
    n = 0
    while True:
        runs = e.q(e.x, 'standingRuns', (Nat, cursor), (Nat, 500))
        if not runs: break
        for i, r in runs: n += r['fired']; cursor = max(cursor, i + 1)
        if len(runs) < 500: break
    return n, cursor


def evaluate(samples, ops, up_at):
    K = len(samples) - 1
    m0 = samples[0]['memory_size']
    res = {}
    s1 = [(s['ops'], s['memory_size'], m0 + 2 * s['rts']['maxLive'] + 4 * PART) for s in samples if s['memory_size'] > m0 + 2 * s['rts']['maxLive'] + 4 * PART]
    res['S1 samples above the bound'] = s1
    mx = max(s['memory_size'] for s in samples)
    res['S2 largest memory_size'] = mx
    res['S2 margin under 3 GiB'] = 3 * 2 ** 30 - mx
    half = ops // 2
    first = [s for s in samples if s['ops'] <= half]; second = [s for s in samples if s['ops'] > half]
    L1 = max(s['rts']['maxLive'] for s in first); L2 = max(s['rts']['maxLive'] for s in second) if second else L1
    res['G1 maxLive first half, second half, bound'] = (L1, L2, 1.25 * L1 + PART)
    q3 = 3 * ops // 4
    m_a = max(s['memory_size'] for s in samples if s['ops'] <= q3); m_b = max((s['memory_size'] for s in samples if s['ops'] > q3), default=m_a)
    res['G2 memory first three quarters, last quarter, bound'] = (m_a, m_b, m_a + PART)
    samples = [s for s in samples if s['note'] != 'after the upgrade']   # the S4 reads start at the first sample after it
    pre = [s for s in samples if s['ops'] <= up_at]; post = [s for s in samples if s['ops'] > up_at][:2]
    mpre = max(s['memory_size'] for s in pre); hpre = max(s['rts']['heap'] for s in pre)
    s4 = [(s['ops'], s['memory_size'], s['rts']['heap']) for s in post
          if s['memory_size'] > m0 + 2 * s['rts']['maxLive'] + 4 * PART or s['memory_size'] > mpre + PART or s['rts']['heap'] > hpre + PART]
    res['S4 samples after the upgrade out of bounds'] = s4
    res['S4 before the upgrade: max memory, max heap'] = (mpre, hpre)
    res['lines'] = {'S1': not s1, 'S2': mx <= 1_610_612_736, 'G1': L2 <= 1.25 * L1 + PART, 'G2': m_b <= m_a + PART, 'S4': bool(post) and not s4}
    return res


def main():
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    ops = int(sys.argv[2]) if len(sys.argv) > 2 else 300_000
    up_at = int(sys.argv[3]) if len(sys.argv) > 3 else ops // 2
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 20261130
    wasm = os.environ['XC_WASM']
    t = time.time()
    G.wait_for_box()
    w = G.setup(seed)
    G.faults_off(w)
    w.final = False; w.carry = set(); w.pending_adds = []; w.blocks = G.Blocks(w)
    e = w.e
    e.set_settings(retentionSec=86_400)
    rng = random.Random(seed)
    counts, open_orders, samples, fires, cursor = {}, [], [], 0, 0
    clear_max = 0

    def sample(n, note=None):
        nonlocal fires, cursor, clear_max
        f, cursor = standing_fires(e, cursor); fires += f
        m = e.q(e.x, 'meters'); clear_max = max(clear_max, m.get('clear', 0))
        s = {'ops': n, 'sec': e.now() // 10 ** 9, 'wall': round(time.time() - t), 'memory_size': mem_size(E_(e)), 'rts': rts(E_(e)),
             'journal': journal(e), 'clear last': m.get('clear'), 'clear max': clear_max, 'standing fires': fires, 'counts': dict(counts), 'note': note}
        samples.append(s)
        with open(os.path.join(run_dir, 'soak-samples.jsonl'), 'a') as fh: fh.write(json.dumps(s, default=str) + '\n')
        print(f"  ops {n}: memory {s['memory_size'] // MIB} MiB, heap {s['rts']['heap'] // MIB} MiB, maxLive {s['rts']['maxLive'] // MIB} MiB, "
              f"forgotten {s['journal']['forgotten']}, fires {fires} ({s['wall']}s){' ' + note if note else ''}", flush=True)

    print(f'set up: {len(w.pools)} pools, {len(w.launches)} launches ({time.time() - t:.0f}s)', flush=True)
    sample(0, 'after setup')
    n = 0
    while n < ops:
        if n % 1000 == 999: G.wait_for_box(lambda: e.p.get_time())
        e.p.advance_time(int(rng.uniform(0.2, 3.0) * 10 ** 9)); e.run(1)
        u = w.users[1 + rng.randrange(len(w.users) - 2)]
        try:
            if n % 5000 == 4999: full_round(w, rng, counts)
            elif rng.random() < 0.125: standing_op(w, rng, u, open_orders, counts)
            else:
                f = G.pick(rng); counts[f.__name__] = counts.get(f.__name__, 0) + 1
                f(w, rng, u)
        except Exception as ex:
            counts['harness exceptions'] = counts.get('harness exceptions', 0) + 1
            if counts['harness exceptions'] <= 20: print(f'  op {n}: {type(ex).__name__}: {str(ex)[:200]}', flush=True)
        n += 1
        if n == up_at:
            sample(n, 'before the upgrade')
            upgrade(e, wasm)
            sample(n, 'after the upgrade')
        if n % SAMPLE == 0: sample(n)
    res = evaluate(samples, ops, up_at)
    c = samples[-1]['counts']
    buys = c.get('op_buy', 0) + c.get('op_sell', 0)
    standing = sum(v for k, v in c.items() if k.startswith('standing ') and k not in ('standing cancel', 'standing refused'))
    compactions = (samples[-1]['journal'].get('forgotten') or 0) > (samples[0]['journal'].get('forgotten') or 0) or \
                  (samples[-1]['journal'].get('batches') or 0) > (samples[0]['journal'].get('batches') or 0)
    res['not vacuous'] = {'ops': n, 'full rounds': c.get('full rounds', 0), 'standing placed': standing, 'standing fires': fires,
                          'launch buys and sells': buys, 'compaction': compactions}
    nv = n >= ops and c.get('full rounds', 0) >= 30 * ops // 300_000 and standing >= 10_000 * ops // 300_000 and \
         fires >= 1_000 * ops // 300_000 and buys >= 1_000 * ops // 300_000 and compactions
    res['lines']['not vacuous'] = nv
    res['information'] = {'clear max instructions': clear_max, 'counts': c, 'harness exceptions': c.get('harness exceptions', 0)}
    res['pass'] = all(res['lines'].values())
    res['seconds'] = round(time.time() - t)
    json.dump(res, open(os.path.join(run_dir, 'soak-result.json'), 'w'), indent=1, default=str)
    print(f"RESULT {'PASS' if res['pass'] else 'FAIL'}: soak {n} ops; lines {res['lines']}; largest memory {res['S2 largest memory_size'] // MIB} MiB")


if __name__ == '__main__':
    main()
