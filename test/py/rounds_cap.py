"""Large orders and the two-round rule (src/Settings.mo Rounds).

An order is large when its output from the first pool is at least roundEntryBps of that pool's reserve of the coin
taken out (5,000: half). A large order waits for the pool's round. In each clear before its last, the round fills it
inside the band (Round.bandBps, three times the pool fee), as before. At its maxRounds-th clear (2) its rest trades
first, as its own swap, to the order's own price limit, and only then does the round's batch run. Anything left past
the limit comes back. The world: one full-range pool of 1,000 and 1,000 at price 1, fee 0.3%.

Lines:
  1 entry: an order taking 48.5% of the reserve fills at once; one taking 51.5% waits for the round; with
    roundEntryBps 9,000, the 60% order of line 2 fills at once (the reference for lines 2, 4 and 5).
  2 two clears: an order taking 60% (input 1,500) is still carried after the first clear (rounds 1). After the
    second clear it has ended: done (paid), one output leg, no carry, no round open. Its output is the output of the
    same swap made at once in a twin world (largest order line 9,000), less at most 2 units of rounding. Its ledger
    balances equal its legs, and the books are equal.
  3 the limit: the same order with a price limit at half the opening price fills its rest only to the limit. Its
    unfilled part comes back as a leg, the row says so, the pool ends at the limit or above, and the balances equal
    the legs.
  4 a joiner: once the big order is in its round, a small swap the same way waits. It does not join that round: it
    is in the round that clears after it. A small swap the other way trades at once. The joiner, after selling back
    all it bought, has less of token0 than before (its round trip loses), and the big order's output is at least
    line 2's (the other-way swap before its clear moved the price its way).
  5 maxRounds 1: the big order ends at its first clear, as its own swap, with line 2's output.
  6 settings: dao_settings schedules roundEntryBps 6,000 and maxRounds 3; getRoundSettings shows them pending, then
    current after the delay; an order taking 55% then fills at once.
  7 upgrade: on the build before this rule (XC_OLD_WASM) a large order that the rounds carried (largeOrderBps 10)
    is in its third round when the exchange is upgraded to this build (XC_UPGRADE_WASM). After the upgrade the
    order's next clear is its last (it has met at least maxRounds - 1 rounds): it ends, and the books are equal.
    getRoundSettings answers the install argument's values.

  XC_WASM=<module> XC_UPGRADE_WASM=<steady module> XC_OLD_WASM=<module of a7380c1> python3 test/py/rounds_cap.py <run_dir>"""
import json, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ['GATE6_CARRY'] = '1'
from xc import *

LINES = {}
E = 10 ** 8
FEE = 3000
LEDGER_FEE = 10_000
Q96 = 1 << 96
Q192 = 1 << 192
BIG_IN = 1500 * E      # output 60% of the reserve


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:700], flush=True)


def world(entry=5000, maxr=2, wasm=None):
    class W(Env):
        def rounds(self): return {'roundEntryBps': entry, 'maxRounds': maxr}
    lp, big, j = who(7100), who(7101), who(7102)
    e = W(2, [lp, big, j], exchange_wasm=wasm)
    t0, t1 = e.ledgers
    e.open_pool(lp, FEE, Q96, -887220, 887220, 1000 * E, 1000 * E)
    e.settle(30, hold=False)
    pid = e.q(e.x, 'listPools')[0]['id']
    return e, pid, big, j, t0, t1


def gross_for_share(share, liquidity):
    """input of token0 whose output on the full-range pool at price 1 is `share` of the token1 reserve, fee on top"""
    net = math.ceil(liquidity * share / (1 - share))
    return math.ceil(net * 1_000_000 / (1_000_000 - FEE)) + 1


def clear(e):
    """one clear: the clock to past the round's due time, the round runs, payouts settle without moving to the next"""
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle(60, hold=True)


def row(e, rid): return e.q(e.x, 'getRow', (Nat, rid))[0]
def legs(r, why): return [l['amount'] for l in r['legs'] if l['why'] == why]
def stage(r): return r.get('ok', {}).get('stage', str(r)[:120])


def balances_match(e, u, rid, gross, b0):
    """token0 spent = input + pull fee - (returned legs - fee each); token1 got = output legs - fee each"""
    t0, t1 = e.ledgers
    r = row(e, rid)
    back = sum(x - LEDGER_FEE for x in legs(r, 'unfilled part') + legs(r, 'refund'))
    out = sum(x - LEDGER_FEE for x in legs(r, 'swap output'))
    d0, d1 = b0[0] - e.bal(t0, u), e.bal(t1, u) - b0[1]
    return d0 == gross + LEDGER_FEE - back and d1 == out, f'spent {d0} (want {gross + LEDGER_FEE - back}), got {d1} (want {out})'


def instant_output():
    e, pid, big, _, t0, t1 = world(9000, 2)
    r = e.swap(big, t0, BIG_IN, [pid], t1)
    e.settle(60, hold=False)
    line(1, stage(r) == 'done', f'the same 60% swap with roundEntryBps 9,000 fills at once: {stage(r)!r}')
    if stage(r) != 'done': raise SystemExit('rounds_cap: 1:RED (no instant reference)')
    return legs(row(e, r['ok']['row']), 'swap output')[0]


def case_entry():
    for share, want_round in ((0.485, False), (0.515, True)):
        e, pid, big, _, t0, t1 = world()
        a = gross_for_share(share, e.pool(pid)['liquidity'])
        r = e.swap(big, t0, a, [pid], t1)
        st = stage(r)
        line(1, st.startswith('in round') == want_round and ('ok' in r), f'{share:.1%} of the reserve: {st!r}')


def case_two_clears(want_out):
    e, pid, big, _, t0, t1 = world()
    b0 = [e.bal(l, big) for l in e.ledgers]
    r = e.swap(big, t0, BIG_IN, [pid], t1); rid = r['ok']['row']
    line(2, stage(r).startswith('in round'), f'placed: {stage(r)!r}')
    clear(e)
    c = e.q(e.x, 'getCarry', (Nat, rid))
    line(2, bool(c) and c[0]['rounds'] == 1 and c[0]['left'] > 0, f'after the first clear: carry {c}')
    clear(e)
    e.settle(60, hold=False)
    rr = row(e, rid); outs = legs(rr, 'swap output')
    line(2, rr['stage'] == 'done' and len(outs) == 1 and not e.q(e.x, 'getCarry', (Nat, rid)) and not e.q(e.x, 'getRound', (Nat, pid)),
         f'after the second clear: stage {rr["stage"]!r}, outputs {outs}, result {rr["result"][:120]!r}')
    line(2, outs and want_out - 2 <= outs[0] <= want_out, f'output {outs} against the instant swap {want_out}')
    ok, why = balances_match(e, big, rid, BIG_IN, b0)
    line(2, ok, why)
    line(2, e.books_ok(), f'books {e.books_check()}')
    return outs[0] if outs else None


def case_limit():
    e, pid, big, _, t0, t1 = world()
    b0 = [e.bal(l, big) for l in e.ledgers]
    lim = int(Q96 * math.sqrt(0.5))
    r = e.swap(big, t0, BIG_IN, [pid], t1, limit=lim); rid = r['ok']['row']
    clear(e); clear(e); e.settle(60, hold=False)
    rr = row(e, rid)
    back = legs(rr, 'unfilled part')
    sp = e.pool(pid)['sqrtPriceX96']
    line(3, rr['stage'] == 'done' and len(back) == 1 and back[0] > 0 and 'unfilled' in rr['result'],
         f'stage {rr["stage"]!r}, unfilled {back}, result {rr["result"][:140]!r}')
    line(3, sp >= lim, f'pool price {sp} against the limit {lim}')
    ok, why = balances_match(e, big, rid, BIG_IN, b0)
    line(3, ok, why)
    line(3, e.books_ok(), f'books {e.books_check()}')


def case_joiner(want_out):
    e, pid, big, j, t0, t1 = world()
    jb0 = [e.bal(l, j) for l in e.ledgers]
    r = e.swap(big, t0, BIG_IN, [pid], t1); rid = r['ok']['row']
    due1 = e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt']
    s = e.swap(j, t0, 5 * E, [pid], t1); sid = s['ok']['row']
    o = e.swap(j, t1, E // 10, [pid], t0)
    line(4, stage(s).startswith('in round') and stage(o) == 'done', f'same way {stage(s)!r}; other way {stage(o)!r}')
    clear(e)
    sr = row(e, sid)
    line(4, sr['stage'].startswith('in round'), f'after the big order\'s first clear (due {due1}) the joiner is {sr["stage"]!r}')
    clear(e); e.settle(60, hold=False)
    while e.q(e.x, 'getRound', (Nat, pid)): clear(e)
    e.settle(60, hold=False)
    got1 = e.bal(t1, j) - jb0[1]
    if got1 > 0:
        back = e.swap(j, t1, got1, [pid], t0)
        e.settle(60, hold=False)
        while e.q(e.x, 'getRound', (Nat, pid)): clear(e)
        e.settle(60, hold=False)
    gain0 = e.bal(t0, j) - jb0[0]
    line(4, got1 > 0 and gain0 < 0, f'joiner bought {got1}, sold it back: token0 change {gain0}')
    out = legs(row(e, rid), 'swap output')
    line(4, len(out) == 1 and out[0] >= want_out, f'big order output {out}, at least line 2 {want_out} (the other-way swap helped it)')
    line(4, e.books_ok(), f'books {e.books_check()}')


def case_one_round(want_out):
    e, pid, big, _, t0, t1 = world(5000, 1)
    r = e.swap(big, t0, BIG_IN, [pid], t1); rid = r['ok']['row']
    clear(e); e.settle(60, hold=False)
    rr = row(e, rid)
    out = legs(rr, 'swap output')
    line(5, rr['stage'] == 'done' and out and want_out - 1 <= out[0] <= want_out + 1 and not e.q(e.x, 'getRound', (Nat, pid)),
         f'stage {rr["stage"]!r}, output {out}, result {rr["result"][:120]!r}')
    line(5, e.books_ok(), f'books {e.books_check()}')


def case_settings():
    e, pid, big, _, t0, t1 = world()
    at = e.schedule_settings(roundEntryBps=6000, maxRounds=3)
    rs = e.q(e.x, 'getRoundSettings')
    line(6, rs['current'] == {'roundEntryBps': 5000, 'maxRounds': 2} and rs['pending'] == [{'roundEntryBps': 6000, 'maxRounds': 3}], f'scheduled: {rs}')
    e.p.set_time(at + 10 ** 9); e.run(4)
    e.call(GOV, e.x, 'activateSettings')
    rs = e.q(e.x, 'getRoundSettings')
    line(6, rs['current'] == {'roundEntryBps': 6000, 'maxRounds': 3} and rs['pending'] == [], f'after the delay: {rs}')
    a = gross_for_share(0.55, e.pool(pid)['liquidity'])
    r = e.swap(big, t0, a, [pid], t1)
    line(6, stage(r) == 'done', f'55% after the change: {stage(r)!r}')


def case_upgrade():
    old = os.environ.get('XC_OLD_WASM'); new = os.environ.get('XC_UPGRADE_WASM')
    if not old or not new:
        line(7, False, 'XC_OLD_WASM and XC_UPGRADE_WASM are both needed'); return
    e, pid, big, _, t0, t1 = world(5000, 2, wasm=old)
    e.set_settings(largeOrderBps=10)
    b0 = [e.bal(l, big) for l in e.ledgers]
    r = e.swap(big, t0, BIG_IN, [pid], t1); rid = r['ok']['row']
    clear(e); clear(e)
    c = e.q(e.x, 'getCarry', (Nat, rid))
    line(7, bool(c) and c[0]['rounds'] >= 2, f'on the old build after two clears: carry {c}')
    e.stop_upgrade_start(new)
    rs = e.q(e.x, 'getRoundSettings')
    line(7, rs['current'] == {'roundEntryBps': 5000, 'maxRounds': 2}, f'after the upgrade: {rs}')
    clear(e); e.settle(60, hold=False)
    rr = row(e, rid)
    line(7, rr['stage'] == 'done' and len(legs(rr, 'swap output')) == 1 and not e.q(e.x, 'getCarry', (Nat, rid)),
         f'after its next clear: stage {rr["stage"]!r}, result {rr["result"][:140]!r}')
    ok, why = balances_match(e, big, rid, BIG_IN, b0)
    line(7, ok, why)
    line(7, e.books_ok(), f'books {e.books_check()}')


def main(run_dir):
    want = instant_output()
    print(f'  the same swap at once gives {want}', flush=True)
    case_entry()
    got = case_two_clears(want)
    case_limit()
    case_joiner(got if got is not None else want)
    case_one_round(want)
    case_settings()
    case_upgrade()
    os.makedirs(run_dir, exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(run_dir, 'rounds_cap.json'), 'w'))
    print('rounds_cap:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 7 else 1)


if __name__ == '__main__':
    main(sys.argv[1])
