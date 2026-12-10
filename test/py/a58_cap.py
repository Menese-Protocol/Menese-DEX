"""A position cap per owner, set by the DAO (dao_set_position_cap, function 1209).
Lines:
  1 an owner with a DAO cap of 100,000 adds past maxPositionsPerOwner (500) up to 100,000 through the normal
    addLiquidity path, and the next add is refused; an owner without one is refused at 500; a recipient's DAO cap is
    the one acceptPosition checks;
  2 the door: the validator refuses a cap of 0 and above 100,000, an anonymous owner, and clearing a cap that is not
    set; it states the old cap, the new one and the positions held; only governance calls the door; clearing returns
    the owner to maxPositionsPerOwner, its positions stay, it removes one and its next add is refused;
  3 at 100,000 positions of one owner, the reads (myPositions first, middle and last page, getPosition, positionCap
    which reads ownedCount) measured by the cycles a forwarding canister's call burns, at the calibrated price: each
    under the query instruction limit, and within 2x of the same read at 1 position;
  4 the cap survives an upgrade to the steady twin, and an upgrade from the previous release (XC_FROM) takes a cap
    after it.
  XC_WASM=<module> XC_UPGRADE_WASM=<its steady twin> XC_FROM=<previous release> python3 test/py/a58_cap.py <run_dir> [n=100000]"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc
from load11 import calibrate

for n in ('cap', 'set', 'holds', 'id', 'owner'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

E = 10 ** 8
LINES = {}
QUERY_LIMIT = 5_000_000_000    # instructions in one query on the IC
CapArg = Rec({'owner': Prin, 'cap': Opt(Nat)})
AddT = AddArgs


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:600], flush=True)


def validate(e, owner, cap): return e.call(GOV, e.x, 'validate_dao_set_position_cap', (CapArg, {'owner': owner, 'cap': [] if cap is None else [cap]}))
def setcap(e, owner, cap): return e.call(GOV, e.x, 'dao_set_position_cap', (CapArg, {'owner': owner, 'cap': [] if cap is None else [cap]}))
def capv(e, u): return e.q(e.x, 'positionCap', (Prin, u.to_str()))


def bulk(e, u, pid, n, t, lo=-600, hi=600):
    """n positions made by u through addLiquidity, sent 200 at a time (under maxInFlightPerToken); an add refused
    with "token busy" is sent again; the replies that are neither ok nor busy"""
    arg = (AddT, {'pool': [pid], 'open': [], 'lower': lo, 'upper': hi, 'amount0': 10 ** 6, 'amount1': 10 ** 6,
                  'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []})
    made, bad, busy = 0, [], 0
    while made < n and len(bad) == 0:
        msgs = [e.submit(u, e.x, 'addLiquidity', arg) for _ in range(min(200, n - made))]
        left = list(msgs)
        for _ in range(4000):
            e.run(1)
            left = [m for m in left if e.status(m) is None]
            if not left: break
        for m in msgs:
            r = e.status(m)
            if isinstance(r, dict) and 'ok' in r: made += 1
            elif 'token busy' in str(r): busy += 1
            else: bad.append(str(r)[:160])
        if made // 10_000 != (made - len(msgs)) // 10_000: print(f'    {made} adds ({time.time() - t:.0f}s)', flush=True)
    print(f'    {made} positions made, {busy} sent again (token busy), {len(bad)} other: {bad[:3]}', flush=True)
    return bad


def read_cost(e, caller, price, u, m, raw, reps=3):
    """instructions of the read m(raw) made by a canister: the least of reps calls"""
    best = None
    for _ in range(reps):
        e.settle(5, hold=False)
        c0 = e.p.get_cycles_balance(e.x)
        e.call(u, caller, 'forward', (Prin, e.x.to_str()), (Text, m), (Blob, raw))
        ins = (c0 - e.p.get_cycles_balance(e.x)) / price
        best = ins if best is None else min(best, ins)
    return best


def reads(e, caller, price, u, ids):
    mid, last = ids[len(ids) // 2], ids[-1]
    rs = {'myPositions first page': ('myPositions', enc((Prin, u.to_str()), (Opt(Nat), []), (Nat, 100))),
          'myPositions middle page': ('myPositions', enc((Prin, u.to_str()), (Opt(Nat), [mid]), (Nat, 100))),
          'myPositions last page': ('myPositions', enc((Prin, u.to_str()), (Opt(Nat), [last - 1]), (Nat, 100))),
          'getPosition (last)': ('getPosition', enc((Nat, last))),
          'positionCap (ownedCount)': ('positionCap', enc((Prin, u.to_str())))}
    return {k: round(read_cost(e, caller, price, u, m, raw)) for k, (m, raw) in rs.items()}


def all_ids(e, u):
    ids, after = [], []
    while True:
        pg = e.q(e.x, 'myPositions', (Prin, u.to_str()), (Opt(Nat), after), (Nat, 100))
        ids += [p['id'] for p in pg]
        if len(pg) < 100: return ids
        after = [pg[-1]['id']]


def main(run_dir, n):
    t = time.time()
    lp, A, B, C, D, S = [who(1500 + i) for i in range(6)]
    e = Env(2, [lp, A, B, C, D, S])
    t0, t1 = e.ledgers
    hi = (887272 // 60) * 60
    r = e.call(lp, e.x, 'addLiquidity', (AddT, {'pool': [], 'open': [{'tokenA': t0.to_str(), 'tokenB': t1.to_str(), 'fee': 3000, 'sqrtPriceX96': 2 ** 96}],
                                                'lower': -hi, 'upper': hi, 'amount0': 10 ** 5 * E, 'amount1': 10 ** 5 * E, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
    e.settle(30, hold=False)
    pid = e.q(e.x, 'listPools')[0]['id']
    e.set_settings(maxInFlightPerToken=1000)
    default = e.q(e.x, 'getSettings')['maxPositionsPerOwner']
    price, _ = calibrate(e)
    e.p.set_anonymous_sender()
    caller = e.pic.install(os.path.join(ROOT, '.build/caller.wasm'), enc())

    # 3 (baseline): the reads at 1 position
    one = pos_id(e.add(A, pid, -600, 600, 10 ** 6, 10 ** 6)['ok']); e.settle(30, hold=False)
    base = reads(e, caller, price, A, [one, one])

    # 2: the door and its validator
    for bad, word in ((0, 'from 1 to 100000'), (100_001, 'from 1 to 100000')):
        v = validate(e, A.to_str(), bad)
        line(2, 'Err' in v and word in v['Err'], f'cap {bad}: {v}')
    v = validate(e, 'aaaaa-aa', 10)
    line(2, 'Err' in v and "not an owner" in v['Err'], f'management principal: {v}')
    v = validate(e, Principal.anonymous().to_str(), 10)
    line(2, 'Err' in v and "not an owner" in v['Err'], f'anonymous: {v}')
    v = validate(e, A.to_str(), None)
    line(2, 'Err' in v and 'no position cap of its own' in v['Err'], f'clear with none: {v}')
    v = validate(e, A.to_str(), n)
    line(2, 'Ok' in v and f'to {n} (was {default} (maxPositionsPerOwner))' in v['Ok'] and 'holds 1 positions' in v['Ok'], f'validator: {v}')
    try:
        e.call(S, e.x, 'dao_set_position_cap', (CapArg, {'owner': S.to_str(), 'cap': [n]}))
        line(2, False, 'a stranger called the door')
    except Exception as x:
        line(2, capv(e, S)['set'] is False, f'a stranger is refused: {str(x)[:100]}')
    setcap(e, A.to_str(), n)
    line(2, capv(e, A) == {'cap': n, 'set': True, 'holds': 1}, f'positionCap {capv(e, A)}')

    # 1: an owner without a DAO cap stops at maxPositionsPerOwner; one with it goes past
    bulk(e, B, pid, default, t); e.settle(30, hold=False)
    rb = e.add(B, pid, -600, 600, 10 ** 6, 10 ** 6)
    line(1, capv(e, B)['holds'] == default and 'err' in rb and 'too many positions' in rb['err'], f'B at {capv(e, B)["holds"]}: {str(rb)[:100]}')
    bulk(e, A, pid, n - 1, t); e.settle(60, hold=False)
    ids = all_ids(e, A)
    ra = e.add(A, pid, -600, 600, 10 ** 6, 10 ** 6)
    line(1, len(ids) == n and capv(e, A)['holds'] == n and 'err' in ra and 'too many positions' in ra['err'],
         f'A holds {len(ids)} (past {default}), next add {str(ra)[:100]} ({time.time() - t:.0f}s)')
    # the recipient's cap is the one acceptPosition checks
    setcap(e, D.to_str(), 1)
    d1 = pos_id(e.add(D, pid, -600, 600, 10 ** 6, 10 ** 6)['ok'])
    c1 = pos_id(e.add(C, pid, -600, 600, 10 ** 6, 10 ** 6)['ok']); e.settle(30, hold=False)
    e.call(C, e.x, 'offerPosition', (Nat, c1), (Opt(Prin), [D.to_str()]), (Opt(Blob), []))
    ra = e.call(D, e.x, 'acceptPosition', (Nat, c1), (Opt(Blob), []))
    setcap(e, D.to_str(), 2)
    ra2 = e.call(D, e.x, 'acceptPosition', (Nat, c1), (Opt(Blob), []))
    line(1, 'err' in ra and 'too many positions' in ra['err'] and 'ok' in ra2 and capv(e, D)['holds'] == 2,
         f'accept at a DAO cap of 1: {str(ra)[:90]}; at 2: {str(ra2)[:60]}')

    # 3: the reads at n positions
    at_n = reads(e, caller, price, A, ids)
    worst = max(at_n.values())
    grow = {k: round(at_n[k] / max(base[k], 1), 2) for k in at_n}
    line(3, worst < QUERY_LIMIT and all(g <= 2 for g in grow.values()),
         f'at {n}: {at_n}; at 1: {base}; growth {grow}; worst {worst:,} of {QUERY_LIMIT:,}')

    # 4: the cap survives an upgrade to the steady twin
    e.stop_upgrade_start()
    line(4, capv(e, A) == {'cap': n, 'set': True, 'holds': n} and capv(e, D)['cap'] == 2, f'after the upgrade {capv(e, A)}')

    # 2: clearing returns the owner to maxPositionsPerOwner; its positions stay; a removal works, the next add is refused
    v = validate(e, A.to_str(), None)
    setcap(e, A.to_str(), None)
    rr = e.remove(A, ids[-1]); e.settle(30, hold=False)
    ra = e.add(A, pid, -600, 600, 10 ** 6, 10 ** 6)
    line(2, 'Ok' in v and f'(was {n} (set by the DAO))' in v['Ok'] and capv(e, A) == {'cap': default, 'set': False, 'holds': n - 1} and 'ok' in rr
         and 'err' in ra and 'too many positions' in ra['err'], f'cleared: {v}; {capv(e, A)}; remove {str(rr)[:60]}; add {str(ra)[:80]}')
    line(2, e.books_ok(), 'books equal the ledgers')

    # 4: an upgrade from the previous release, then a cap
    frm = os.environ.get('XC_FROM')
    if not frm:
        line(4, False, 'XC_FROM not set')
    else:
        e2 = Env(2, [lp, A, B], exchange_wasm=frm)
        e2.call(lp, e2.x, 'addLiquidity', (AddT, {'pool': [], 'open': [{'tokenA': e2.ledgers[0].to_str(), 'tokenB': e2.ledgers[1].to_str(), 'fee': 3000, 'sqrtPriceX96': 2 ** 96}],
                                                   'lower': -hi, 'upper': hi, 'amount0': 100 * E, 'amount1': 100 * E, 'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': []}))
        e2.settle(30, hold=False)
        p2 = e2.q(e2.x, 'listPools')[0]['id']
        e2.set_settings(maxPositionsPerOwner=1)
        e2.add(B, p2, -600, 600, 10 ** 6, 10 ** 6); e2.settle(30, hold=False)
        e2.stop_upgrade_start()
        r0 = e2.add(B, p2, -600, 600, 10 ** 6, 10 ** 6)
        setcap(e2, B.to_str(), 3)
        r1 = e2.add(B, p2, -600, 600, 10 ** 6, 10 ** 6); r2 = e2.add(B, p2, -600, 600, 10 ** 6, 10 ** 6); r3 = e2.add(B, p2, -600, 600, 10 ** 6, 10 ** 6)
        e2.settle(30, hold=False)
        line(4, 'err' in r0 and 'ok' in r1 and 'ok' in r2 and 'err' in r3 and 'too many positions' in r3['err'] and capv(e2, B) == {'cap': 3, 'set': True, 'holds': 3} and e2.books_ok(),
             f'before the cap {str(r0)[:60]}; adds 2 and 3 ok; the 4th {str(r3)[:60]}')

    os.makedirs(run_dir, exist_ok=True)
    json.dump({'lines': {str(k): v for k, v in sorted(LINES.items())}, 'n': n, 'reads at 1': base, 'reads at n': at_n, 'price': price,
               'seconds': round(time.time() - t)}, open(os.path.join(run_dir, 'a58_cap.json'), 'w'), indent=1)
    print('a58_cap:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), f'({time.time() - t:.0f}s)', flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 4 else 1)


if __name__ == '__main__':
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 100_000)
