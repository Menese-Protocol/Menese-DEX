"""Owner locks: lockPosition(position, until).
Lines:
  1 locked until T: removeLiquidity refused at T - 1 s with the lock named, accepted at T;
  2 collectFees accepted while locked (fees paid);
  3 a shorter until refused; an equal or subsequent one accepted (extend only);
  4 a lock with no end refuses every subsequent lockPosition and every removal (also after an upgrade);
  5 a stranger's lockPosition refused; a launch's locked position refused;
  6 each lock is a journal row (exit, "lock"); PositionView shows the lock; every lock reads the same after an upgrade;
  7 the lock entry is gone once the position is emptied (lock reads null, the id is not a position).
  python3 test/py/a43_locks.py <run_dir>"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from gate_g import *
import gate7 as G7

E = 10 ** 8
LINES = {}


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    if not ok: print(f'  line {k} red: {why}', flush=True)


def sec(e): return e.now() // 10 ** 9


def lock(e, u, pos, until):
    return e.call(u, e.x, 'lockPosition', (Nat, pos), (Opt(Nat64), [] if until is None else [until]))


def remove(e, u, pos):
    return e.call(u, e.x, 'removeLiquidity', (Nat, pos), (Opt(Nat), []), (Opt(Account), []))


def main(run_dir):
    users = [who(900 + i) for i in range(8)]
    e = GEnv(users, ntokens=2)
    lp, a, b, stranger, tr, creator, up, buyer = users
    t0, t1 = e.ledgers
    e.activate()
    e.open_pool(lp, 3000, 2 ** 96, -887220, 887220, 10_000 * E, 10_000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    pa = pos_id(e.add(a, pid, -6000, 6000, 100 * E, 100 * E)['ok'])
    pb = pos_id(e.add(b, pid, -6000, 6000, 100 * E, 100 * E)['ok'])
    for _ in range(6):
        e.swap(tr, t0, 20 * E, [pid], t1); e.swap(tr, t1, 20 * E, [pid], t0)
    e.settle()
    rows0 = e.q(e.x, 'rowCount')

    # 1-3: a time lock on a's position
    T = sec(e) + 3_600
    r = lock(e, a, pa, T)
    line(1, 'ok' in r and r['ok']['lock'] == [{'owner': [T]}], f'lock: {r}')
    line(3, 'err' in lock(e, a, pa, T - 1), 'a shorter until accepted')
    line(3, 'ok' in lock(e, a, pa, T), 'an equal until refused')
    r = e.call(a, e.x, 'collectFees', (Nat, pa), (Opt(Account), []))
    line(2, 'ok' in r and any(g['amount'] > 0 for g in r['ok']['legs']), f'collect while locked: {r}')
    e.p.set_time((T - 1) * 10 ** 9); e.run(1)
    r = remove(e, a, pa)
    line(1, 'err' in r and 'locked until' in r['err'], f'remove at T-1: {r}')
    line(1, e.position(pa) is not None and e.position(pa)['liquidity'] > 0, 'position changed by a refused removal')
    # a subsequent until extends the lock
    T2 = T + 600
    line(3, 'ok' in lock(e, a, pa, T2), 'a subsequent until refused')
    e.p.set_time(T * 10 ** 9); e.run(1)
    line(1, 'err' in remove(e, a, pa), 'removal at T after the extension to T2')
    e.p.set_time(T2 * 10 ** 9); e.run(1)
    r = remove(e, a, pa)
    line(1, 'ok' in r, f'remove at T2: {r}')
    e.settle()
    line(7, e.position(pa) is None, 'position still listed after a full removal')

    # 4: no end, on b's position
    r = lock(e, b, pb, None)
    line(4, 'ok' in r and r['ok']['lock'] == [{'owner': []}], f'lock with no end: {r}')
    line(4, 'err' in lock(e, b, pb, sec(e) + 10 ** 9), 'a lock with no end accepted a subsequent until')
    line(4, 'err' in lock(e, b, pb, None), 'a lock with no end accepted another')
    line(4, 'err' in remove(e, b, pb), 'a lock with no end allowed a removal')

    # 5: a stranger; a launch's locked position
    line(5, 'err' in lock(e, stranger, pb, None), "a stranger locked b's position")
    launch_module(e, up)
    lr = e.launch(creator, 'Lock token', 'LCK', 10_000)
    lid = lr['ok']['id']
    e.built(lid)
    e.p.advance_time((G7.OPEN_SEC + 1) * 10 ** 9); e.run(4)
    e.buy(buyer, lid, 3 * G7.TARGET, 0)
    e.settle()
    v = e.view(lid)
    if v['stage'] == 'graduated':
        lpos = v['position'][0]
        line(5, 'err' in lock(e, creator, lpos, None), 'the creator locked the launch position')
        pv = e.position(lpos)
        line(6, pv['lock'] == [{'launch': None}], f'launch position lock view {pv["lock"]}')
    else:
        line(5, False, f'launch did not graduate: {v["stage"]}')

    # 6: journal rows and the upgrade
    locks = []
    for i in range(rows0, e.q(e.x, 'rowCount')):
        g = e.q(e.x, 'getRow', (Nat, i))
        if g and g[0]['result'].startswith(('locked until second', 'locked with no end')): locks.append((i, g[0]['result']))
    # four locks were accepted (a: T, T again, T2; b: no end); refused ones write no row
    line(6, len(locks) == 4, f'lock rows {locks}')
    before = e.position(pb)['lock']
    e.stop_upgrade_start()
    line(6, e.position(pb)['lock'] == before, 'lock changed across the upgrade')
    line(4, 'err' in remove(e, b, pb), 'removal after the upgrade')
    line(4, 'err' in lock(e, b, pb, sec(e) + 60), 'lockPosition after the upgrade')
    line(7, 'err' in lock(e, a, pa, None), 'a removed position took a lock')
    if not e.books_ok(): line(1, False, f'books {e.books_check()}')
    res = {'lines': LINES, 'pass': all(LINES.values()) and len(LINES) == 7}
    json.dump(res, open(os.path.join(run_dir, 'a43_locks.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if res["pass"] else "FAIL"}: owner locks {LINES}')


if __name__ == '__main__':
    d = sys.argv[1]; os.makedirs(d, exist_ok=True)
    main(d)
