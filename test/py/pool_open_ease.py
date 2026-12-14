"""Function 1212, dao_ease_pool_open: governance LOWERS the pool-opening settings, in force at once (a
lowering only makes opening a pool easier, so it does not wait 48 hours; a raise and every other setting keep the settings delay).
Each line is a case; every case that changes state ends with the books equal to the ledgers.
  1  the least value $1,000 -> $100 and the route floor $500 -> $50, called by governance: getPoolOpenSettings shows
     them at once (under a minute of the harness clock, against the 48-hour delay); a $300 opening of the dollar coin and an unknown coin, refused before the call
     with E_POOL_TOO_SMALL, opens after it; the settings waiting for their delay (a trading change scheduled before)
     are byte-for-byte the same, the second they come into force included;
  2  a raise (the least value $100 -> $200) is refused by the validator and by the door; the state hash is unchanged;
  3  a setting outside the six (settingsDelaySec lowered, poolFeeMinDepthUsd lowered, a mix of one of the six with
     one outside) is refused by both; the state hash is unchanged;
  4  a caller other than governance traps; the state hash is unchanged;
  5  a value equal to the one in force, and nothing at all, are refused: nothing gets easier;
  6  the MENES bounds: a ceiling under the fallback is refused (poolFeeMenesMin <= fallback <= max); fallback, floor
     and ceiling lowered together are in force at once;
  7  the fee $20 -> $0: the next opening pays nothing (the DAO book does not grow, the opener's MENES does not move);
  8  while a pool-opening change waits for its delay (dao_fee_settings), the door refuses, so the waiting change cannot
     later undo the lower values; once it is in force the door works again;
  9  the validator's text names each change, old value to new, and says it is in force when the proposal executes.
  XC_WASM=<module> python3 test/py/pool_open_ease.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xc
from xc import *
import pool_open_fee as F

for n in ('Ok', 'Err', 'at', 'settings', 'poolFeeMenesFallback', 'poolFeeMenesMin', 'poolFeeMenesMax', 'claimAutoRetries'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

E8, USD = F.E8, F.USD
LINES = {}


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:900], flush=True)


def val_text(r):
    """(ok, text) of a Validation reply"""
    if isinstance(r, dict):
        if 'Ok' in r: return True, r['Ok']
        if 'Err' in r: return False, r['Err']
    return None, r


def ease(e, who_, **ch):
    """the validator's reply, and whether the door trapped, with the state hash before and after the door"""
    v = val_text(e.call(GOV, e.x, 'validate_dao_ease_pool_open', change_arg(ch)))
    h0 = e.state_hash()
    try:
        e.call(who_, e.x, 'dao_ease_pool_open', change_arg(ch)); trapped = False
    except Exception as ex:
        trapped = str(ex)[:200] or True
    return v, trapped, h0, e.state_hash()


def refused(e, who_=None, **ch):
    v, trapped, h0, h1 = ease(e, who_ or GOV, **ch)
    return (who_ is not None or v[0] is False) and bool(trapped) and h0 == h1, (v, trapped)


def same(a, b):
    """equal decoded values (a decoded Principal compares by identity, its text by value)"""
    return repr(a) == repr(b)


def cur(e):
    return e.q(e.x, 'getPoolOpenSettings')['current']


def main():
    A, B = who(11), who(12)
    e = F.World([A, B])

    # 1
    pend0 = e.q(e.x, 'getPendingSettings')
    e.call(GOV, e.x, 'dao_settings', change_arg({'claimAutoRetries': 7}))
    pend = e.q(e.x, 'getPendingSettings')
    n0, b0 = e.q(e.x, 'rowCount'), e.bals(A)
    r0 = e.open(A, 'USD', 'Y', 150)
    before_refused = 'err' in r0 and r0['err'].startswith('E_POOL_TOO_SMALL') and e.q(e.x, 'rowCount') == n0 and e.bals(A) == b0
    t0 = e.now()
    v, trapped, _, _ = ease(e, GOV, poolOpenMinUsd=100 * USD, routeMinUsd=50 * USD)
    c = cur(e)
    elapsed = e.now() - t0   # in force at once: under a minute of the harness clock, against the 48-hour delay
    pend1 = e.q(e.x, 'getPendingSettings')
    r = e.open(A, 'USD', 'Y', 150)
    row = F.done(e, r)
    chk = {'nothing pending at first': pend0 == [], 'trading change waits': bool(pend), 'refused before': before_refused,
           'validator ok': v[0] is True, 'door ran': trapped is False, 'under a minute': elapsed < 60 * 10 ** 9,
           'values in force': (c['poolOpenMinUsd'], c['routeMinUsd'], c['poolOpenFeeUsd']) == (100 * USD, 50 * USD, 20 * USD),
           'waiting settings same': same(pend1, pend), 'no pool-open change waits': e.q(e.x, 'getPoolOpenSettings')['pending'] == [],
           'opens after': 'ok' in r and bool(row) and 'pool fee' in row['result'], 'books': e.books_ok()}
    line(1, all(chk.values()), ([k for k, x in chk.items() if not x], elapsed, v, r, row and row['result']))

    # 2
    ok, why = refused(e, poolOpenMinUsd=200 * USD)
    ok2, why2 = refused(e, poolOpenMinUsd=50 * USD, routeMinUsd=60 * USD)   # one lower, one raised
    line(2, ok and ok2 and cur(e)['poolOpenMinUsd'] == 100 * USD and 'raise' in str(why[0][1]), (why, why2))

    # 3
    a, wa = refused(e, settingsDelaySec=3_600)
    b, wb = refused(e, poolFeeMinDepthUsd=1_000 * USD)
    m, wm = refused(e, poolOpenMinUsd=10 * USD, claimAutoRetries=1)
    line(3, a and b and m and cur(e)['poolOpenMinUsd'] == 100 * USD, (wa, wb, wm))

    # 4
    o, wo = refused(e, who_=B, poolOpenMinUsd=10 * USD)
    line(4, o and cur(e)['poolOpenMinUsd'] == 100 * USD, wo)

    # 5
    s, ws = refused(e, poolOpenMinUsd=100 * USD)
    z, wz = refused(e)
    line(5, s and z, (ws, wz))

    # 6
    f0 = cur(e)
    k, wk = refused(e, poolFeeMenesMax=f0['poolFeeMenesFallback'] - 1)
    v, trapped, _, _ = ease(e, GOV, poolFeeMenesFallback=40 * E8, poolFeeMenesMin=20 * E8, poolFeeMenesMax=160 * E8)
    c = cur(e)
    line(6, k and v[0] is True and trapped is False and (c['poolFeeMenesFallback'], c['poolFeeMenesMin'], c['poolFeeMenesMax']) == (40 * E8, 20 * E8, 160 * E8),
         (wk, v, trapped, c))

    # 7
    v, trapped, _, _ = ease(e, GOV, poolOpenFeeUsd=0)
    d0, m0 = e.dao('MEN'), e.bals(A)['MEN']
    t = e.terms('ICP', 'X')
    r = e.open(A, 'ICP', 'X', 200)
    row = F.done(e, r)
    line(7, v[0] is True and trapped is False and cur(e)['poolOpenFeeUsd'] == 0 and not t['fee'] and 'ok' in r and row
         and 'pool fee' not in row['result'] and e.dao('MEN') == d0 and e.bals(A)['MEN'] == m0 and e.books_ok(),
         (v, trapped, t, r, row and row['result'], e.dao('MEN') - d0, m0 - e.bals(A)['MEN']))

    # 8
    e.call(GOV, e.x, 'dao_fee_settings', change_arg({'poolOpenMinUsd': 500 * USD}))
    waits = e.q(e.x, 'getPoolOpenSettings')['pending']
    w8, ww = refused(e, routeMinUsd=10 * USD)
    at = e.q(e.x, 'getPendingSettings')[0]['at']
    e.p.set_time(max(e.now(), at) + 10 ** 9); e.run(2)
    e.call(GOV, e.x, 'activateSettings')
    in_force = cur(e)['poolOpenMinUsd'] == 500 * USD and e.q(e.x, 'getPoolOpenSettings')['pending'] == []
    v, trapped, _, _ = ease(e, GOV, poolOpenMinUsd=100 * USD)
    line(8, waits and w8 and in_force and v[0] is True and trapped is False and cur(e)['poolOpenMinUsd'] == 100 * USD, (waits, ww, in_force, v, trapped))

    # 9
    ok9, txt = val_text(e.call(GOV, e.x, 'validate_dao_ease_pool_open', change_arg({'poolOpenMinUsd': 90 * USD, 'routeMinUsd': 40 * USD})))
    line(9, ok9 is True and 'poolOpenMinUsd 100000000 -> 90000000' in txt and 'routeMinUsd 50000000 -> 40000000' in txt
         and 'in force when this proposal executes' in txt, txt)

    red = [k for k, v in sorted(LINES.items()) if not v]
    print('RESULT', 'PASS' if not red else f'RED lines {red}', flush=True)
    sys.exit(1 if red else 0)


if __name__ == '__main__':
    main()
