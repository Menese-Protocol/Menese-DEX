"""The exchange's idle cost on PocketIC: cycles burned and timer messages run over a measured stretch, in three states.
  idle      a pool open, one swap settled, nothing waiting
  standing  as idle, plus one limit order far from the price (it never fires)
  round     as idle, plus one swap large enough to wait in a batch round, placed at the start of the stretch
Each stretch is STRETCH_SEC seconds, the clock moved one second per round of the subnet (so a timer due every second
runs every second, as on the IC). The burn is the drop of the exchange's cycles balance over the stretch; the memory
charge, which the IC takes at intervals whatever runs, is part of it, and a stretch with no message burns only that.
Timer messages are counted by the module's own counters (meters().timers) where the module has them.
  XC_WASM=<module> python3 test/py/a61_idle.py <run_dir> [label]"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc
import standingx as SX

SEC = 10 ** 9
E = 10 ** 8
STRETCH_SEC = int(os.environ.get('A61_STRETCH_SEC', '1200'))


for _k in ('timers', 'sweep', 'rounds', 'standing', 'housekeeping', 'sweepAt', 'roundsAt', 'standingAt'):
    xc.NAMES[f'_{idl_hash(_k)}'] = _k


def timers(e):
    m = e.q(e.x, 'meters')
    return m.get('timers')


def world(lp, u):
    e = Env(2, [lp, u])
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 100 * E, 100 * E)
    e.settle(30, hold=False)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.swap(u, t0, E // 100, [pid], t1)
    e.settle(30, hold=False)
    # the average window and the memory charge of the world's set-up land before the stretch starts
    w = e.q(e.x, 'getStandingSettings')['current']['standingAvgWindowSec']
    for _ in range((w + 200) // 5):
        e.p.advance_time(5 * SEC); e.run(1)
    return e, pid, t0, t1


def stretch(e):
    b0, t_0 = e.p.get_cycles_balance(e.x), timers(e)
    for _ in range(STRETCH_SEC):
        e.p.advance_time(SEC); e.run(1)
    b1, t_1 = e.p.get_cycles_balance(e.x), timers(e)
    out = {'seconds': STRETCH_SEC, 'burn': b0 - b1, 'burnPerDay': (b0 - b1) * 86400 // STRETCH_SEC}
    if t_0 is not None:
        n = {k: t_1[k] - t_0[k] for k in ('sweep', 'rounds', 'standing', 'housekeeping')}
        out['messages'] = n
        out['messagesTotal'] = sum(n.values())
        out['armedAfter'] = {k: t_1[k] for k in ('sweepAt', 'roundsAt', 'standingAt')}
    return out


def main(run_dir, label):
    lp, u = who(6100), who(6101)
    res = {'module': os.path.basename(os.environ.get('XC_WASM', '')), 'stretchSec': STRETCH_SEC}

    e, pid, t0, t1 = world(lp, u)
    res['idle'] = stretch(e)
    print('idle', res['idle'], flush=True)

    e, pid, t0, t1 = world(lp, u)
    pz = e.pool(pid)
    o = SX.place(e, u, pid, t0, E, SX.kind_limit(pz['sqrtPriceX96'] * 4), keep=True)
    e.settle(30, hold=False)
    res['standingPlaced'] = 'ok' in o
    res['standing'] = stretch(e)
    res['standingStill'] = str(SX.get(e, o['ok']['id'])['state']) if 'ok' in o else None
    print('standing', res['standing'], res['standingStill'], flush=True)

    e, pid, t0, t1 = world(lp, u)
    s = e.swap(u, t0, 4 * E, [pid], t1)   # about an 8% move: over largeOrderBps (1% before, 5% after), one round
    row = s['ok']['row'] if 'ok' in s else None
    e.run(2)
    st0 = e.q(e.x, 'getRow', (Nat, row))[0]['stage'] if row is not None else None
    res['roundJoined'] = str(st0)
    res['round'] = stretch(e)
    res['roundAfter'] = str(e.q(e.x, 'getRow', (Nat, row))[0]['stage']) if row is not None else None
    print('round', st0, '->', res['roundAfter'], res['round'], flush=True)

    os.makedirs(run_dir, exist_ok=True)
    json.dump(res, open(os.path.join(run_dir, f'a61_idle-{label}.json'), 'w'), indent=1, default=str)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 'run')
