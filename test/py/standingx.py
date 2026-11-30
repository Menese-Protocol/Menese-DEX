"""Standing orders client (docs/TESTS.md): the Candid types of placeStanding and its reads, and helpers.
The exchange wasm is XC_WASM, as for every harness."""
from xc import *
import xc

for n in ('pool', 'tokenIn', 'amount', 'kind', 'onMiss', 'lifeSec', 'to', 'fromSubaccount', 'limit', 'stop', 'trailing', 'dca', 'at',
          'price', 'slipBps', 'trailBps', 'slices', 'intervalSec', 'maxDeviationBps', 'time', 'keep', 'refund', 'tokenOut', 'total',
          'state', 'created', 'expires', 'level', 'above', 'trailTicks', 'nextAt', 'slicesDone', 'placeRow', 'rows', 'fires', 'firings',
          'avgTick', 'triggerTick', 'checks', 'open', 'groupsUp', 'groupsDown', 'pending', 'items', 'total', 'groups', 'check', 'checkMax',
          'execMax', 'fired', 'popped', 'expired', 'queued', 'current', 'standingFeeBps', 'standingAvgWindowSec', 'maxStandingPerOwner',
          'maxStandingPerPool', 'standingMinIntervalSec', 'standingMaxLifeSec', 'standingExecPerCheck', 'tick', 'sqrtPriceX96', 'window',
          'next', 'from', 'owner', 'result', 'stage', 'legs', 'why', 'row'):
    xc.NAMES[f'_{idl_hash(n)}'] = n
xc.MONEY_SETTINGS.add('standingFeeBps')   # src/Settings.mo hasMoney (stage/apply_standing.py)

Null = Types.Null
Kind = Var({'limit': Rec({'price': Nat}), 'stop': Rec({'price': Nat, 'slipBps': Nat}), 'trailing': Rec({'trailBps': Nat, 'slipBps': Nat}),
            'dca': Rec({'slices': Nat, 'intervalSec': Nat, 'maxDeviationBps': Nat}), 'at': Rec({'time': Nat64, 'maxDeviationBps': Nat})})
OnMiss = Var({'keep': Null, 'refund': Null})
PlaceArgs = Rec({'pool': Nat, 'tokenIn': Prin, 'amount': Nat, 'kind': Kind, 'onMiss': OnMiss, 'lifeSec': Opt(Nat), 'to': Opt(Account),
                 'fromSubaccount': Opt(Blob)})


def kind_limit(price): return {'limit': {'price': price}}
def kind_stop(price, slip): return {'stop': {'price': price, 'slipBps': slip}}
def kind_trailing(trail, slip): return {'trailing': {'trailBps': trail, 'slipBps': slip}}
def kind_dca(slices, interval, dev): return {'dca': {'slices': slices, 'intervalSec': interval, 'maxDeviationBps': dev}}
def kind_at(t_ns, dev): return {'at': {'time': t_ns, 'maxDeviationBps': dev}}


def sub_of(n):
    """a 32-byte subaccount, never the default account"""
    return bytes([0xD0, n % 256, (n // 256) % 256]) + bytes(29)


def place(e, u, pool, tin, amount, kind, keep=True, life=None, sub=None, to=None):
    a = {'pool': pool, 'tokenIn': tin.to_str() if hasattr(tin, 'to_str') else tin, 'amount': amount, 'kind': kind,
         'onMiss': {'keep': None} if keep else {'refund': None}, 'lifeSec': [] if life is None else [life],
         'to': [] if to is None else [to], 'fromSubaccount': [] if sub is None else [sub]}
    return e.call(u, e.x, 'placeStanding', (PlaceArgs, a))


def cancel(e, u, oid):
    return e.call(u, e.x, 'cancelStanding', (Nat, oid))


def get(e, oid):
    v = e.q(e.x, 'getStanding', (Nat, oid))
    return v[0] if v else None


def check_of(e, pool):
    v = e.q(e.x, 'standingCheck', (Nat, pool))
    return v[0] if v else None


def average(e, pool, window=None):
    v = e.q(e.x, 'getAverage', (Nat, pool), (Opt(Nat), [] if window is None else [window]))
    return v[0] if v else None


def ring(e, pool):
    out, s = [], 0
    while True:
        r = e.q(e.x, 'standingRing', (Nat, pool), (Nat, s), (Nat, 1000))
        out += [tuple(x) for x in r['items']]
        s += len(r['items'])
        if s >= r['total'] or not r['items']: return out


def trail(e, pool, up):
    out, s = [], 0
    while True:
        r = e.q(e.x, 'standingTrail', (Nat, pool), (Bool, up), (Nat, s))
        out += [(g[0], list(g[1])) for g in r['groups']]
        s += len(r['groups'])
        if s >= r['total'] or not r['groups']: return out


def meters(e):
    return e.q(e.x, 'standingMeters')


def queue(e):
    return list(e.q(e.x, 'standingQueue'))


def opt(v):
    """a Candid opt as Python: None or the value"""
    return v[0] if isinstance(v, list) and v else None


def kind_name(k):
    return next(iter(k))


def fund_sub(e, u, ledger, sub, amount):
    """moves `amount` from u's default account to u's subaccount `sub`, and approves the exchange from it"""
    r = e.call(u, ledger, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(u, sub), 'amount': amount, 'fee': [], 'memo': [], 'created_at_time': []}))
    assert 'Ok' in r or 'ok' in r, r
    r = e.call(u, ledger, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [sub], 'spender': acct(e.x), 'amount': BIG, 'expected_allowance': [],
                                                          'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
    assert 'Ok' in r or 'ok' in r, r


def bal_sub(e, ledger, p, sub=None):
    return e.q(ledger, 'icrc1_balance_of', (Account, acct(p, sub)))
