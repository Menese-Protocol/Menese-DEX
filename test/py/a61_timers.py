"""Timers armed by work: an idle exchange runs only its housekeeping timer, each kind of work arms its own timer and
is finished by it, and an upgrade with every kind of work waiting finishes all of it from the re-armed timers.
The clock moves one second per round of the subnet throughout (as on the IC), and no call is made to the exchange
while work is waited for (queries only), so only its timers can move the work.
Lines:
  1 idle: over IDLE_SEC seconds a world with nothing waiting runs no sweep, round or standing message, and one
    housekeeping message per 600 s; no timer is left set at the end;
  2 each kind of work: (a) a round: a 5.2% swap joins its round and the round timer is set for the
    round's due time; the order fills over the clears it needs (each clear moves the price a bounded step, the rest
    is carried), every clear within 2 s of its due time with one round-timer message per clear, its payouts paid by
    the sweep, after which no sweep or round timer is set; (b) a pull the ledger refused once (rejectBefore) is taken by the sweep within 15 s;
    (c) a payout the ledger refused once is paid by the sweep within 15 s; (d) a limit order 2% from the price fires
    after a trade moves the price 4% past it, within the average window plus 15 s, with no other trade or call;
    (e) an order due at a time (kind at) fires within 3 s of that time;
  3 an upgrade (announce, the window, stop, upgrade, start) from XC_FROM to XC_UPGRADE_WASM with every kind of work
    waiting: a round not yet due, a pull and a payout the ledger keeps refusing until after the upgrade, a limit order
    whose trigger the average has not yet reached, an order due at a time, and a settings change scheduled. After the
    upgrade, with no call to the exchange: every clear of the round runs within 2 s of its due time, the pull and the payout
    complete within 15 s of the ledger answering again, the limit order fires by the time its average stops changing (one
    window after the last price move), the timed order within 3 s of its time, and the settings change is in force within 6 s of its time.
  4 frozen and topped up: with a round open and a pull the ledger refuses, the exchange is frozen (its freezing
    threshold raised above its balance) for 300 s, past the round's due time and many sweep times; the ledger answers
    again and the threshold is restored (the top-up). With no call to the exchange, its timers come back by
    themselves: within 90 s the round clears and the pull is taken, and then the order fills, every later clear on
    time, and every payout is paid.
  XC_WASM=<module> XC_UPGRADE_WASM=<its steady twin> [XC_FROM=<module the line 3 world starts from>]
    python3 test/py/a61_timers.py <run_dir> [lines]"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc
import standingx as SX
import base64
from ic.candid import encode
from drain import memo_calls

LINES = {}
SEC = 10 ** 9
E = 10 ** 8
IDLE_SEC = int(os.environ.get('A61_IDLE_SEC', '1800'))
for _k in ('timers', 'sweep', 'rounds', 'standing', 'housekeeping', 'sweepAt', 'roundsAt', 'standingAt'):
    xc.NAMES[f'_{idl_hash(_k)}'] = _k


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:700], flush=True)


def timers(e):
    return e.q(e.x, 'meters').get('timers')


def tick(e, n=1):
    for _ in range(n):
        e.p.advance_time(SEC); e.run(1)


def until(e, cond, limit_s):
    """ticks one second at a time until cond() holds; the seconds it took, or None"""
    for k in range(limit_s + 1):
        if cond(): return k
        tick(e)
    return None


def world(lp, u, wasm=None):
    e = Env(2, [lp, u], exchange_wasm=wasm)
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 100 * E, 100 * E)
    e.settle(30, hold=False)
    pid = e.q(e.x, 'listPools')[0]['id']
    pz = e.pool(pid)
    t0 = [l for l in e.ledgers if l.to_str() == pstr(pz['token0'])][0]
    t1 = [l for l in e.ledgers if l.to_str() == pstr(pz['token1'])][0]
    return e, pid, t0, t1


def quiet(e, s=None):
    """the average window passed since the last price move, every payout done: nothing left for any timer"""
    w = e.q(e.x, 'getStandingSettings')['current']['standingAvgWindowSec']
    e.settle(30, hold=False)
    for _ in range((w + 30) // 5):
        e.p.advance_time(5 * SEC); e.run(1)


def row_stage(e, rid):
    v = e.q(e.x, 'getRow', (Nat, rid))
    return v[0]['stage'] if v else None


def legs_done(e, rid):
    v = e.q(e.x, 'getRow', (Nat, rid))
    return bool(v) and all(g['state'].startswith(('paid', 'merged')) for g in v[0]['legs']) and bool(v[0]['legs'])


def standing_state(e, oid):
    o = SX.get(e, oid)
    return str(o['state']) if o else None


def fired_at(e, oid):
    """the time of the order's first fire, as the exchange recorded it, or None"""
    o = SX.get(e, oid)
    return o['fires'][0]['at'] if o and o['fires'] else None


def fired(e, oid):
    o = SX.get(e, oid)
    return bool(o) and (bool(o['fires']) or not str(o['state']).startswith('active'))


def rounds_on_time(e, pid, rid, limit_s):
    """ticks one second at a time until the row has left its round and its payouts are paid; at every second, a
    round whose due time is more than 2 s past is a late clear. Returns (seconds, clears seen, late clears)"""
    late, clears, last_due = [], 0, None
    for k in range(limit_s + 1):
        rd = e.q(e.x, 'getRound', (Nat, pid))
        due = rd[0]['dueAt'] if rd else None
        if last_due is not None and due != last_due: clears += 1
        last_due = due
        if due is not None and e.now() > due + 2 * SEC: late.append((due, e.now()))
        st = row_stage(e, rid)
        if st is not None and not st.startswith('in round') and legs_done(e, rid): return k, clears, late
        tick(e)
    return None, clears, late


def faults(e, ledger, method, n):
    e.call(GOV, ledger, 'setFaults', (Text, method), (Vec(Mode), [{'rejectBefore': None}] * n))


def no_timer_set(t):
    return t['sweepAt'] == [] and t['roundsAt'] == [] and t['standingAt'] == []


Settings4 = Rec({'freezing_threshold': Opt(Nat)})
UpdateSettings4 = Rec({'canister_id': Prin, 'settings': Settings4})


def mgmt_settings(e, secs):
    """update_settings from the exchange's controller (PocketIC's anonymous creator): the freezing threshold"""
    e.p.set_anonymous_sender()
    eff = {"CanisterId": base64.b64encode(e.x.bytes).decode()}
    e.p.update_call_with_effective_principal(None, eff, 'update_settings', encode([{'type': UpdateSettings4,
        'value': {'canister_id': e.x.to_str(), 'settings': {'freezing_threshold': [secs]}}}]))


def line4(lp, u):
    e, pid, t0, t1 = world(lp, u)
    quiet(e)
    s = e.swap(u, t0, 27 * E // 10, [pid], t1)
    rr = s['ok']['row']
    faults(e, t1, 'icrc2_transfer_from', 300)
    sp = e.swap(u, t1, E // 10, [pid], t0)
    rp = sp['ok']['row']
    due = e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt']
    line(4, row_stage(e, rr).startswith('in round') and row_stage(e, rp) == 'pulling', f'before: round row {row_stage(e, rr)!r}, pull row {row_stage(e, rp)!r}')
    tick(e, 12)
    c0 = sum(memo_calls(e, t1).values())
    mgmt_settings(e, 10 ** 12)   # frozen: the freezing limit is far above the balance
    frozen_at = e.now()
    tick(e, 6)
    c1 = sum(memo_calls(e, t1).values())
    tick(e, 294)
    c2 = sum(memo_calls(e, t1).values())
    # the ledger's own count: the sweep retried the refused pull before the freeze, and not during it
    line(4, c0 >= 2 and c2 == c1, f'ledger calls: {c0} before the freeze, {c1} -> {c2} during it (frozen: no sweep ran)')
    e.call(GOV, t1, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), []))
    mgmt_settings(e, 2_592_000)  # the top-up
    back = e.now()
    k1 = until(e, lambda: row_stage(e, rp) != 'pulling', 90)
    rd = e.q(e.x, 'getRound', (Nat, pid))
    cleared = not rd or rd[0]['dueAt'] != due
    k2 = until(e, lambda: not e.q(e.x, 'getRound', (Nat, pid)) or e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt'] != due, 90 - (e.now() - back) // SEC)
    line(4, k1 is not None and k2 is not None, f'after the top-up: pull taken {k1} s, first clear {(e.now() - back) / SEC if k2 is not None else None} s (round was due {(due - frozen_at) / SEC:.0f} s into the freeze)')
    k, clears, late = rounds_on_time(e, pid, rr, 900)
    k3, _, late3 = rounds_on_time(e, pid, rp, 900)
    line(4, k is not None and k3 is not None and not late and not late3 and e.books_ok(),
         f'then: the round order filled over {clears} more clears (late {late[:2]}), the pulled swap done, books {e.books_check()}')


def line1(lp, u):
    e, pid, t0, t1 = world(lp, u)
    e.swap(u, t0, E // 100, [pid], t1)
    quiet(e)
    t_0, b0 = timers(e), e.p.get_cycles_balance(e.x)
    tick(e, IDLE_SEC)
    t_1, b1 = timers(e), e.p.get_cycles_balance(e.x)
    n = {k: t_1[k] - t_0[k] for k in ('sweep', 'rounds', 'standing', 'housekeeping')}
    hk = IDLE_SEC // 600
    line(1, n['sweep'] == 0 and n['rounds'] == 0 and n['standing'] == 0 and hk <= n['housekeeping'] <= hk + 1 and no_timer_set(t_1),
         f'{IDLE_SEC} s idle: messages {n}; timers set at the end {[t_1[k] for k in ("sweepAt", "roundsAt", "standingAt")]}; '
         f'burn {b0 - b1} cycles ({(b0 - b1) * 86400 // IDLE_SEC} a day)')


def line2(lp, u):
    # (a) a round and its payouts
    e, pid, t0, t1 = world(lp, u)
    quiet(e)
    s = e.swap(u, t0, 27 * E // 10, [pid], t1)   # about 5.2%: over the line, and within one clear's reach
    rid = s['ok']['row']
    rd = e.q(e.x, 'getRound', (Nat, pid))
    t = timers(e)
    line(2, row_stage(e, rid).startswith('in round') and rd and t['roundsAt'] == [rd[0]['dueAt']],
         f'(a) joined {row_stage(e, rid)!r}; round timer {t["roundsAt"]} for due {[r["dueAt"] for r in rd]}')
    r0 = timers(e)['rounds']
    k, clears, late = rounds_on_time(e, pid, rid, 600)
    line(2, k is not None and not late and timers(e)['rounds'] - r0 == clears,
         f'(a) filled over {clears} round clears, each within 2 s of its due time (late: {late[:3]}), paid {k} s after joining; '
         f'round timer runs {timers(e)["rounds"] - r0}')
    tick(e, 6)
    t = timers(e)
    line(2, no_timer_set(t) or (t['standingAt'] != [] and t['sweepAt'] == [] and t['roundsAt'] == []),
         f'(a) after: sweep {t["sweepAt"]}, rounds {t["roundsAt"]} (standing {t["standingAt"]}: the moved average)')

    # (b) a pull refused once
    quiet(e)
    faults(e, t0, 'icrc2_transfer_from', 1)
    s = e.swap(u, t0, E // 10, [pid], t1)
    rid = s['ok']['row']
    k = until(e, lambda: row_stage(e, rid) not in ('pulling', None) and legs_done(e, rid), 15)
    line(2, k is not None, f'(b) pull refused once: taken and paid {k} s later ({row_stage(e, rid)!r}); sweep runs {timers(e)["sweep"]}')

    # (c) a payout refused once
    quiet(e)
    faults(e, t1, 'icrc1_transfer', 1)
    s = e.swap(u, t0, E // 10, [pid], t1)
    rid = s['ok']['row']
    k = until(e, lambda: legs_done(e, rid), 15)
    line(2, k is not None, f'(c) payout refused once: paid {k} s later')

    # (d) a limit order 2% above the price, and a trade moving the price up 4% (token1 in raises it)
    quiet(e)
    pz = e.pool(pid)
    w = e.q(e.x, 'getStandingSettings')['current']['standingAvgWindowSec']
    o = SX.place(e, u, pid, t0, E, SX.kind_limit(int(pz['sqrtPriceX96'] * 1.01)), keep=True)
    e.settle(30, hold=False)
    oid = o['ok']['id']
    s = e.swap(lp, t1, 2 * E + 2 * E // 10, [pid], t0)
    e.run(2)
    moved = e.now()
    k = until(e, lambda: fired(e, oid), w + 15)
    line(2, k is not None, f'(d) limit order fired {k} s after the price move (window {w} s): {standing_state(e, oid)}')
    e.settle(30, hold=False)

    # (e) an order due at a time
    quiet(e)
    when = e.now() + 120 * SEC
    o = SX.place(e, u, pid, t0, E, SX.kind_at(when, 5_000), keep=True)
    e.settle(30, hold=False)
    oid = o['ok']['id']
    tick(e, max(0, (when - e.now()) // SEC - 1))
    k = until(e, lambda: fired(e, oid), 3 + 2)
    line(2, k is not None and e.now() <= when + 3 * SEC + SEC, f'(e) timed order fired {(e.now() - when) / SEC:.0f} s after its time: {standing_state(e, oid)}')
    line(2, e.books_ok(), f'books {e.books_check()}')


def line3(lp, u, frm, label):
    e, pid, t0, t1 = world(lp, u, frm)
    e.set_settings(roundSec=120)   # the round outlasts the stop and the upgrade
    quiet(e)
    w = e.q(e.x, 'getStandingSettings')['current']['standingAvgWindowSec']
    # a timed order, a limit order 2% above the price, a settings change: placed first
    when = e.now() + 400 * SEC
    oa = SX.place(e, u, pid, t0, E, SX.kind_at(when, 5_000), keep=True)
    pz = e.pool(pid)
    ol = SX.place(e, u, pid, t0, E, SX.kind_limit(int(pz['sqrtPriceX96'] * 1.01)), keep=True)
    e.settle(30, hold=False)
    if 'ok' not in oa or 'ok' not in ol: raise SystemExit(f'orders not placed: {oa} {ol}')
    oa, ol = oa['ok']['id'], ol['ok']['id']
    # a trading setting that changes nothing the timers depend on: roundEntryBps on a build with the two-round rule,
    # the retired largeOrderBps on one before it
    two_round = e.built_with('getRoundSettings')
    e.call(GOV, e.x, 'dao_settings', change_arg({'roundEntryBps': 600} if two_round else {'largeOrderBps': 600}))
    s_at = e.q(e.x, 'getPendingSettings')[0]['at']
    # the price moved 4% (the limit order's trigger is reached by the average about half a window later)
    e.swap(lp, t1, 2 * E + 2 * E // 10, [pid], t0)
    e.settle(30, hold=False)
    moved = e.now()
    # a round not yet due (the stop and upgrade take a few seconds of the clock; the round is 120 s); it buys token0
    # too, so the average keeps rising toward the limit order's trigger
    s = e.swap(u, t1, 26 * E // 10, [pid], t0)   # about 5.2%, cleared in one round
    rr = s['ok']['row']
    due = e.q(e.x, 'getRound', (Nat, pid))[0]['dueAt']
    # a pull and a payout the ledgers refuse until after the upgrade
    faults(e, t1, 'icrc2_transfer_from', 300)
    faults(e, t0, 'icrc1_transfer', 300)
    sp = e.swap(u, t1, E // 10, [pid], t0)          # its pull is refused: the row waits in pulling
    rp = sp['ok']['row']
    w0 = e.q(e.x, 'openWork')
    ok_before = row_stage(e, rr).startswith('in round') and row_stage(e, rp) == 'pulling' and not fired(e, ol) and not fired(e, oa)
    line(3, ok_before, f'[{label}] waiting before the upgrade: round row {row_stage(e, rr)!r}, pull row {row_stage(e, rp)!r}, '
                       f'limit fired {fired(e, ol)}, timed fired {fired(e, oa)}, open work {w0}')
    e.stop_upgrade_start()
    up_at = e.now()
    line(3, up_at < due and up_at < when and up_at < moved + w * SEC, f'[{label}] upgraded {(due - up_at) / SEC:.0f} s before the round is due')
    # nothing is called on the exchange from here: the faults are lifted on the ledgers
    e.call(GOV, t1, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), []))
    e.call(GOV, t0, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))
    lifted = e.now()
    k = until(e, lambda: row_stage(e, rp) not in ('pulling', None), 15)
    line(3, k is not None, f'[{label}] the pull was taken {k} s after the ledger answered (then {row_stage(e, rp)!r})')
    k, clears, late = rounds_on_time(e, pid, rr, 900)
    line(3, k is not None and not late and clears >= 1, f'[{label}] the round order filled over {clears} clears, each within 2 s of its due time (late: {late[:3]})')
    # the small swap whose pull waited joined the round after (or the same): its clears on time too, its payouts paid
    k, clears2, late2 = rounds_on_time(e, pid, rp, 900)
    line(3, k is not None and not late2 and all(legs_done(e, r) for r in (rr, rp)),
         f'[{label}] the pulled swap filled ({clears2} more clears, late: {late2[:3]}); every payout paid')
    # the orders' own fire times, as the exchange recorded them
    # the trigger reads the pool's average: it is checked every round length while the average moves, and once more
    # when it stops (one window after the last price move, the round's last clear); the order fires by then
    last = max(t for t, *_ in SX.ring(e, pid)) * SEC
    until(e, lambda: fired(e, ol), max(0, (last + (w + 2) * SEC - e.now()) // SEC) + 1)
    fl = fired_at(e, ol)
    line(3, fl is not None and fl <= last + (w + 2) * SEC,
         f'[{label}] limit order fired {None if fl is None else (fl - moved) / SEC} s after the first price move, '
         f'{None if fl is None else (fl - last) / SEC} s after the last (window {w} s)')
    tick(e, max(0, (when - e.now()) // SEC - 1))
    until(e, lambda: fired(e, oa), 3 + 2)
    fa = fired_at(e, oa)
    line(3, fa is not None and when <= fa <= when + 3 * SEC, f'[{label}] timed order fired {None if fa is None else (fa - when) / SEC} s after its time')
    # the settings change: the clock goes to a minute before its time, then one second per round
    if e.now() < s_at - 60 * SEC: e.p.set_time(s_at - 60 * SEC); e.run(2)
    in_force = (lambda: e.q(e.x, 'getRoundSettings')['current']['roundEntryBps'] == 600) if two_round else (lambda: e.q(e.x, 'getSettings')['largeOrderBps'] == 600)
    k = until(e, lambda: e.q(e.x, 'getPendingSettings') == [] and in_force(), 60 + 6)
    line(3, k is not None and e.now() <= s_at + 6 * SEC, f'[{label}] settings change in force {(e.now() - s_at) / SEC:.0f} s after its time')
    e.settle(30, hold=False)
    line(3, e.books_ok(), f'[{label}] books {e.books_check()}')


def main(run_dir, pick):
    t = time.time()
    lp, u = who(6300), who(6301)
    if '1' in pick: line1(lp, u)
    if '2' in pick: line2(lp, u)
    if '4' in pick: line4(lp, u)
    if '3' in pick:
        line3(lp, u, None, 'same build')
        frm = os.environ.get('XC_FROM')
        if frm: line3(lp, u, frm, os.path.basename(frm))
    os.makedirs(run_dir, exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(run_dir, f'a61_timers-{pick}.json'), 'w'))
    print('a61_timers:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), f'({time.time() - t:.0f}s)', flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == len(pick) else 1)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else '123')
