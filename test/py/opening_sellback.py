"""A launch's opening round, then one buyer sells back at once. Pass line in docs/TESTS.md ("Opening round
sell-back").   python3 test/py/opening_sellback.py <run_dir> [wasm]"""
import os, sys, json, time, random
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import gate_g as GG
import gate7 as G7
from launchx import legs_by

E = 10 ** 8


def one(seed, wasm):
    rng = random.Random(seed)
    users = [who(1600 + i) for i in range(14)]
    up, creator, att = users[0], users[1], users[2]
    buyers = users[3:13]
    e = GG.GEnv(users)
    GG.launch_module(e, up)
    lr = e.launch(creator, 'Opening test', 'OPEN', 10_000)
    if 'ok' not in lr: return {'seed': seed, 'proof1': [f'launch {lr}'], 'proof2': []}
    lid = lr['ok']['id']
    v = e.view(lid)
    cap = v['openingCapNet']
    feeBps = e.q(e.x, 'getSettings')['curveFeeBps']
    fee = lambda g: -(-g * feeBps // 10_000)
    target = cap * 99 // 100
    a_net = target // 100
    rest = target - a_net
    shares = [rng.randint(1, 10) for _ in buyers]
    p1, p2 = [], []
    rows = []
    for u, sh in zip(buyers, shares):
        net = rest * sh // sum(shares)
        g = net * 10_000 // (10_000 - feeBps) + 1
        r = e.buy(u, lid, g)
        if 'ok' not in r or not r['ok']['stage'].startswith('in the opening round'): p1.append(f'buyer not in the opening: {str(r)[:120]}')
        else: rows.append((u, r['ok']['row'], g))
    ga = a_net * 10_000 // (10_000 - feeBps) + 1
    ra = e.buy(att, lid, ga)
    if 'ok' not in ra or not ra['ok']['stage'].startswith('in the opening round'): return {'seed': seed, 'proof1': [f'attacker not in the opening: {str(ra)[:160]}'], 'proof2': []}
    q_before = e.bal(e.quote, att)
    e.p.advance_time((G7.OPEN_SEC + 1) * 10 ** 9); e.run(4); e.settle_time(10)
    v = e.view(lid)
    if v['stage'] != 'live': return {'seed': seed, 'proof1': [f'opening did not clear: {v["stage"]}'], 'proof2': []}
    led = v['ledger'][0]
    e.launch_ledgers[led] = 10_000
    got = legs_by(e.row(ra['ok']['row']), 'tokens bought')
    ap = e.approve(att, led)
    held = e.bal(led, att)
    sellable = held - 10_000     # the ledger takes its fee from the seller on the exchange's transfer_from
    rs = e.sell(att, lid, sellable)
    e.settle_time(20)
    q_after = e.bal(e.quote, att)
    received = q_after - q_before
    paid = ga
    if received > paid: p1.append(f'attacker paid {paid} quote into the opening round and got {received} back at once ({received / paid:.3f} times)')
    return {'seed': seed, 'cap_net': cap, 'attacker_net': a_net, 'attacker_paid': paid, 'tokens': got, 'sold': sellable,
            'received': received, 'ratio': round(received / paid, 4), 'sell_reply': str(rs)[:160], 'proof1': p1, 'proof2': p2}


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    if len(sys.argv) > 2: os.environ['XC_WASM'] = sys.argv[2]
    t = time.time(); rep = []
    for s in range(20261301, 20261306):
        try: r = one(s, os.environ.get('XC_WASM'))
        except Exception as ex:
            import traceback; traceback.print_exc(); r = {'seed': s, 'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': ['not run']}
        rep.append(r); print(('PASS ' if not r['proof1'] and not r['proof2'] else 'FAIL '), {k: v for k, v in r.items() if k not in ('proof1', 'proof2')}, (r['proof1'] + r['proof2'])[:3], flush=True)
    bad = sum(1 for r in rep if r['proof1'] or r['proof2'])
    print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: 5 opening rounds; failing {bad}  ({time.time() - t:.0f}s)')
    json.dump({'pass': bad == 0, 'cases': rep}, open(os.path.join(run_dir, 'opening.json'), 'w'), indent=1, default=str)
