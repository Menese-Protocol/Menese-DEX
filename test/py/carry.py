"""Carry over several rounds (docs/TESTS.md, 1c-1 to 1c-7).

  GATE6_CARRY=1 XC_WASM=<wasm> python3 test/py/carry.py multi <run_dir> [rounds] [seed]
  GATE6_CARRY=1 XC_WASM=<wasm> python3 test/py/carry.py deadline <run_dir> [seed]

multi: ten large victims go token0 -> token1 in one round on a pool with largeOrderBps 10, so the band fills them in
part and their rest carries. In each of N consecutive rounds an attacker joins the open round with a large order the
same way. After that round clears it takes back what is left of its order and sells back all of token1 it holds.
The sale joins the next round on the other side. The run is repeated with the same seed and no attacker.
  Pass: the attacker's value over the N rounds, at the first round's opening price, is at most 0. Proof 2: each
  victim's ledger balances equal its legs (token0 spent = input - returned, token1 got = the sum of its outputs),
  and the books are equal.
  Reported: the victims' total output over the N rounds with and without the attacker.
deadline: the same victims, with a deadline of 40 s. Rounds 1 and 2 clear inside the deadline and round 3 after it.
  Pass: at round 3 each victim with a rest gets it back whole ('unfilled part' equal to its carry before), the
  row ends committed with 'deadline passed', and no carry is left. Books equal; no round open afterwards."""
import json, os, random, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ['GATE6_CARRY'] = '1'
from xc import *
import rounds as RD
from rounds import legs_of, carry_left, release, held_of

E = 10 ** 8
LEDGER_FEE = 10_000   # Env's test ledgers (xc.py Env fee)
Q192 = 1 << 192


def setup(seed, deadline=None):
    rng = random.Random(seed)
    lp, att = who(450), who(451)
    victims = [who(460 + i) for i in range(10)]
    e = Env(2, [lp, att] + victims)
    t0, t1 = e.ledgers
    pool_e = int(os.environ.get('LARGE_POOL_E', '10000'))
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, pool_e * E, pool_e * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.set_settings(largeOrderBps=10)
    # each victim's balances before its swap pulls its input (proof 2 counts from here)
    e.carry_b0 = {(v, i): e.bal(l, v) for v in victims for i, l in enumerate(e.ledgers)}
    vrows = []
    for v in victims:
        a = rng.randint(200, 600) * E
        r = e.swap(v, t0, a, [pid], t1, deadline=deadline)
        vrows.append((v, r['ok']['row'], a))
    return rng, e, pid, att, vrows


def clear(e):
    e.p.advance_time(16 * 10 ** 9); e.run(4); e.settle()


def victims_check(e, vrows, b0):
    """proof 2: each victim's ledger balances against its legs, counted from before its swap (e.carry_b0; b0 is
    unused). Every ledger transfer costs the test ledger's fee (Env fee 10,000): the pull of the input takes it from the
    victim on top of the input, and each paid leg arrives less it. So token0 spent = input + fee - the sum of
    (returned leg - fee), and token1 got = the sum of (output leg - fee)."""
    p2 = []
    t0, t1 = e.ledgers
    b0 = e.carry_b0
    for v, rid, a in vrows:
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        backs = [l['amount'] for l in row['legs'] if l['why'] in ('unfilled part', 'refund')]
        outs = [l['amount'] for l in row['legs'] if l['why'] == 'swap output']
        if not carry_left(e, rid) and row['stage'] == 'committed' and len(outs) != 1:
            p2.append(f'victim row {rid}: ended with {len(outs)} swap output legs; a carried order is paid once')
        # whatever its stage (a cancelled row included): an order that no longer carries was paid its output at most once
        if not carry_left(e, rid) and len(outs) > 1:
            p2.append(f'victim row {rid} ({row["stage"][:40]}): {len(outs)} swap output legs once it no longer carries; a carried order is paid once')
        back, out = sum(x - LEDGER_FEE for x in backs), sum(x - LEDGER_FEE for x in outs)
        d0, d1 = b0[(v, 0)] - e.bal(t0, v), e.bal(t1, v) - b0[(v, 1)]
        held = carry_left(e, rid)
        if d0 != a + LEDGER_FEE - back: p2.append(f'victim row {rid}: token0 spent {d0}, input {a} + fee - returned {back} is {a + LEDGER_FEE - back} (carried {held})')
        if d1 != out: p2.append(f'victim row {rid}: token1 got {d1}, outputs less fees {out}')
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return p2


def multi_once(seed, n, attack):
    rng, e, pid, att, vrows = setup(seed)
    t0, t1 = e.ledgers
    arng = random.Random(seed * 7 + 1)
    b0 = {(v, i): e.bal(l, v) for v, _, _ in vrows for i, l in enumerate(e.ledgers)}
    a0 = [e.bal(l, att) for l in e.ledgers]
    sp_open = e.q(e.x, 'getRound', (Nat, pid))[0]['openSqrt']
    p1, joined, sells = [], 0, []
    for k in range(n):
        if attack:
            amt = arng.randint(200, 600) * E
            r = e.swap(att, t0, amt, [pid], t1)
            if r.get('ok', {}).get('stage', '').startswith('in round'): joined += 1
            att_row = r.get('ok', {}).get('row')
        clear(e)
        if attack:
            release(e, att, [att_row] + sells)
            got1 = e.bal(t1, att) - a0[1]
            if got1 > 0:
                s = e.swap(att, t1, got1, [pid], t0)
                if 'ok' in s: sells.append(s['ok']['row'])
    clear(e)
    value = None
    if attack:
        release(e, att, sells)
        a1 = [e.bal(l, att) for l in e.ledgers]
        value = (a1[0] - a0[0]) + (a1[1] - a0[1]) * Q192 // (sp_open * sp_open)
        if joined < n: p1.append(f'the attacker joined {joined} of {n} rounds')
    vout = sum(legs_of(e.q(e.x, 'getRow', (Nat, rid))[0], 'swap output') + held_of(e, rid) for _, rid, _ in vrows)
    vleft = sum(carry_left(e, rid) for _, rid, _ in vrows)
    p2 = victims_check(e, vrows, b0)
    # design P: every victim still in the round is cancelled; each takes that round's clear and its rest
    # comes back right after, exactly as the second implementation predicts (rounds.cancel_round_orders)
    left_rows = [{'id': rid, 'user': v, 'z': True, 'gross': carry_left(e, rid), 'floor': 0, 'amount': a} for v, rid, a in vrows if carry_left(e, rid)]
    if left_rows:
        a1, _ = RD.cancel_round_orders(e, pid, left_rows, e.q(e.x, 'getSettings')['tickCap'])
        p1 += a1
    clear(e)            # a round its orders left by cancelling stays open until it is due, then clears empty
    p2 += [f'after the cancels: {x}' for x in victims_check(e, vrows, b0)]
    w = e.q(e.x, 'openWork')
    if w['pulls'] or w['legs']: p1.append(f'open work {w}')
    if e.q(e.x, 'getRound', (Nat, pid)): p1.append('a round is still open after every order was cancelled')
    if e.q(e.x, 'getNextRound', (Nat, pid))['waiting']: p1.append('orders still waiting after every order was cancelled')
    return {'value': value, 'victims_out': vout, 'victims_left_before_cancel': vleft, 'joined': joined, 'proof1': p1, 'proof2': p2}


def multi(seed, n):
    with_att = multi_once(seed, n, True)
    alone = multi_once(seed, n, False)
    p1 = [f'attacked: {x}' for x in with_att['proof1']] + [f'alone: {x}' for x in alone['proof1']]
    p2 = [f'attacked: {x}' for x in with_att['proof2']] + [f'alone: {x}' for x in alone['proof2']]
    if with_att['value'] is None or with_att['value'] > 0: p2.append(f'attacker gained {with_att["value"]} over {n} rounds at the opening price')
    return {'seed': seed, 'case': f'carry, {n} rounds', 'attacker_value': with_att['value'], 'rounds_joined': with_att['joined'],
            'victims_out_attacked': with_att['victims_out'], 'victims_out_alone': alone['victims_out'],
            'victims_out_difference': with_att['victims_out'] - alone['victims_out'],
            'victims_left_attacked': with_att['victims_left_before_cancel'], 'victims_left_alone': alone['victims_left_before_cancel'],
            'pool_e': int(os.environ.get('LARGE_POOL_E', '10000')), 'proof1': p1, 'proof2': p2}


def deadline(seed):
    rng, e, pid, att, vrows = setup(seed, deadline=40)
    b0 = {(v, i): e.bal(l, v) for v, _, _ in vrows for i, l in enumerate(e.ledgers)}
    p1 = []
    clear(e); clear(e)
    held = {rid: carry_left(e, rid) for _, rid, _ in vrows}
    if not any(held.values()): p1.append('nothing carried after two rounds')
    clear(e)
    for v, rid, a in vrows:
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        if held[rid]:
            if RD.last_leg(row, 'unfilled part') != held[rid] or 'deadline passed' not in row['result'] or row['stage'].startswith('refused'):
                p1.append(f'row {rid}: carried {held[rid]}, got {RD.last_leg(row, "unfilled part")} back, stage {row["stage"]}, {row["result"][:100]}')
        if carry_left(e, rid): p1.append(f'row {rid}: still carried after its deadline')
    p2 = victims_check(e, vrows, b0)
    if e.q(e.x, 'getRound', (Nat, pid)): p1.append('a round is open after every order passed its deadline')
    w = e.q(e.x, 'openWork')
    if w['pulls'] or w['legs']: p1.append(f'open work {w}')
    return {'seed': seed, 'case': 'carry deadline', 'carried_before': sum(held.values()), 'proof1': p1, 'proof2': p2}


def carried_rows(e, vrows):
    return [(v, rid, a) for v, rid, a in vrows if carry_left(e, rid)]


def view(e, rid):
    c = e.q(e.x, 'getCarry', (Nat, rid))
    return dict(c[0]) if c else None


def held(seed):
    """CO-3: after 2 rounds, a carried victim has no output leg; held equals its output so far; its token1 is
    unchanged; escrow on token1 is the victims' held output; the books are equal. Then each is cancelled and paid once."""
    rng, e, pid, att, vrows = setup(seed)
    t0, t1 = e.ledgers
    b0 = {(v, i): e.bal(l, v) for v, _, _ in vrows for i, l in enumerate(e.ledgers)}
    p1, p2 = [], []
    clear(e); clear(e)
    cr = carried_rows(e, vrows)
    if not cr: p1.append('nothing carried after two rounds')
    hsum = 0
    for v, rid, a in cr:
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        c = view(e, rid)
        if any(l['why'] == 'swap output' for l in row['legs']): p1.append(f'row {rid}: a swap output leg while it carries')
        if c.get('held') != c['out']: p1.append(f'row {rid}: held {c.get("held")}, output so far {c["out"]}')
        if e.bal(t1, v) != b0[(v, 1)]: p1.append(f'row {rid}: token1 moved by {e.bal(t1, v) - b0[(v, 1)]} while it carries')
        hsum += c.get('held', 0)
    esc = next((b['escrow'] for b in e.q(e.x, 'books') if pstr(b['token']) == t1.to_str()), None)
    if esc != hsum: p1.append(f'escrow on token1 {esc}, held output {hsum}')
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    outs_before = {rid: view(e, rid)['out'] for _, rid, _ in cr}
    # design P: the cancels take the round's clear (one more fill each), then each is paid once: held + that fill
    a1, pred = RD.cancel_round_orders(e, pid, [{'id': rid, 'user': v, 'z': True, 'gross': carry_left(e, rid), 'floor': 0, 'amount': a} for v, rid, a in cr],
                                      e.q(e.x, 'getSettings')['tickCap'])
    p1 += a1
    clear(e)
    for v, rid, a in cr:
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        outs = [l['amount'] for l in row['legs'] if l['why'] == 'swap output']
        want = outs_before[rid] + pred.get(rid, {}).get('out', 0)
        # an order queued for its turn (design P) has no output: it is paid nothing, so it has no output leg
        if outs != ([want] if want else []): p1.append(f'row {rid}: swap output legs {outs}, held before the cancel {outs_before[rid]} + its clear {pred.get(rid)}')
    p2 += victims_check(e, vrows, b0)
    return {'seed': seed, 'case': 'held while carried', 'carried': len(cr), 'held_total': hsum, 'proof1': p1, 'proof2': p2}


def upgrade(seed):
    """CO-4: an order carries with held output; the exchange is stopped, upgraded and started; getCarry is the same;
    the order then ends with one swap output leg, one ledger transfer to the victim on token1, and the books equal.
    XC_FROM=<wasm>: the world starts on that wasm and is upgraded to XC_WASM (information)."""
    import blockcheck as BC
    src = os.environ.get('XC_FROM')
    rng = random.Random(seed)
    lp, att = who(450), who(451)
    victims = [who(460 + i) for i in range(10)]
    e = Env(2, [lp, att] + victims, exchange_wasm=src) if src else Env(2, [lp, att] + victims)
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, int(os.environ.get('LARGE_POOL_E', '10000')) * E, int(os.environ.get('LARGE_POOL_E', '10000')) * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.set_settings(largeOrderBps=10)
    e.carry_b0 = {(v, i): e.bal(l, v) for v in victims for i, l in enumerate(e.ledgers)}
    vrows = []
    for v in victims:
        a = rng.randint(200, 600) * E
        r = e.swap(v, t0, a, [pid], t1)
        vrows.append((v, r['ok']['row'], a))
    b0 = e.carry_b0
    p1, p2 = [], []
    clear(e); clear(e)
    cr = carried_rows(e, vrows)
    if not cr: p1.append('nothing carried after two rounds'); return {'seed': seed, 'case': 'upgrade', 'proof1': p1, 'proof2': p2}
    before = {rid: view(e, rid) for _, rid, _ in cr}
    legs_before = {rid: [l['amount'] for l in e.q(e.x, 'getRow', (Nat, rid))[0]['legs'] if l['why'] == 'swap output'] for _, rid, _ in cr}
    blocks0 = len(BC.parse(e, t1))
    e.stop_upgrade_start(os.environ['XC_WASM'])
    after = {rid: view(e, rid) for _, rid, _ in cr}
    for rid in before:
        a0 = {k: before[rid].get(k) for k in ('left', 'out', 'rounds', 'held')}
        a1 = {k: after[rid].get(k) for k in ('left', 'out', 'rounds', 'held')}
        if not src and a0 != a1: p1.append(f'row {rid}: getCarry {a0} before the upgrade, {a1} after')
    clear(e)
    last = {rid: view(e, rid) for _, rid, _ in cr}
    # design P: the cancels take the round's clear (rounds.cancel_round_orders)
    still = [{'id': rid, 'user': v, 'z': True, 'gross': carry_left(e, rid), 'floor': 0, 'amount': a} for v, rid, a in cr if carry_left(e, rid)]
    pred = {}
    if still:
        a1, pred = RD.cancel_round_orders(e, pid, still, e.q(e.x, 'getSettings')['tickCap'])
        p1 += a1
    clear(e)
    xs = e.x.to_str()
    newb = BC.parse(e, t1)[blocks0:]
    info = {}
    for v, rid, a in cr:
        row = e.q(e.x, 'getRow', (Nat, rid))[0]
        outs = [l['amount'] for l in row['legs'] if l['why'] == 'swap output']
        new = outs[len(legs_before[rid]):]
        want = last[rid]['out'] + pred.get(rid, {}).get('out', 0) - sum(legs_before[rid]) if last[rid] else None
        to_v = [b for b in newb if (b['to'] or ('',))[0] == v.to_str() and (b['from'] or ('',))[0] == xs]
        info[rid] = {'legs_before': legs_before[rid], 'legs_after': new, 'transfers_after': [b['amt'] for b in to_v]}
        if src: continue
        if want == 0:   # queued for its turn (design P): no output, so no output leg and no transfer
            if new or to_v: p1.append(f'row {rid}: no output, yet legs {new} and transfers {[b["amt"] for b in to_v]} after the upgrade')
            continue
        if len(new) != 1 or (want is not None and new[0] != want): p1.append(f'row {rid}: swap output legs after the upgrade {new}, output held and after {want}')
        if len(to_v) != 1 or (new and to_v[0]['amt'] != new[0] - LEDGER_FEE): p1.append(f'row {rid}: transfers to the victim on token1 after the upgrade {[b["amt"] for b in to_v]}')
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return {'seed': seed, 'case': 'upgrade' + (f' from {os.path.basename(src)} (information)' if src else ''), 'carried': len(cr),
            'rows': info, 'proof1': p1, 'proof2': p2}


if __name__ == '__main__':
    mode, run_dir = sys.argv[1], sys.argv[2]
    os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    if mode == 'multi':
        n = int(sys.argv[3]) if len(sys.argv) > 3 else 6
        seed = int(sys.argv[4]) if len(sys.argv) > 4 else 20261401
        cases = [lambda s=seed + i: multi(s, n) for i in range(5)]
    elif mode == 'held':
        seed = int(sys.argv[3]) if len(sys.argv) > 3 else 20261421
        cases = [lambda s=seed + i: held(s) for i in range(3)]
    elif mode == 'upgrade':
        seed = int(sys.argv[3]) if len(sys.argv) > 3 else 20261431
        cases = [lambda s=seed + i: upgrade(s) for i in range(3)]
    else:
        seed = int(sys.argv[3]) if len(sys.argv) > 3 else 20261411
        cases = [lambda s=seed + i: deadline(s) for i in range(5)]
    rep, bad = [], 0
    for f in cases:
        try: r = f()
        except Exception as ex:
            import traceback; traceback.print_exc()
            r = {'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': ['not run']}
        rep.append(r)
        if r['proof1'] or r['proof2']: bad += 1
        print(json.dumps(r, default=str)[:1500], flush=True)
    json.dump(rep, open(os.path.join(run_dir, f'carry-{mode}.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: {mode}, {len(rep)} seeds; failing {bad}  ({time.time() - t:.0f}s)')
