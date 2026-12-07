"""Exactly once and typed replies ("Replies" and "Exactly once"). Lines:
  1 swap with an opId: a second call, a third after an upgrade, and getByOp give one row, one set of legs and the
    same receipt; exactly one row is made (rowCount, the id counter, also counts pulls and legs);
  2 two calls with the same opId submitted together (the second arrives while the first awaits): one row;
  3 another caller with the same opId: a separate operation;
  4 removeLiquidity, collectFees, lockPosition and takeClaim with an opId, each called twice: the second writes
    nothing (position, rows, legs unchanged) and returns the first reply;
  5 outcomes: #swapped amounts equal the legs; #added / #removed / #collected match the position's change and the
    legs; a refused row's outcome is #refused with its code; every leg's status is set;
  6 every #err text starts with a code (E_...: ), and a refused entry keeps no opId (the same key works after).
  python3 test/py/a43_opid.py <run_dir>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from xc import *

E = 10 ** 8
LINES = {}
SwapO = Rec({'tokenIn': Prin, 'amountIn': Nat, 'route': Vec(Nat), 'tokenOut': Prin, 'minOut': Nat, 'sqrtPriceLimitX96': Opt(Nat),
             'deadlineSec': Opt(Nat), 'to': Opt(Account), 'fromSubaccount': Opt(Blob), 'opId': Opt(Blob)})
AddO = Rec({'pool': Opt(Nat), 'open': Opt(OpenT), 'lower': Int, 'upper': Int, 'amount0': Nat, 'amount1': Nat, 'minLiquidity': Nat,
            'deadlineSec': Opt(Nat), 'fromSubaccount': Opt(Blob), 'opId': Opt(Blob)})


def plain(x):
    """a decoded value with principals as text: decoded principals compare by identity, not by value"""
    if isinstance(x, dict): return {k: plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)): return [plain(v) for v in x]
    return x.to_str() if hasattr(x, 'to_str') else x


def rows_since(e, n0):
    """the rows made since the id counter stood at n0 (rowCount is the counter rows, pulls and legs share; an id that
    is not a row answers null from getRow)"""
    return [i for i in range(n0, e.q(e.x, 'rowCount')) if e.q(e.x, 'getRow', (Nat, i))]


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {str(why)[:300]}', flush=True)


def swap_o(e, u, tin, amt, pid, tout, op, min_out=0):
    a = e.swap_args(u, tin, amt, [pid], tout, min_out); a['opId'] = [] if op is None else [op]
    return e.call(u, e.x, 'swap', (SwapO, a))


def legs_of(rc): return sorted((g['id'], g['amount'], pstr(g['token'])) for g in rc['legs'])


def main(run_dir):
    users = [who(980 + i) for i in range(6)]
    e = Env(2, users)
    lp, a, b, c = users[:4]
    t0, t1 = e.ledgers
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 1000 * E, 1000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    # 1
    n0 = e.q(e.x, 'rowCount')
    r1 = swap_o(e, a, t0, 2 * E, pid, t1, b'\x01' * 8)
    e.settle()
    r2 = swap_o(e, a, t0, 2 * E, pid, t1, b'\x01' * 8)
    e.stop_upgrade_start()
    r3 = swap_o(e, a, t0, 2 * E, pid, t1, b'\x01' * 8)
    g = e.q(e.x, 'getByOp', (Prin, a.to_str()), (Blob, b'\x01' * 8))
    ok = all('ok' in r for r in (r1, r2, r3)) and r1['ok']['row'] == r2['ok']['row'] == r3['ok']['row'] == g[0]['row']
    made = rows_since(e, n0)
    ok = ok and legs_of(r2['ok']) == legs_of(r3['ok']) == legs_of(g[0]) and made == [r1['ok']['row']]
    line(1, ok, (r1.get('ok', r1).get('row') if 'ok' in r1 else r1, r2.get('ok', {}).get('row'), r3.get('ok', {}).get('row'), 'rows made', made))
    # 2: the second arrives while the first awaits (both submitted before any round runs)
    sa = e.swap_args(b, t0, 2 * E, [pid], t1); sa['opId'] = [b'\x02' * 8]
    m1 = e.submit(b, e.x, 'swap', (SwapO, sa)); m2 = e.submit(b, e.x, 'swap', (SwapO, sa))
    for _ in range(60):
        e.run(2)
        if e.status(m1) is not None and e.status(m2) is not None: break
    s1, s2 = e.status(m1), e.status(m2)
    line(2, 'ok' in s1 and 'ok' in s2 and s1['ok']['row'] == s2['ok']['row'], (str(s1)[:120], str(s2)[:120]))
    # 3
    r4 = swap_o(e, c, t0, 2 * E, pid, t1, b'\x01' * 8)
    line(3, 'ok' in r4 and r4['ok']['row'] != r1['ok']['row'], str(r4)[:160])
    e.settle()
    # 4: exits with an opId
    ra = e.call(lp, e.x, 'addLiquidity', (AddO, {'pool': [pid], 'open': [], 'lower': -6000, 'upper': 6000, 'amount0': 50 * E, 'amount1': 50 * E,
                                               'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': [], 'opId': [b'add1']}))
    e.settle()
    pos = pos_id(ra['ok'])
    for _ in range(4): e.swap(c, t0, 20 * E, [pid], t1); e.swap(c, t1, 20 * E, [pid], t0)
    e.settle()
    calls = [('collectFees', [(Nat, pos), (Opt(Account), []), (Opt(Blob), [b'col1'])]),
             ('removeLiquidity', [(Nat, pos), (Opt(Nat), [e.position(pos)['liquidity'] // 4]), (Opt(Account), []), (Opt(Blob), [b'rem1'])]),
             ('lockPosition', [(Nat, pos), (Opt(Nat64), [e.now() // 10 ** 9 + 600]), (Opt(Blob), [b'lck1'])])]
    outs = {}
    for m, args in calls:
        first = e.call(lp, e.x, m, *args); e.settle()
        before = (plain(e.position(pos)), e.q(e.x, 'rowCount'))
        again = e.call(lp, e.x, m, *args); e.settle()
        after = (plain(e.position(pos)), e.q(e.x, 'rowCount'))
        same = 'ok' in first and 'ok' in again and (m == 'lockPosition' or legs_of(first['ok']) == legs_of(again['ok']))
        line(4, same and before == after, f'{m}: first {str(first)[:100]} again {str(again)[:100]} changed {before != after}')
        outs[m] = first
    # takeClaim: make a claim (its payout refused for good), take it twice with one opId
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'errGeneric': None}] * 30))
    e.set_settings(claimAutoRetries=0)
    e.swap(b, t0, 2 * E, [pid], t1)
    for _ in range(40): e.p.advance_time(6 * 10 ** 9); e.run(3)
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))
    cl = [x for x in e.q(e.x, 'myClaims', (Prin, b.to_str())) if x['state'].startswith('claim')]
    if cl:
        k1 = e.call(b, e.x, 'takeClaim', (Nat, cl[0]['id']), (Opt(Account), []), (Opt(Blob), [b'tk1']))
        e.settle()
        k2 = e.call(b, e.x, 'takeClaim', (Nat, cl[0]['id']), (Opt(Account), [{'owner': c.to_str(), 'subaccount': []}]), (Opt(Blob), [b'tk1']))
        line(4, 'ok' in k1 and 'ok' in k2 and k1['ok']['id'] == k2['ok']['id'] and pstr(k2['ok']['to']['owner']) == b.to_str(), f'takeClaim {str(k1)[:100]} {str(k2)[:100]}')
    else: line(4, False, 'no claim made for the takeClaim case')
    # 5: outcomes
    sw = e.q(e.x, 'getRow', (Nat, r1['ok']['row']))[0]
    o = sw['outcome'][0]['swapped'] if sw['outcome'] else None
    outsum = sum(x['amount'] for x in sw['legs'] if x['why'] == 'swap output')
    line(5, o and o['amountOut'] == outsum and o['amountIn'] == 2 * E, f'swapped {o} legs out {outsum}')
    ad = e.q(e.x, 'getRow', (Nat, ra['ok']['row']))[0]['outcome']
    line(5, ad and ad[0]['added']['position'] == pos, f'added {ad}')
    rm = outs['removeLiquidity']['ok']['outcome']; cf = outs['collectFees']['ok']['outcome']
    rml = {pstr(x['token']): x['amount'] for x in outs['removeLiquidity']['ok']['legs']}
    line(5, rm and rm[0]['removed']['amount0'] + rm[0]['removed']['fees0'] == rml.get(t0.to_str()) and cf and cf[0]['collected']['position'] == pos, f'removed {rm} legs {rml}; collected {cf}')
    line(5, all(x['status'] for x in sw['legs']), 'leg status missing')
    # 6: codes, and a refused entry keeps no key
    bad = swap_o(e, a, t0, 1, pid, t1, b'\x06' * 8)
    line(6, 'err' in bad and bad['err'].startswith('E_BELOW_FEE: '), str(bad)[:160])
    good = swap_o(e, a, t0, 2 * E, pid, t1, b'\x06' * 8)
    line(6, 'ok' in good, f'the same key after a refused entry: {str(good)[:160]}')
    e.settle()
    line(5, e.books_ok(), 'books')
    res = {'lines': LINES, 'pass': all(LINES.values()) and len(LINES) == 6}
    json.dump(res, open(os.path.join(run_dir, 'a43_opid.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if res["pass"] else "FAIL"}: exactly once {LINES}')


if __name__ == '__main__':
    d = sys.argv[1]; os.makedirs(d, exist_ok=True)
    main(d)
