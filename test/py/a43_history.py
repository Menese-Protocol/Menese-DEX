"""Kept price history. Lines:
  1 log rows: a direct swap writes one row on its pool (kind swap, its row id, amount0/amount1 as the pool saw them,
    the pool's price, tick, liquidity and reserves after it); a two-pool swap writes one row on each pool with the
    same row id; a cleared round writes one round row;
  2 candles: across 30 hours of swaps (each hour's rounds cleared before the clock moves on), the hourly and daily candles recomputed from the log equal the stored ones
    (test/py/history_check.py); the open bucket ends the list; a bucket that ended with no subsequent row is written by the
    sweep;
  3 upgrade: every pool's log, candles and the history sizes read the same after an upgrade;
  4 archive: with historyArchiveBytes at its smallest (131,072), the sweep moves whole pages to an archive canister
    the exchange created; every pool's log read through the redirects equals the read before the move, also after an
    upgrade and after more rows; the archive holds exactly the moved rows;
  5 compacted outcomes: every finished row's outcome (added, removed, collected, swapped, refused) reads the same
    from getRow after compaction;
  6 no caller: a log row's fields are exactly the documented ones (none is a principal).
  python3 test/py/a43_history.py <run_dir>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import history_check as HC

for n in ('exchange', 'bytes', 'cycles', 'first', 'top', 'swap', 'round', 'hour', 'day'):
    NAMES[f'_{idl_hash(n)}'] = n
E = 10 ** 8
HOUR = 3_600 * 10 ** 9
LINES, INFO = {}, {}
STEP_FIELDS = {'seq', 'kind', 'pool', 'row', 'time', 'zeroForOne', 'amount0', 'amount1', 'sqrtPriceX96', 'tick', 'liquidity',
               'in0', 'in1', 'fee0', 'fee1', 'reserve0', 'reserve1'}


def plain(x):
    """a decoded value with principals as text: decoded principals compare by identity, not by value"""
    if isinstance(x, dict): return {k: plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)): return [plain(v) for v in x]
    return x.to_str() if hasattr(x, 'to_str') else x


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    if not ok: INFO.setdefault(k, []).append(str(why)[:400])
    print(f'  line {k} {"ok" if ok else "RED"}: {str(why)[:300]}', flush=True)


def last_rows(e, pid, n):
    c = e.q(e.x, 'swapsPage', (Nat, pid), (Opt(Nat), []), (Nat, 0))['count']
    if c == 0: return []
    after = c - n - 1
    p = e.q(e.x, 'swapsPage', (Nat, pid), (Opt(Nat), [] if after < 0 else [after]), (Nat, n))
    return p['rows']


def matches_pool(e, pid, r):
    v = e.pool(pid)
    return all(r[k] == v[k] for k in ('sqrtPriceX96', 'tick', 'liquidity', 'reserve0', 'reserve1'))


def out_leg(rc):
    return sum(g['amount'] for g in rc['legs'] if g['why'] == 'swap output')


def snapshot(e, pids):
    return {p: (HC.all_steps(e, p)[0], HC.stored_candles(e, p, 'hour'), HC.stored_candles(e, p, 'day')) for p in pids}


def main(run_dir):
    users = [who(1300 + i) for i in range(6)]
    e = Env(3, users)
    lp, a, b, c = users[:4]
    t0, t1, t2 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 100_000 * E, 100_000 * E)
    rB = e.call(lp, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': t1.to_str(), 'tokenB': t2.to_str(), 'fee': 3000, 'sqrtPriceX96': 2 ** 96}],
                                                   'lower': -887220, 'upper': 887220, 'amount0': 100_000 * E, 'amount1': 100_000 * E, 'minLiquidity': 0,
                                                   'deadlineSec': [], 'fromSubaccount': []}))
    e.settle()
    pA = [p['id'] for p in e.q(e.x, 'listPools') if {pstr(p['token0']), pstr(p['token1'])} == {t0.to_str(), t1.to_str()}][0]
    pB = [p['id'] for p in e.q(e.x, 'listPools') if {pstr(p['token0']), pstr(p['token1'])} == {t1.to_str(), t2.to_str()}][0]
    z01 = pstr(e.pool(pA)['token0']) == t0.to_str()

    # 1: a direct swap, a two-pool swap, a round
    r = e.swap(a, t0, 10 * E, [pA], t1)
    rows = last_rows(e, pA, 1)
    ok = 'ok' in r and len(rows) == 1 and HC.variant(rows[0]['kind']) == 'swap' and rows[0]['row'] == r['ok']['row'] and matches_pool(e, pA, rows[0])
    if ok:
        x = rows[0]; got_in, got_out = (x['amount0'], -x['amount1']) if z01 else (x['amount1'], -x['amount0'])
        ok = got_in == 10 * E and got_out == out_leg(r['ok']) and x['zeroForOne'] == z01 and set(x) == STEP_FIELDS
    line(1, ok, f'direct swap: {str(rows)[:300]}')
    line(6, rows and set(rows[0]) == STEP_FIELDS, f'fields {sorted(rows[0]) if rows else None}')
    nA, nB = e.q(e.x, 'swapsPage', (Nat, pA), (Opt(Nat), []), (Nat, 0))['count'], e.q(e.x, 'swapsPage', (Nat, pB), (Opt(Nat), []), (Nat, 0))['count']
    r2 = e.swap(b, t0, 5 * E, [pA, pB], t2)
    ra, rb = last_rows(e, pA, 1), last_rows(e, pB, 1)
    nA2, nB2 = e.q(e.x, 'swapsPage', (Nat, pA), (Opt(Nat), []), (Nat, 0))['count'], e.q(e.x, 'swapsPage', (Nat, pB), (Opt(Nat), []), (Nat, 0))['count']
    line(1, 'ok' in r2 and (nA2, nB2) == (nA + 1, nB + 1) and ra[0]['row'] == rb[0]['row'] == r2['ok']['row'] and matches_pool(e, pA, ra[0]) and matches_pool(e, pB, rb[0]),
         f'two pools: counts {(nA, nB)} -> {(nA2, nB2)}; rows {ra[0]["row"] if ra else None} {rb[0]["row"] if rb else None} receipt {r2.get("ok", r2).get("row") if "ok" in r2 else r2}')
    e.settle()
    big = e.swap(c, t0, 30_000 * E, [pA], t1)
    st = big.get('ok', {}).get('stage', '')
    e.settle()
    rr = [x for x in HC.all_steps(e, pA)[0] if HC.variant(x['kind']) == 'round']
    line(1, e.has_rounds and 'ok' in big and len(rr) >= 1 and any(x['row'] == big['ok']['row'] for x in rr) and matches_pool(e, pA, last_rows(e, pA, 1)[0]),
         f'round: stage {st}; round rows {[(x["row"], x["amount0"], x["amount1"]) for x in rr][:3]}; big row {big.get("ok", {}).get("row")}')

    # 2: 30 hours of swaps, two days of buckets
    INFO['30h swaps not ok'] = []
    routed, direct = [], []
    for h in range(30):
        for k in range(3):
            x = e.swap(users[h % 4], t0 if (h + k) % 2 else t1, (1 + k) * E, [pA], t1 if (h + k) % 2 else t0)
            if 'ok' not in x: INFO['30h swaps not ok'].append((h, k, 'pA', str(x)[:160]))
            elif not x['ok']['stage'].startswith('in '): direct.append(x['ok']['row'])
            if h % 3 == 0:
                x = e.swap(users[(h + 1) % 4], t0, E, [pA, pB], t2)
                if 'ok' not in x: INFO['30h swaps not ok'].append((h, k, 'pA,pB', str(x)[:160]))
                else: routed.append(x['ok']['row'])
        # the hour's rounds clear (settle moves the clock to their due time) before the clock moves on; a swap whose
        # round is due after its deadline is refused (DESIGN §7), which would leave pB with no rows
        e.settle()
        e.p.advance_time(HOUR + 7 * 60 * 10 ** 9); e.run(2)
    e.settle()
    # a row in the current hour on both pools, so that each has a bucket still open when the candles are read
    e.swap(users[0], t0, E, [pA], t1); e.swap(users[1], t0, E, [pA, pB], t2)
    e.settle()
    f, info = HC.check(e, [pA, pB])
    INFO['check_after_30h'] = info
    # line 1 over every swap of the loop filled at once on pA: exactly one log row of kind swap carries its row id
    logA = HC.all_steps(e, pA)[0]
    by_row = {}
    for x in logA:
        if HC.variant(x['kind']) == 'swap': by_row[x['row']] = by_row.get(x['row'], 0) + 1
    missing = [rid for rid in direct if by_row.get(rid) != 1]
    line(1, len(direct) >= 20 and not missing, f'swaps filled at once in the 30 hours: {len(direct)}; without exactly one log row: {missing[:10]}')
    INFO['routed swaps after 30h (row, stage, result, legs)'] = [
        (rid, v[0]['stage'], v[0]['result'], [(g['why'], g['amount'], pstr(g['token'])) for g in v[0]['legs']])
        for rid in routed[:12] for v in [e.q(e.x, 'getRow', (Nat, rid))] if v]
    INFO['per pool after 30h'] = {p: {'rows': len(HC.all_steps(e, p)[0]), 'hour candles': len(HC.stored_candles(e, p, 'hour')),
                                      'hour candles closed': sum(1 for x in HC.stored_candles(e, p, 'hour') if x['seq'])} for p in (pA, pB)}
    hours = HC.stored_candles(e, pA, 'hour')
    # pA has rows in each of the 30 hours and in the current one: 30 closed hourly candles and the open one
    line(2, not f and len(hours) == 31 and not hours[-1]['seq'] and all(x['seq'] for x in hours[:-1]), f'{f[:3]} {info}; pA hourly {len(hours)}; last seq {hours[-1]["seq"] if hours else None}')
    # a quiet bucket: no row after it; the sweep writes it once it has ended
    closed_before = sum(1 for x in HC.stored_candles(e, pB, 'hour') if x['seq'])
    e.p.advance_time(2 * HOUR); e.settle(); e.p.advance_time(6 * 10 ** 9); e.run(4)
    hb = HC.stored_candles(e, pB, 'hour')
    line(2, sum(1 for x in hb if x['seq']) == closed_before + 1 and hb[-1]['seq'], f'quiet bucket: closed {closed_before} -> {sum(1 for x in hb if x["seq"])}; last {hb[-1] if hb else None}')

    # 3: upgrade
    pids = [pA, pB]
    s0, i0 = snapshot(e, pids), e.q(e.x, 'getHistoryInfo')
    e.stop_upgrade_start()
    s1, i1 = snapshot(e, pids), e.q(e.x, 'getHistoryInfo')
    keep = ('swapRows', 'swapBase', 'swapHeldBytes', 'candleRows', 'openCandles', 'outcomeBytes')
    line(3, s0 == s1 and all(i0[k] == i1[k] for k in keep), f'rows {[len(s0[p][0]) for p in pids]} -> {[len(s1[p][0]) for p in pids]}; info {[(k, i0[k], i1[k]) for k in keep if i0[k] != i1[k]]}')

    # 5 (first part): every finished row's outcome now
    before = {}
    for rid in range(e.q(e.x, 'rowCount')):
        v = e.q(e.x, 'getRow', (Nat, rid))
        if v and v[0]['outcome'] and v[0]['stage'] not in ('compacted',): before[rid] = v[0]['outcome'][0]
    # 4: archive
    while e.q(e.x, 'getHistoryInfo')['swapRows'] < 700:
        e.swap(a, t0, E, [pA, pB], t2); e.swap(b, t2, E, [pB, pA], t0)
    e.settle()
    R0 = {p: HC.all_steps(e, p)[0] for p in pids}
    e.set_settings(historyArchiveBytes=131_072)
    for _ in range(6): e.p.advance_time(6 * 10 ** 9); e.run(4)
    e.settle()
    hi = e.q(e.x, 'getHistoryInfo')
    INFO['after_move'] = {k: hi[k] for k in ('swapRows', 'swapBase', 'swapHeldBytes', 'moves', 'creates', 'fails', 'lastError')}
    INFO['after_move']['archives'] = [(pstr(x['canister']), x['first'], x['top']) for x in hi['archives']]
    R1 = {p: HC.all_steps(e, p) for p in pids}
    arc_ok = len(hi['archives']) == 1 and hi['swapBase'] >= 512 and hi['swapBase'] % 256 == 0 and hi['swapHeldBytes'] <= 131_072
    if hi['archives']:
        ai = e.q(hi['archives'][0]['canister'], 'info')
        INFO['archive_info'] = {k: (pstr(v) if hasattr(v, 'to_str') else v) for k, v in ai.items()}
        arc_ok = arc_ok and ai['top'] == hi['swapBase'] and ai['first'] == 0 and pstr(ai['exchange']) == e.x.to_str()
    line(4, arc_ok and all(R1[p][0] == R0[p] for p in pids) and sum(R1[p][1] for p in pids) >= 1,
         f'{INFO["after_move"]}; equal {[R1[p][0] == R0[p] for p in pids]}; hops {[R1[p][1] for p in pids]}')
    f, info = HC.check(e, pids)
    line(4, not f, f'candles after the move: {f[:3]} {info}')
    e.stop_upgrade_start()
    line(4, all(HC.all_steps(e, p)[0] == R0[p] for p in pids), 'after an upgrade the reads across the archive differ')
    for _ in range(10): e.swap(a, t0, E, [pA, pB], t2)
    e.settle()
    R2 = {p: HC.all_steps(e, p)[0] for p in pids}
    line(4, all(R2[p][:len(R0[p])] == R0[p] and len(R2[p]) == len(R0[p]) + 10 for p in pids), f'more rows: {[(len(R0[p]), len(R2[p])) for p in pids]}')
    # a second move once the log grows again, to the same archive. The clock stays still while the log grows, so no
    # move runs meanwhile; the log then holds more whole pages than one move call takes (MOVE_PAGES = 16) plus two,
    # so the first call moves 16 pages and whole pages stay behind it (the case test/plants/archive_drop_page.py needs)
    grow_to = e.q(e.x, 'getHistoryInfo')['swapBase'] + (16 + 3) * 256 + 10
    while e.q(e.x, 'getHistoryInfo')['swapRows'] < grow_to:
        x = e.swap(b, t0, E // 100, [pA, pB], t2)
        if 'ok' not in x: raise AssertionError(f'growing the log: a swap was refused: {str(x)[:200]}')
    # the sweep runs on its timer: the clock moves so that it runs (moves are made by its archive task)
    e.settle()
    for _ in range(5): e.p.advance_time(6 * 10 ** 9); e.run(4)
    hi2 = e.q(e.x, 'getHistoryInfo')
    try:
        R3 = {p: HC.all_steps(e, p)[0] for p in pids}
        f3, _info3 = HC.check(e, pids)     # every row of each pool, seqs 0..n-1, across the archive, candles from the log
    except AssertionError as ex:
        R3, f3 = {p: [] for p in pids}, [f'reading the log failed: {ex}']
    line(4, hi2['swapBase'] >= hi['swapBase'] + 16 * 256 and len(hi2['archives']) == 1 and all(R3[p][:len(R2[p])] == R2[p] for p in pids) and not f3,
         f'second move: base {hi["swapBase"]} -> {hi2["swapBase"]}; archives {len(hi2["archives"])}; findings {f3[:3]}; info after {hi2}')

    # 5: compaction
    pos = pos_id(e.add(c, pA, -6000, 6000, 50 * E, 50 * E)['ok'])
    # one direction per round: two opposite swaps in one round net out and the pool earns no fee from them
    for _ in range(3):
        e.swap(a, t0, 30 * E, [pA], t1); e.settle()
        e.swap(a, t1, 30 * E, [pA], t0); e.settle()
    INFO['collect at 5'] = str(e.collect(c, pos))[:300]
    e.remove(c, pos, e.position(pos)['liquidity'] // 2)
    # a refused row: a swap whose round clears after its deadline (refused at the clear, DESIGN §7)
    # (a large swap waits in a round, as line 1's does; deadlineSec counts seconds from now)
    INFO['refused at 5'] = str(e.swap(c, t0, 30_000 * E, [pA], t1, deadline=1))[:200]
    e.p.advance_time(5 * 10 ** 9)
    e.settle()
    for rid in range(e.q(e.x, 'rowCount')):
        v = e.q(e.x, 'getRow', (Nat, rid))
        if v and v[0]['outcome'] and v[0]['stage'] != 'compacted': before[rid] = v[0]['outcome'][0]
    e.set_settings(retentionSec=86_400)
    for _ in range(4):
        e.p.advance_time(2 * 86_400 * 10 ** 9); e.settle()
        for _ in range(10): e.p.advance_time(6 * 10 ** 9); e.run(3)
    kinds, same, diff, compacted = {}, 0, [], 0
    for rid, o in before.items():
        v = e.q(e.x, 'getRow', (Nat, rid))
        if not v or v[0]['stage'] != 'compacted': continue
        compacted += 1
        k = HC.variant(o)
        kinds[k] = kinds.get(k, 0) + 1
        if v[0]['outcome'] and plain(v[0]['outcome'][0]) == plain(o): same += 1
        else: diff.append((rid, o, v[0]['outcome']))
    INFO['compaction'] = {'rows_with_outcome': len(before), 'compacted': compacted, 'kinds': kinds, 'differ': diff[:5]}
    line(5, compacted >= len(before) * 9 // 10 and not diff and set(kinds) >= {'added', 'removed', 'collected', 'swapped', 'refused'},
         INFO['compaction'])
    line(4, e.books_ok(), 'books')
    res = {'lines': LINES, 'info': INFO, 'pass': all(LINES.values()) and len(LINES) == 6}
    json.dump(res, open(os.path.join(run_dir, 'a43_history.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if res["pass"] else "FAIL"}: kept history {LINES}')


if __name__ == '__main__':
    d = sys.argv[1]; os.makedirs(d, exist_ok=True)
    main(d)
