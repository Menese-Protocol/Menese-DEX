"""Position transfer in two steps: offerPosition (owner) and acceptPosition (the named principal).
Lines:
  1 after the accept the new owner collects and removes, and the old owner is refused; the fees earned before the
    transfer are paid to the new owner; the owner indexes (myPositions) move; the accept's row carries #transferred;
  2 an owner lock stays with the position: the new owner's removal is refused and a shorter lock is refused;
  3 refused: an offer by someone who is not the owner (and its accept), and of a launch's locked position; an accept by a stranger; an
    accept after the offer is withdrawn; an accept over the recipient's position cap (the offer stays); an accept
    after a removal emptied the position (the offer ended); an accept by the first principal after a new offer to
    another (the new offer replaced it);
  4 no token moves on an offer or an accept (every balance unchanged), and the books equal the ledgers;
  5 an upgrade from the previous release (XC_FROM) keeps every position and its owner index, and a position made
    before it is transferred after it.
  XC_WASM=<module> XC_UPGRADE_WASM=<its steady twin> XC_FROM=<previous release> python3 test/py/a58_transfer.py <run_dir>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gate_g import *
import gate7 as G7

for n in ('transferred', 'from', 'to', 'position', 'owner', 'lock', 'earned0', 'earned1', 'outcome', 'liquidity', 'id', 'result'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

E = 10 ** 8
LINES = {}


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:600], flush=True)


def ps(x): return x.to_str() if hasattr(x, 'to_str') else x


def offer(e, u, pos, to): return e.call(u, e.x, 'offerPosition', (Nat, pos), (Opt(Prin), [] if to is None else [to.to_str()]), (Opt(Blob), []))
def accept(e, u, pos): return e.call(u, e.x, 'acceptPosition', (Nat, pos), (Opt(Blob), []))
def mine(e, u): return sorted(p['id'] for p in e.q(e.x, 'myPositions', (Prin, u.to_str()), (Opt(Nat), []), (Nat, 500)))
def offered(e, pos):
    r = e.q(e.x, 'positionOffer', (Nat, pos))
    return ps(r[0]) if r else None
def sec(e): return e.now() // 10 ** 9


def main(run_dir):
    users = [who(1400 + i) for i in range(10)]
    A, B, C, T, S, creator, up, buyer, D, _ = users
    e = GEnv(users, ntokens=2)
    t0, t1 = e.ledgers
    e.activate()
    e.open_pool(A, 3000, 2 ** 96, -887220, 887220, 1_000 * E, 1_000 * E); e.settle(30, hold=False)
    pid = e.q(e.x, 'listPools')[0]['id']
    P = mine(e, A)[0]
    P2 = pos_id(e.add(A, pid, -6000, 6000, 50 * E, 50 * E)['ok'])
    P3 = pos_id(e.add(A, pid, -6000, 6000, 10 * E, 10 * E)['ok'])
    P4 = pos_id(e.add(A, pid, -6000, 6000, 10 * E, 10 * E)['ok'])
    for k in range(6):
        e.swap(T, t0, 20 * E, [pid], t1) if k % 2 == 0 else e.swap(T, t1, 20 * E, [pid], t0)
    e.settle(60, hold=False)
    leds = [t0, t1]

    # 1 and 4: offer and accept move no token
    bal0 = {u.to_str(): [e.bal(l, u) for l in leds] for u in (A, B)}
    pv0 = e.position(P)
    r1 = offer(e, A, P, B)
    line(1, 'ok' in r1 and offered(e, P) == B.to_str(), f'offer: {str(r1)[:120]}')
    r2 = accept(e, B, P)
    bal1 = {u.to_str(): [e.bal(l, u) for l in leds] for u in (A, B)}
    line(4, bal0 == bal1 and e.books_ok(), f'balances unchanged {bal0 == bal1}; books {e.books_ok()}')
    oc = r2.get('ok', {}).get('outcome', [])
    line(1, 'ok' in r2 and oc and 'transferred' in oc[0] and ps(oc[0]['transferred']['from']) == A.to_str() and ps(oc[0]['transferred']['to']) == B.to_str(),
         f'accept outcome {oc}')
    line(1, P not in mine(e, A) and P in mine(e, B) and ps(e.position(P)['owner']) == B.to_str() and offered(e, P) is None,
         f'A {mine(e, A)}, B {mine(e, B)}')
    ra = e.collect(A, P)
    line(1, 'err' in ra and 'not your position' in ra['err'], f'old owner collects: {str(ra)[:100]}')
    rb = e.collect(B, P); e.settle(30, hold=False)
    got = sorted((pstr(g['token']), g['amount']) for g in rb['ok']['legs']) if 'ok' in rb else rb
    want = sorted([(t0.to_str(), pv0['earned0']), (t1.to_str(), pv0['earned1'])])
    line(1, 'ok' in rb and got == want, f'the fees earned before the transfer, to the new owner: {got} vs {want}')
    rr = e.remove(A, P)
    line(1, 'err' in rr and 'not your position' in rr['err'], f'old owner removes: {str(rr)[:100]}')
    rr = e.remove(B, P); e.settle(30, hold=False)
    line(1, 'ok' in rr and e.position(P) is None and P not in mine(e, B), f'new owner removes: {str(rr)[:100]}')

    # 2: an owner lock stays
    T2 = sec(e) + 3_600
    lk = e.call(A, e.x, 'lockPosition', (Nat, P2), (Opt(Nat64), [T2]), (Opt(Blob), []))
    offer(e, A, P2, B); r = accept(e, B, P2)
    rr = e.remove(B, P2)
    sh = e.call(B, e.x, 'lockPosition', (Nat, P2), (Opt(Nat64), [T2 - 60]), (Opt(Blob), []))
    line(2, 'ok' in lk and 'ok' in r and 'err' in rr and 'locked until' in rr['err'] and 'err' in sh and e.position(P2)['lock'] == [{'owner': [T2]}],
         f'remove {str(rr)[:90]}; shorter lock {str(sh)[:90]}; lock {e.position(P2)["lock"]}')

    # 3: refusals
    r = offer(e, S, P3, D)
    r2 = accept(e, D, P3)
    line(3, 'err' in r and 'not your position' in r['err'] and offered(e, P3) is None and 'err' in r2 and ps(e.position(P3)['owner']) == A.to_str(),
         f'offer by a stranger to another principal: {str(r)[:100]}; that principal accepts: {str(r2)[:80]}')
    offer(e, A, P3, B)
    r = accept(e, C, P3)
    line(3, 'err' in r and 'not your offer' in r['err'] and ps(e.position(P3)['owner']) == A.to_str(), f'stranger accepts: {str(r)[:100]}')
    offer(e, A, P3, None)
    r = accept(e, B, P3)
    line(3, 'err' in r and 'no offer' in r['err'] and ps(e.position(P3)['owner']) == A.to_str(), f'accept after withdrawal: {str(r)[:100]}')
    e.set_settings(maxPositionsPerOwner=1)
    offer(e, A, P3, B)
    r = accept(e, B, P3)
    line(3, 'err' in r and 'too many positions' in r['err'] and offered(e, P3) == B.to_str() and ps(e.position(P3)['owner']) == A.to_str(),
         f'over the cap (B holds {len(mine(e, B))}): {str(r)[:100]}; offer {offered(e, P3)}')
    e.set_settings(maxPositionsPerOwner=500)
    offer(e, A, P3, C)
    r = accept(e, B, P3)
    r2 = accept(e, C, P3)
    line(3, 'err' in r and 'ok' in r2 and ps(e.position(P3)['owner']) == C.to_str(), f'replaced offer: B {str(r)[:80]}; C {str(r2)[:60]}')
    offer(e, A, P4, B)
    e.remove(A, P4); e.settle(30, hold=False)
    r = accept(e, B, P4)
    line(3, offered(e, P4) is None and 'err' in r and e.position(P4) is None, f'accept after the removal: {str(r)[:100]}')
    launch_module(e, up)
    lid = e.launch(creator, 'Tr token', 'TRT', 10_000)['ok']['id']
    e.built(lid)
    e.p.advance_time((G7.OPEN_SEC + 1) * 10 ** 9); e.run(4)
    e.buy(buyer, lid, 3 * G7.TARGET, 0)
    e.settle()
    v = e.view(lid)
    if v['stage'] == 'graduated':
        lpos = v['position'][0]
        r = offer(e, creator, lpos, D)
        line(3, 'err' in r and offered(e, lpos) is None and e.position(lpos)['lock'] == [{'launch': None}], f"offer of a launch's locked position: {str(r)[:100]}")
    else:
        line(3, False, f'launch did not graduate: {v["stage"]}')
    line(4, e.books_ok(), 'books after the refusals')

    # 5: upgrade from the previous release
    frm = os.environ.get('XC_FROM')
    if not frm:
        line(5, False, 'XC_FROM not set')
    else:
        e2 = Env(2, users, exchange_wasm=frm)
        e2.open_pool(A, 3000, 2 ** 96, -887220, 887220, 100 * E, 100 * E); e2.settle(30, hold=False)
        p2 = e2.q(e2.x, 'listPools')[0]['id']
        q = pos_id(e2.add(B, p2, -6000, 6000, 10 * E, 10 * E)['ok']); e2.settle(30, hold=False)
        before = (mine(e2, A), mine(e2, B), json.dumps([str(e2.position(i)) for i in mine(e2, A) + mine(e2, B)]))
        e2.stop_upgrade_start()
        after = (mine(e2, A), mine(e2, B), json.dumps([str(e2.position(i)) for i in mine(e2, A) + mine(e2, B)]))
        o1, o2 = offer(e2, B, q, C), accept(e2, C, q)
        line(5, before == after and 'ok' in o1 and 'ok' in o2 and mine(e2, C) == [q] and mine(e2, B) == [] and e2.books_ok(),
             f'kept {before == after}; transfer after the upgrade {str(o2)[:80]}')

    os.makedirs(run_dir, exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(run_dir, 'a58_transfer.json'), 'w'))
    print('a58_transfer:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 5 else 1)


if __name__ == '__main__':
    main(sys.argv[1])
