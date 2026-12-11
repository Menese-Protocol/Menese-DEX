"""Low cycles: under the reserve the exchange refuses what brings money in or adds work, and never what lets money out.
The balance is put under the line by setting cyclesReserve above it (PocketIC only adds cycles); a top-up (add_cycles)
puts it back above. The world is exit10.py's, with every exit ready, and a standing order placed before the line.
Lines:
  1 under the line, each of the seven entries that pull a deposit or add work (swap at the instant size and at the
    round size, addLiquidity, increaseLiquidity, placeStanding, launch, launchBuy, launcherListToken) answers
    E_LOW_CYCLES, and nothing moves: no new row, no new block on any ledger, the caller's balances unchanged, books
    equal the ledgers; meters().cycles shows refusing = true and lowSince set;
  2 under the line, each of the eight exits (cancel an order in a round, remove all, remove part, collect fees, take a
    claim, merge claims, sell back to the launch curve, cancel a standing order) commits, and every payout is delivered
    by the sweep (paid or merged, one ledger block per paid payout with its amount to the unit), books equal ledgers;
  3 after a top-up above the line, refusing = false and the entries work again: a swap, addLiquidity,
    increaseLiquidity and placeStanding commit, and books equal ledgers.
  XC_WASM=<module> python3 test/py/a61_lowcycles.py <run_dir>"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exit10 as X10
from exit10 import setup, exit_legs, LEG_MEMO, E
from gate_g import *
import standingx as SX
import blockcheck as BC
from a58_increase import inc
from a58_listing import ListArgL
import xc
import pic as PIC

# Canisters get only the cycles PocketIC gives at creation (about 100T): a reserve of 1000T, the setting's ceiling, is
# then above the exchange's balance.
_install = PIC.Pic.install
PIC.Pic.install = lambda self, wasm_path, arg=b'DIDL\x00\x00', cycles=0: _install(self, wasm_path, arg, cycles)

LINES = {}
CODE = 'E_LOW_CYCLES'
EXITS8 = X10.EXITS + ['standing cancel']
for _k in ('refusing', 'lowSince', 'cycles', 'balance', 'reserve'):
    xc.NAMES[f'_{idl_hash(_k)}'] = _k


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:700], flush=True)


def err_text(r):
    if isinstance(r, dict) and 'err' in r: return r['err']
    return None


def ledger_lengths(e, extra=()):
    out = {}
    for l in list(e.ledgers) + list(extra):
        out[l.to_str()] = len(BC.parse(e, l))
    return out


def balances(e, u, extra=()):
    return {l.to_str(): e.bal(l, u) for l in list(e.ledgers) + list(extra)}


def cycles(e):
    return e.q(e.x, 'meters')['cycles']


def main(run_dir):
    t_start = time.time()
    e, c = setup('a61 low cycles')
    lp, uFull, uPart, uCol, uOrd, uClaim, uSell, tr, creator, up = c['users']
    t0, t1, t2 = e.ledgers
    led = c['led']
    pid = c['pid']
    pz = e.pool(pid)
    tok0 = [l for l in e.ledgers if l.to_str() == pstr(pz['token0'])][0]
    so = SX.place(e, tr, pid, tok0, 10 * E, SX.kind_limit(pz['sqrtPriceX96'] * 4), keep=True)
    e.settle()
    if 'ok' not in so: line(2, False, f'standing order not placed: {str(so)[:160]}')

    # The settings delay is shortened to its floor (1 hour), and the reserve change scheduled; a large order is placed
    # in its round (300 s) 150 s before the change comes into force, so it still waits there under the line.
    st, r = raw(e, GOV, 'dao_fee_settings', didc_enc('(Change)', '(record { settingsDelaySec = opt 3600 })'))
    if st != 'ok': raise SystemExit(f'settingsDelaySec: {r}')
    e.activate()
    e.settle(hold=True)
    want = 1_000_000_000_000_000
    st, r = raw(e, GOV, 'dao_settings', didc_enc('(Change)', f'(record {{ cyclesReserve = opt {want} }})'))
    if st != 'ok': raise SystemExit(f'cyclesReserve: {r}')
    at = e.q(e.x, 'getPendingSettings')[0]['at']
    while e.now() < at - 150 * 10 ** 9:
        e.p.advance_time(min(30 * 10 ** 9, at - 150 * 10 ** 9 - e.now())); e.run(2)
    ro = e.swap(uOrd, t1, 800 * E, [pid], t0)
    if not ro.get('ok', {}).get('stage', '').startswith('in round'): raise SystemExit(f'large order: {ro}')
    c['order'] = ro['ok']['row']
    e.p.set_time(at + 10 ** 9); e.run(3)
    e.call(GOV, e.x, 'activateSettings')
    e.settle(hold=True)
    cy = cycles(e)
    under = cy['balance'] < cy['reserve']
    line(1, under and cy['refusing'] is True and cy['lowSince'] != [],
         f'balance {cy["balance"]} reserve {cy["reserve"]} refusing {cy["refusing"]} lowSince {cy["lowSince"]}')
    rd = e.q(e.x, 'getRound', (Nat, pid))
    if not rd or rd[0]['dueAt'] <= e.now(): raise SystemExit(f'the large order is no longer waiting: {rd}')

    # 1: every pulling entry refused, nothing moved
    u = c['users'][7]   # tr: holds every token, approvals on the pool ledgers
    lens0, bals0, rows0 = ledger_lengths(e, [led]), balances(e, u, [led]), e.q(e.x, 'rowCount')
    reqs = [
        ('swap, instant size', lambda: e.swap(u, t0, E // 10, [pid], t1)),
        ('swap, round size', lambda: e.swap(u, t0, 800 * E, [pid], t1)),
        ('addLiquidity', lambda: e.add(u, pid, -600, 600, E, E)),
        ('increaseLiquidity', lambda: inc(e, uCol, c['pos'][uCol.to_str()], E, E)),
        ('placeStanding', lambda: SX.place(e, u, pid, tok0, E, SX.kind_limit(pz['sqrtPriceX96'] * 4), keep=True)),
        ('launch', lambda: e.launch(creator, 'Low token', 'LOWC', 10_000)),
        ('launchBuy', lambda: e.buy(u, c['lid'], E)),
        ('launcherListToken', lambda: e.call(u, e.x, 'launcherListToken', (ListArgL, {'ledger': t2.to_str(), 'minPosition': 0}))),
    ]
    for name, f in reqs:
        r = f()
        t = err_text(r)
        line(1, t is not None and t.startswith(CODE + ':'), f'{name}: {str(r)[:200]}')
    e.run(3)
    lens1, bals1, rows1 = ledger_lengths(e, [led]), balances(e, u, [led]), e.q(e.x, 'rowCount')
    line(1, lens0 == lens1 and bals0 == bals1 and rows0 == rows1 and e.books_ok(),
         f'ledger blocks unchanged {lens0 == lens1}; caller balances unchanged {bals0 == bals1}; rows {rows0} -> {rows1}; books {e.books_check()}')

    # 2: every exit commits and pays
    reqs = {
        'remove all': (uFull, 'removeLiquidity', [(Nat, c['pos'][uFull.to_str()]), (Opt(Nat), []), (Opt(Account), [])]),
        'remove part': (uPart, 'removeLiquidity', [(Nat, c['pos'][uPart.to_str()]), (Opt(Nat), [e.position(c['pos'][uPart.to_str()])['liquidity'] // 2]), (Opt(Account), [])]),
        'collect': (uCol, 'collectFees', [(Nat, c['pos'][uCol.to_str()]), (Opt(Account), [])]),
        'cancel order': (uOrd, 'cancelOrder', [(Nat, c['order'])]),
        'take claim': (uClaim, 'takeClaim', [(Nat, c['claims'][0]['id']), (Opt(Account), [])]),
        'merge claims': (uClaim, 'mergeClaims', [(Prin, t1.to_str()), (Opt(Account), [])]),
        'standing cancel': (tr, 'cancelStanding', [(Nat, so['ok']['id'] if 'ok' in so else 0)]),
        'sell on the curve': (uSell, 'launchSell', [(X10.SellArgs, {'launch': c['lid'], 'amount': c['held'], 'minOut': 0, 'deadlineSec': [], 'to': [], 'fromSubaccount': []})]),
    }
    rows = {}
    for name in EXITS8:
        who_, m, args = reqs[name]
        msg = e.submit(who_, e.x, m, *args)
        st = None
        for _ in range(200):
            e.p.advance_time(2 * 10 ** 9); e.run(2)
            st = e.status(msg)
            if st is not None: break
        if not isinstance(st, dict) or 'reject' in st or 'ok' not in st:
            line(2, False, f'{name}: refused: {str(st)[:200]}'); continue
        ok = st['ok']
        if name == 'cancel order' and ok.get('stage', '').startswith('in round'): e.step_until_out_of_rounds([c['order']])
        if name == 'standing cancel' and not ok.get('rows'): line(2, False, f'standing cancel: no row: {str(ok)[:300]}'); continue
        rows[name] = ('row', c['order']) if name == 'cancel order' else ('row', ok['rows'][-1]) if name == 'standing cancel' \
            else [g['id'] for g in ok['legs']] if 'legs' in ok else [ok['id']]
        line(2, bool(exit_legs(e, rows[name])), f'{name}: committed with {len(exit_legs(e, rows[name]))} payouts')
    for _ in range(150):
        e.p.advance_time(6 * 10 ** 9); e.run(3)
        if all(g['state'].startswith(('paid', 'merged')) for rid in rows.values() for g in exit_legs(e, rid)): break
    for name, rid in rows.items():
        for g in exit_legs(e, rid):
            if not g['state'].startswith(('paid', 'merged')): line(2, False, f'{name}: payout {g["id"]} not delivered: {g["state"]}')
    found, by_memo = BC.reconcile(e)
    line(2, not found, f'blockcheck (every block against the journal, amounts to the unit): {found[:4]}')
    for name, rid in rows.items():
        for g in exit_legs(e, rid):
            if g['state'].startswith('paid'):
                n = len(by_memo.get((pstr(g['token']), LEG_MEMO, g['id']), []))
                if n != 1: line(2, False, f'{name}: payout {g["id"]} has {n} blocks with its memo')
    line(2, len(rows) == len(EXITS8) and e.books_ok() and cycles(e)['refusing'] is True,
         f'{len(rows)} of {len(EXITS8)} exits committed under the line; books {e.books_check()}; still refusing {cycles(e)["refusing"]}')

    # 3: a top-up, and the entries work again
    e.p.add_cycles(e.x, cy['reserve'] - e.p.get_cycles_balance(e.x) + 50 * 10 ** 12)   # the top-up
    e.run(2)
    cy = cycles(e)
    line(3, cy['balance'] >= cy['reserve'] and cy['refusing'] is False, f'after the top-up: balance {cy["balance"]} reserve {cy["reserve"]} refusing {cy["refusing"]}')
    r1 = e.swap(u, t0, E // 10, [pid], t1)
    r2 = e.add(u, pid, -600, 600, E, E)
    pos2 = pos_id(r2['ok']) if 'ok' in r2 else None
    r3 = inc(e, u, pos2, E, E) if pos2 is not None else {'err': 'no position'}
    r4 = SX.place(e, u, pid, tok0, E, SX.kind_limit(pz['sqrtPriceX96'] * 4), keep=True)
    e.settle()
    for name, r in (('swap', r1), ('addLiquidity', r2), ('increaseLiquidity', r3), ('placeStanding', r4)):
        line(3, isinstance(r, dict) and 'ok' in r, f'{name}: {str(r)[:160]}')
    line(3, e.books_ok(), f'books {e.books_check()}')

    os.makedirs(run_dir, exist_ok=True)
    json.dump({str(k): v for k, v in sorted(LINES.items())}, open(os.path.join(run_dir, 'a61_lowcycles.json'), 'w'))
    print('a61_lowcycles:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), f'({time.time() - t_start:.0f}s)', flush=True)
    sys.exit(0 if all(LINES.values()) and len(LINES) == 3 else 1)


if __name__ == '__main__':
    main(sys.argv[1])
