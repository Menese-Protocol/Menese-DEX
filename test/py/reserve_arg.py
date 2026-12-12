"""The cycles floor in the upgrade argument (cyclesReserve). From the previous release (XC_FROM, its floor 20T), to the
module under test (XC_UPGRADE_WASM):
  1  an upgrade whose argument carries cyclesReserve 0.5T (under the 1T..1000T range) is refused: the running module and
     its floor stay, and it runs again once started;
  2  an upgrade with cyclesReserve 1T takes effect with the upgrade: meters().cycles.reserve is 1T, refusing false,
     and a swap is credited and paid;
  3  a later upgrade whose argument has no cyclesReserve keeps 1T.
  XC_FROM=<wasm> XC_UPGRADE_WASM=<wasm> python3 test/py/reserve_arg.py <run_dir>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from xc import *

T = 10 ** 12
E = 10 ** 8


def main(run_dir):
    os.makedirs(run_dir, exist_ok=True)
    os.environ['XC_WASM'] = os.environ['XC_FROM']
    lp, u = who(301), who(302)
    e = Env(2, [lp, u])
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 20000 * E, 20000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.settle()
    lines, out = {}, {'before': e.q(e.x, 'meters')['cycles']['reserve']}
    base_arg = e.install_arg

    def arg_with(v):
        return lambda: enc((Rec({'governance': Prin, 'cyclesReserve': Opt(Nat)}), {'governance': GOV.to_str(), 'cyclesReserve': [v]}))

    def start():
        m = e.mgmt_submit('start_canister', e.x)
        for _ in range(20):
            if e.status(m) is not None: break
            e.run(1)

    # 1: 0.5T refused
    e.install_arg = arg_with(T // 2)
    try:
        e.stop_upgrade_start(); refused = False
    except Exception as x:
        refused = 'cyclesReserve 1T..1000T' in str(x); start()
    r1 = e.q(e.x, 'meters')['cycles']['reserve']
    lines[1] = refused and r1 == out['before']
    out['1'] = {'refused': refused, 'reserve': r1}
    # 2: 1T applied, a swap goes through (after the IC's install rate limit, which the refused install used up)
    e.p.advance_time(600 * 10 ** 9); e.run(5)
    e.install_arg = arg_with(1 * T)
    e.stop_upgrade_start()
    cy = e.q(e.x, 'meters')['cycles']
    r = e.swap(u, t0, 5 * E, [pid], t1)
    e.settle()
    row = e.q(e.x, 'getRow', (Nat, r['ok']['row']))[0] if 'ok' in r else None
    lines[2] = cy['reserve'] == 1 * T and cy['refusing'] is False and row is not None and row['stage'] == 'done' and e.books_ok()
    out['2'] = {'reserve': cy['reserve'], 'refusing': cy['refusing'], 'swap': str(r)[:120], 'stage': row and row['stage']}
    # 3: an upgrade without the field keeps it
    e.install_arg = base_arg
    e.stop_upgrade_start()
    r3 = e.q(e.x, 'meters')['cycles']['reserve']
    lines[3] = r3 == 1 * T
    out['3'] = {'reserve': r3}
    for k, v in lines.items(): print(f'line {k}: {"green" if v else "RED"} {out[str(k)]}')
    json.dump({'lines': lines, 'out': out}, open(os.path.join(run_dir, 'reserve_arg.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if all(lines.values()) else "FAIL"}: cycles floor in the upgrade argument, {sum(lines.values())} of 3 lines')


if __name__ == '__main__':
    main(sys.argv[1])
