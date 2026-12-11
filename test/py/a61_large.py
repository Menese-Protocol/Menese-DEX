"""The large-order line at its built-in default, 5%, and the DAO part at its built-in default, 1/5.
Lines:
  1 a fresh install's settings: largeOrderBps 500 and daoFeeDen 5, and the bounds kept (largeOrderBps 10..1000: the
    validator refuses 9 and 1001 and accepts 10 and 1000);
  2 on a full-range pool of 1,000 and 1,000, a swap moving the price 4.9% (moveBps 490, as the exchange measures it:
    the squared price) fills at once: its receipt is committed without a round, and the pool's price moved 490 bps;
  3 on an identical pool, a swap moving the price 5.1% (moveBps 510) is placed in the pool's batch round, and fills at
    the round's clear.
  XC_WASM=<module> python3 test/py/a61_large.py <run_dir>"""
import json, math, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc
from gate_g import raw, didc_enc, validation

LINES = {}
E = 10 ** 8
FEE = 3000   # the pool fee, in millionths


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:600], flush=True)


def move_bps(a, b):
    pa, pb = a * a, b * b
    return abs(pb - pa) * 10_000 // pa


def gross_for(bps, liquidity):
    """the input of token1 that moves a full-range pool at price 1 by `bps` (squared price), the pool fee on top"""
    net = math.ceil(liquidity * (math.sqrt(1 + bps / 10_000) - 1))
    return math.ceil(net * 1_000_000 / (1_000_000 - FEE)) + 1


def pool_world(lp, u):
    e = Env(2, [lp, u])
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 1000 * E, 1000 * E)
    e.settle(30, hold=False)
    pid = e.q(e.x, 'listPools')[0]['id']
    pz = e.pool(pid)
    t1 = [l for l in e.ledgers if l.to_str() == pstr(pz['token1'])][0]
    t0 = [l for l in e.ledgers if l.to_str() == pstr(pz['token0'])][0]
    return e, pid, t0, t1, pz


def main(run_dir):
    lp, u = who(6200), who(6201)
    e, pid, t0, t1, pz = pool_world(lp, u)
    s = e.q(e.x, 'getSettings')
    line(1, s['largeOrderBps'] == 500 and s['daoFeeDen'] == 5, f'largeOrderBps {s["largeOrderBps"]}, daoFeeDen {s["daoFeeDen"]}')
    for v, want in ((9, 'Err'), (10, 'Ok'), (1000, 'Ok'), (1001, 'Err')):
        got = validation(e, 'dao_settings', didc_enc('(Change)', f'(record {{ largeOrderBps = opt {v} }})'))
        line(1, got[0] == want, f'largeOrderBps {v}: {got}')

    # 2: 4.9% fills at once
    L = pz['liquidity']
    a = gross_for(490.5, L)
    s0 = pz['sqrtPriceX96']
    r = e.swap(u, t1, a, [pid], t0)
    st = r.get('ok', {}).get('stage', '')
    s1 = e.pool(pid)['sqrtPriceX96']
    line(2, 'ok' in r and not st.startswith('in round') and move_bps(s0, s1) == 490 and not e.q(e.x, 'getRound', (Nat, pid)),
         f'input {a}: stage {st!r}, moved {move_bps(s0, s1)} bps')

    # 3: 5.1% goes to the round
    e, pid, t0, t1, pz = pool_world(lp, u)
    a = gross_for(510.5, pz['liquidity'])
    s0 = pz['sqrtPriceX96']
    r = e.swap(u, t1, a, [pid], t0)
    st = r.get('ok', {}).get('stage', '')
    rd = e.q(e.x, 'getRound', (Nat, pid))
    line(3, 'ok' in r and st.startswith('in round') and len(rd) == 1, f'input {a}: stage {st!r}, round open {bool(rd)}')
    e.p.set_time(rd[0]['dueAt'] + 10 ** 9); e.run(3)
    e.settle(30, hold=False)
    row = e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0]
    s1 = e.pool(pid)['sqrtPriceX96']
    line(3, row['stage'] == 'done' and 'swapped' in str(row['outcome']) and move_bps(s0, s1) >= 500,
         f'after the clear: stage {row["stage"]}, moved {move_bps(s0, s1)} bps, books {e.books_check()}')
    line(3, e.books_ok(), f'books {e.books_check()}')

    os.makedirs(run_dir, exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(run_dir, 'a61_large.json'), 'w'))
    print('a61_large:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 3 else 1)


if __name__ == '__main__':
    main(sys.argv[1])
