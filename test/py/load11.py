"""Gate 11: load (pass line in docs/TESTS.md). PocketIC only.

Real ticks: 500 initialized ticks on the first pool, 200 ranges on each hub pool; ICRC ledgers on the same
PocketIC. Swaps sent 1, 10 and 100 at a time over one, two and three pools; a full round of large orders;
a launch's opening round with 200 buys. Proof 1: the exchange's meters. Proof 2: cycles of one isolated
step for the two heaviest messages.
  python3 test/py/load11.py <run_dir>"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from gate_g import *

E = 10 ** 8
LIMIT = 20_000_000_000
DOC_CYCLES_PER_INSTR = 0.4      # the IC's published price, application subnet, 13 nodes (reported beside the measured one)
CALIBRATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '.build', 'calibrate.wasm')
N_ROUND = 200
FINDINGS = []


def finding(x): FINDINGS.append(x); print('  FINDING', x, flush=True)


def open_pair(e, u, ta, tb, fee, lo, hi, a, b):
    t0, t1 = sorted([ta, tb], key=lambda c: c.bytes)
    return e.call(u, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': t0.to_str(), 'tokenB': t1.to_str(), 'fee': fee, 'sqrtPriceX96': 2 ** 96}],
                                                        'lower': lo, 'upper': hi, 'amount0': a, 'amount1': b, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))


def pool_of(e, ta, tb):
    for p in e.q(e.x, 'listPools'):
        if {pstr(p['token0']), pstr(p['token1'])} == {ta.to_str(), tb.to_str()}: return p['id']
    raise AssertionError('no pool')


def ranges(e, owners, pid, n, width0=60):
    """n positions with distinct ranges around the price: 2n initialized ticks"""
    for i in range(n):
        u = owners[i % len(owners)]
        r = e.add(u, pid, -width0 * (i + 1), width0 * (i + 1), 2 * E, 2 * E)
        if 'ok' not in r: raise AssertionError(f'range {i}: {r}')


def answer_all(e, msgs, step_ns=10 ** 8, most=4000):
    """tick until every message has its reply; returns (replies, ticks, wall seconds)"""
    t, out, n = time.time(), {}, 0
    while len(out) < len(msgs) and n < most:
        e.p.advance_time(step_ns); e.run(1); n += 1
        for k, m in enumerate(msgs):
            if k not in out:
                st = e.status(m)
                if st is not None: out[k] = st
    return out, n, time.time() - t


def cycles(e): return e.p.get_cycles_balance(e.x)


def calibrate(e):
    """cycles per instruction on this subnet for a module built as the exchange is (test/harness/Calibrate.mo):
    burn(n) at three loop lengths; the price is the cycle difference over the instruction difference, and the
    two pairs must agree to 1% (a fixed fee left in either would show as a difference)"""
    w = open(CALIBRATE, 'rb').read()
    cid = e.pic.p.create_canister(); e.pic.p.add_cycles(cid, 10 ** 15)
    e.pic.install_raw(cid, w, enc(), 'install')
    pts = []
    for n in (1_000_000, 26_000_000, 51_000_000):
        c0 = e.p.get_cycles_balance(cid)
        ins = e.call(e.ledgers[0], cid, 'burn', (Nat64, n))
        pts.append((ins, c0 - e.p.get_cycles_balance(cid)))
    (i0, c0), (i1, c1), (i2, c2) = pts
    p1, p2 = (c1 - c0) / (i1 - i0), (c2 - c0) / (i2 - i0)
    if abs(p1 - p2) > 0.01 * p2: finding(f'calibration pairs disagree: {p1} and {p2} cycles per instruction')
    return p2, pts


def isolated(e, due_ns, done, price):
    """instructions of the message that runs when `due_ns` passes, from cycles. Time moves in steps of one
    second with one PocketIC round each; the step in which the clearing meter moves is the heavy step, and
    the step just before it, with nothing due, is the idle step."""
    if e.now() > due_ns - 3 * 10 ** 9:
        finding('too late to isolate the clearing step'); return 0, 0, 0
    e.p.set_time(due_ns - 3 * 10 ** 9); e.run(30)
    last = e.q(e.x, 'meters')['lastClear']; prev = heavy = None
    for _ in range(8):
        c = cycles(e); e.p.advance_time(10 ** 9); e.run(1); d = c - cycles(e)
        if e.q(e.x, 'meters')['lastClear'] != last: heavy = d; break
        prev = d
    if heavy is None or prev is None or not done():
        finding(f'the heavy message was not isolated (heavy {heavy}, idle {prev}, done {done()})'); return 0, heavy or 0, prev or 0
    return (heavy - prev) / price, heavy, prev


def main(run_dir):
    users = [who(400 + i) for i in range(N_ROUND + 12)]
    lps, up = users[:4], users[4]
    t_start = time.time()
    e = GEnv(users, ntokens=4)
    t0, t1, t2, t3 = e.ledgers
    topo = e.p._instance_get('_/topology')['subnet_configs']
    subnet = [{'kind': v['subnet_kind'], 'cost': v['cost_schedule'], 'instructions': v['instruction_config']} for v in topo.values()]
    price, cal = calibrate(e)
    subnet.append({'measured cycles per instruction': round(price, 4), 'published price': DOC_CYCLES_PER_INSTR, 'calibration (instructions, cycles)': cal})
    print('calibration', subnet[-1], flush=True)
    rows, M = [], lambda: e.q(e.x, 'meters')
    # pools with real ticks
    open_pair(e, lps[0], t0, t1, 3000, -887220, 887220, 20_000 * E, 20_000 * E)
    open_pair(e, lps[0], t1, t2, 3000, -887220, 887220, 20_000 * E, 20_000 * E)
    open_pair(e, lps[0], t2, t3, 3000, -887220, 887220, 20_000 * E, 20_000 * E)
    p01, p12, p23 = pool_of(e, t0, t1), pool_of(e, t1, t2), pool_of(e, t2, t3)
    ranges(e, lps, p01, 250)
    ranges(e, lps, p12, 200); ranges(e, lps, p23, 200)
    ticks = {pid: e.pool(pid)['ticks'] for pid in (p01, p12, p23)}
    if ticks[p01] < 500 or ticks[p12] < 400 or ticks[p23] < 400: finding(f'initialized ticks {ticks}')
    e.settle()
    traders = users[12:]
    routes = {1: ([p01], t0, t1), 2: ([p01, p12], t0, t2), 3: ([p01, p12, p23], t0, t3)}
    # swaps 1, 10 and 100 at a time
    for n in (1, 10, 100):
        for hops, (route, tin, tout) in routes.items():
            msgs = []
            for k in range(n):
                fwd = k % 2 == 0
                r, a, b = (route, tin, tout) if fwd else (list(reversed(route)), tout, tin)
                msgs.append(e.submit(traders[k], e.x, 'swap', (SwapArgs, e.swap_args(traders[k], a, E // 2, r, b))))
            rep, ticks_n, wall = answer_all(e, msgs)
            e.settle()
            bad = [str(v)[:120] for v in rep.values() if not isinstance(v, dict) or 'ok' not in v]
            stages = {}
            for v in rep.values():
                st = v.get('ok', {}).get('stage', 'refused') if isinstance(v, dict) else 'reject'
                stages[st] = stages.get(st, 0) + 1
            m = M()
            rows.append({'what': f'{n} swaps at once, {hops} pool{"s" if hops > 1 else ""}', 'answered': len(rep), 'sent': n, 'ticks': ticks_n,
                         'wall_s': round(wall, 2), 'entry_max': m['entryMax'], 'commit_max': m['commitMax'], 'stages': stages})
            print(rows[-1], flush=True)
            if len(rep) != n: finding(f'{n}x{hops}: {n - len(rep)} not answered')
            if bad: finding(f'{n}x{hops}: refused {bad[:2]}')
            if not e.books_ok(): finding(f'{n}x{hops}: books {e.books_check()}')
    # the cost of one honest swap, one at a time (the payability check's added cycles and latency are
    # read by comparing this row between builds; a measurement, with no pass bound of its own)
    cyc, tk = [], []
    for k in range(20):
        e.settle(); c0 = cycles(e)
        m1 = e.submit(traders[k], e.x, 'swap', (SwapArgs, e.swap_args(traders[k], t0, E // 2, [p01], t1)))
        n_t = 0
        while e.status(m1) is None and n_t < 400: e.run(1); n_t += 1
        e.settle(); cyc.append(c0 - cycles(e)); tk.append(n_t)
    rows.append({'what': 'one honest swap at a time, 20 times', 'cycles_mean': round(sum(cyc) / len(cyc)), 'cycles_max': max(cyc),
                 'ticks_to_reply_mean': round(sum(tk) / len(tk), 2), 'ticks_to_reply_max': max(tk)})
    print(rows[-1], flush=True)
    # a full round of large orders on the first pool
    msgs = []
    for k in range(N_ROUND):
        fwd = k % 2 == 0
        a, b = (t0, t1) if fwd else (t1, t0)
        msgs.append(e.submit(traders[k], e.x, 'swap', (SwapArgs, e.swap_args(traders[k], a, 300 * E + k * E, [p01], b, deadline=86_400))))
    rep, ticks_n, wall = answer_all(e, msgs, step_ns=10 ** 6)
    in_round = sum(1 for v in rep.values() if isinstance(v, dict) and v.get('ok', {}).get('stage') == 'in round')
    rd = e.q(e.x, 'getRound', (Nat, p01))
    if not rd or len(rd[0]['orders']) != N_ROUND: finding(f'round holds {len(rd[0]["orders"]) if rd else 0} orders, {in_round} replies said in round')
    before_clear = M()['lastClear']
    instr, heavy, idle = isolated(e, rd[0]['dueAt'], lambda: e.q(e.x, 'getRound', (Nat, p01)) == [], price)
    m = M()
    rows.append({'what': f'a round of {N_ROUND} large orders, cleared', 'answered': len(rep), 'sent': N_ROUND, 'ticks': ticks_n, 'wall_s': round(wall, 2),
                 'clear_meter': m['lastClear'], 'clear_from_cycles': int(instr), 'cycles_step': heavy, 'cycles_idle_step': idle})
    print(rows[-1], flush=True)
    if m['lastClear'] == before_clear: finding('the clearing meter did not move')
    elif not (m['lastClear'] / 1.5 <= instr <= m['lastClear'] * 1.5): finding(f'round clearing: meter {m["lastClear"]} against cycles {int(instr)}')
    e.settle(200)
    if not e.books_ok(): finding(f'after the round: books {e.books_check()}')
    # a launch's opening round with 200 buys
    launch_module(e, up)
    lr = e.launch(users[5], 'Load token', 'LOAD', 10_000)
    if 'ok' not in lr: finding(f'launch {lr}'); return rows, subnet
    lid = lr['ok']['id']
    for _ in range(200):
        if e.view(lid)['stage'] == 'opening round': break
        e.p.advance_time(5 * 10 ** 8); e.run(2)
    if e.view(lid)['stage'] != 'opening round': finding(f'launch not open: {e.view(lid)["stage"]}'); return rows, subnet
    e.launch_ledgers[e.view(lid)['ledger'][0]] = 10_000
    v = e.view(lid)
    per = max(1, (v['openingCapNet'] * 9 // 10) // N_ROUND)
    # sent in waves no larger than maxInFlightPerToken (all 200 pull the same quote token), each wave answered
    # before the next, so the opening holds all 200 orders when it clears
    wave = e.q(e.x, 'getSettings')['maxInFlightPerToken']
    rep, ticks_n, wall = {}, 0, 0.0
    for w0 in range(0, N_ROUND, wave):
        msgs = [e.submit(traders[k], e.x, 'launchBuy', (BuyArgs, {'launch': lid, 'amountIn': per + per // 50, 'minOut': 0, 'deadlineSec': [], 'to': [], 'fromSubaccount': []}))
                for k in range(w0, min(N_ROUND, w0 + wave))]
        r_, t_, w_ = answer_all(e, msgs, step_ns=10 ** 6)
        rep.update({w0 + k: v for k, v in r_.items()}); ticks_n += t_; wall += w_
        if e.now() >= e.view(lid)['openingEnds']: finding('the opening ended before all waves were in'); break
    ok_n = sum(1 for x in rep.values() if isinstance(x, dict) and 'ok' in x)
    before_clear = M()['lastClear']
    instr, heavy, idle = isolated(e, e.view(lid)['openingEnds'], lambda: e.view(lid)['stage'] == 'live', price)
    m = M()
    rows.append({'what': f'a launch opening round of {N_ROUND} buys, cleared', 'answered': len(rep), 'accepted': ok_n, 'sent': N_ROUND, 'ticks': ticks_n,
                 'wall_s': round(wall, 2), 'clear_meter': m['lastClear'], 'clear_from_cycles': int(instr), 'cycles_step': heavy, 'cycles_idle_step': idle})
    print(rows[-1], flush=True)
    if ok_n != N_ROUND: finding(f'opening buys accepted {ok_n} of {N_ROUND}')
    if m['lastClear'] == before_clear: finding('the opening clearing meter did not move')
    elif not (m['lastClear'] / 1.5 <= instr <= m['lastClear'] * 1.5): finding(f'opening clearing: meter {m["lastClear"]} against cycles {int(instr)}')
    e.settle(200)
    if not e.books_ok(): finding(f'after the opening: books {e.books_check()}')
    m = M()
    for k in ('entryMax', 'commitMax', 'clearMax'):
        if m[k] >= LIMIT: finding(f'{k} {m[k]} is not under {LIMIT}')
    rows.append({'what': 'largest of each kind over the whole run', 'entry_max': m['entryMax'], 'commit_max': m['commitMax'], 'clear_max': m['clearMax'],
                 'setup_and_run_wall_s': round(time.time() - t_start)})
    return rows, subnet


def table(rows, subnet):
    out = ['# Load numbers (gate 11, PocketIC)', '', f'PocketIC subnet: {subnet}. Instruction counts are from the exchange\'s own meters',
           '(`performanceCounter`) unless marked "from cycles". Wall times are this build machine\'s, for reference only.', '',
           'The exchange keeps the largest entry and commit it has metered, so those two columns are the largest so far in the run,',
           'up to and including that row.', '',
           '| Measured | Sent | Answered | PocketIC rounds | Largest entry so far | Largest commit so far | Clearing (meter) | Clearing (from cycles) |', '|---|---|---|---|---|---|---|---|']
    f = lambda v: '' if v is None else (f'{v / 1e6:,.1f} M' if isinstance(v, int) and v > 10 ** 5 else str(v))
    for r in rows:
        out.append(f"| {r['what']} | {r.get('sent', '')} | {r.get('answered', '')} | {r.get('ticks', '')} | {f(r.get('entry_max'))} | {f(r.get('commit_max'))} | "
                   f"{f(r.get('clear_meter', r.get('clear_max')))} | {f(r.get('clear_from_cycles'))} |")
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    try: rows, subnet = main(run_dir)
    except Exception as ex:
        import traceback; traceback.print_exc()
        rows, subnet = [], []; finding(f'exception {type(ex).__name__}: {str(ex)[:300]}')
    open(os.path.join(run_dir, 'LOAD-NUMBERS.md'), 'w').write(table(rows, subnet))
    ok = not FINDINGS
    print(f'RESULT {"PASS" if ok else "FAIL"}: {len(rows)} measurements; findings {len(FINDINGS)}  ({time.time() - t:.0f}s)')
    json.dump({'pass': ok, 'findings': FINDINGS, 'rows': rows, 'subnet': subnet}, open(os.path.join(run_dir, 'load11.json'), 'w'), indent=1, default=str)
