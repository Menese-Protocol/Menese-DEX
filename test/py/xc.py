"""Exchange test client on PocketIC: ledgers (FaultLedger), the exchange, typed calls, books checks."""
import os, re, base64, hashlib, time
from pic import Pic
import ic
from ic.candid import Types, encode, decode
from ic.principal import Principal

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
Nat, Int, Text, Bool, Blob, Prin = Types.Nat, Types.Int, Types.Text, Types.Bool, Types.Vec(Types.Nat8), Types.Principal
Opt, Vec, Rec, Var = Types.Opt, Types.Vec, Types.Record, Types.Variant
Nat8, Nat64 = Types.Nat8, Types.Nat64
Account = Rec({'owner': Prin, 'subaccount': Opt(Blob)})


def idl_hash(s):
    h = 0
    for c in s.encode(): h = (h * 223 + c) % 2 ** 32
    return h


NAMES = {}
# the launch modules a test world's cases approve (a launch module must be on ledgerModules
# first); a world lists them in its install argument, beside the test ledger. Set before the world is made.
APPROVE_MODULES = []
# the pools-page reads' checks after every exchange update call (test/py/pools_check.py), when XC_POOLS_CHECK names an output dir
POOLS_HOOK = None
# the notice before an upgrade given when a world is made (Env.announce_upgrade); test/py/a58_notice.py, which tests the
# notice itself, turns it off
ANNOUNCE_AT_START = True
for f in ('exchange.did',):   # written by test/build_modules.sh from this tree's src
    p = os.path.join(ROOT, '.build', f)
    if os.path.exists(p):
        for n in re.findall(r'([A-Za-z_][A-Za-z0-9_]*)\s*:', open(p).read()):
            NAMES[f'_{idl_hash(n)}'] = n
for n in ('way0', 'way1', 'waiting', 'n0', 'n1', 'ok', 'err', 'Ok', 'Err', 'owner', 'subaccount', 'Duplicate', 'duplicate_of', 'InsufficientFunds', 'balance', 'TooOld',
          'TemporarilyUnavailable', 'GenericError', 'message', 'error_code', 'BadFee', 'expected_fee', 'InsufficientAllowance', 'allowance',
          'Nat', 'Int', 'Blob', 'Text', 'Array', 'Map', 'id', 'block', 'blocks', 'log_length', 'archived_blocks', 'btype', 'tx',
          # the fault ledger's concurrency record, and the views of carry and of the opening round
          'inside', 'max', 'pricedOut', 'sidePosition', 'left', 'out', 'rounds', 'tokens', 'fee', 'roundNet', 'fits',
          # the pools-page reads
          'basis', 'put0', 'put1', 'back0', 'back1', 'fees0Paid', 'fees1Paid', 'in0_24h', 'in1_24h', 'lpFee0_30d', 'lpFee1_30d', 'since',
          # the block search (openWork.searching) and the isolated clears (the clearing meters, stopped())
          'searching', 'clears', 'clearSkips', 'passesMax', 'pools', 'openings',
          # carry (getCarry's held)
          'held',
          # the state pages (stateTextPage's reply: the field names are in no saved interface file)
          'text', 'next'):
    NAMES[f'_{idl_hash(n)}'] = n


def named(v):
    if isinstance(v, dict):
        return {NAMES.get(k, k): named(x) for k, x in v.items()}
    if isinstance(v, list):
        return [named(x) for x in v]
    if isinstance(v, tuple):
        return tuple(named(x) for x in v)
    return v


def dec(r):
    d = decode(bytes(r))
    vals = [named(x['value']) for x in d]
    return vals[0] if len(vals) == 1 else vals


def enc(*tv):
    return encode([{'type': t, 'value': v} for t, v in tv])


def pstr(p):
    """a principal's text, from a decoded Principal or text"""
    return p.to_str() if hasattr(p, 'to_str') else str(p)


def who(n):
    return Principal.self_authenticating(bytes([n % 256, n // 256]) * 16)


def acct(p, sub=None):
    return {'owner': p.to_str() if hasattr(p, 'to_str') else p, 'subaccount': [] if sub is None else [sub]}


Mode = Var({'none': Types.Null, 'rejectBefore': Types.Null, 'applyThenReject': Types.Null, 'applyThenErr': Types.Null,
            'okWithoutApply': Types.Null, 'dupLie': Types.Null, 'errBusy': Types.Null, 'delay': Nat, 'hold': Text,
            'applyThenHold': Text, 'errGeneric': Types.Null, 'applyThenFalseErr': Types.Null})
ApproveArgs = Rec({'from_subaccount': Opt(Blob), 'spender': Account, 'amount': Nat, 'expected_allowance': Opt(Nat), 'expires_at': Opt(Nat64),
                   'fee': Opt(Nat), 'memo': Opt(Blob), 'created_at_time': Opt(Nat64)})
TransferArgs = Rec({'from_subaccount': Opt(Blob), 'to': Account, 'amount': Nat, 'fee': Opt(Nat), 'memo': Opt(Blob), 'created_at_time': Opt(Nat64)})
SwapArgs = Rec({'tokenIn': Prin, 'amountIn': Nat, 'route': Vec(Nat), 'tokenOut': Prin, 'minOut': Nat, 'sqrtPriceLimitX96': Opt(Nat),
                'deadlineSec': Opt(Nat), 'to': Opt(Account), 'fromSubaccount': Opt(Blob)})
OpenT = Rec({'tokenA': Prin, 'tokenB': Prin, 'fee': Nat, 'sqrtPriceX96': Nat})
AddArgs = Rec({'pool': Opt(Nat), 'open': Opt(OpenT), 'lower': Int, 'upper': Int, 'amount0': Nat, 'amount1': Nat, 'minLiquidity': Nat,
               'deadlineSec': Opt(Nat), 'fromSubaccount': Opt(Blob)})
SettingsT = Rec({'daoFeeDen': Nat, 'feeTiers': Vec(Nat), 'tickCap': Nat, 'largeOrderBps': Nat, 'instantCapBps': Nat, 'roundSec': Nat,
                 'settingsDelaySec': Nat, 'callTimeoutSec': Nat, 'maxInFlightPerToken': Nat, 'maxPositionsPerOwner': Nat,
                 'maxOrdersPerRound': Nat, 'defaultDeadlineSec': Nat, 'claimAutoRetries': Nat, 'curveFeeBps': Nat, 'hubs': Vec(Prin)})
SettingsF = Rec({'daoFeeDen': Nat, 'feeTiers': Vec(Nat), 'tickCap': Nat, 'largeOrderBps': Nat, 'instantCapBps': Nat, 'roundSec': Nat,
                 'settingsDelaySec': Nat, 'callTimeoutSec': Nat, 'maxInFlightPerToken': Nat, 'maxPositionsPerOwner': Nat,
                 'maxOrdersPerRound': Nat, 'defaultDeadlineSec': Nat, 'claimAutoRetries': Nat, 'curveFeeBps': Nat, 'hubs': Vec(Prin),
                 'launchQuote': Prin, 'graduationTarget': Nat, 'launchSupply': Nat, 'openingSec': Nat, 'openingMaxBps': Nat,
                 'creatorMaxBuyBps': Nat, 'creatorFeeBps': Nat, 'launchPoolFee': Nat, 'launchFee': Nat, 'launchCycles': Nat,
                 'launchController': Opt(Prin)})
GetBlocks = Vec(Rec({'start': Nat, 'length': Nat}))
# large orders (src/Settings.mo Rounds): the install argument's rounds. A test world installs with ROUNDS_COMPAT, the
# classification the harnesses were written for (an order taking 2.4% of a side is large: on one even range a 5% price
# move, the retired largeOrderBps 500, takes 1 - 1/sqrt(1.05) = 2.41% of the side) and room for many rounds, so the carry and band harnesses see rounds
# as before; a world that tests the two-round rule sets its own (test/py/rounds_cap.py). A build before rounds ignores
# the field.
RoundsT = Rec({'roundEntryBps': Nat, 'maxRounds': Nat})
ROUNDS_COMPAT = {'roundEntryBps': 240, 'maxRounds': 50}
# opening a pool (src/Settings.mo PoolOpen): the install argument's poolOpen. A test world installs with the fee, the
# least value and the route floor off (POOL_OPEN_OFF), so every other harness opens pools as before; a world that tests
# them sets its own (test/py/pool_open_fee.py). A build before poolOpen ignores the field.
FeedAssetT = Rec({'token': Prin, 'symbol': Text})
PoolOpenT = Rec({'poolFeeToken': Opt(Prin), 'poolOpenFeeUsd': Nat, 'poolFeeWindowSec': Nat, 'poolFeeMinDepthUsd': Nat,
                 'poolFeeMenesFallback': Nat, 'poolFeeMenesMin': Nat, 'poolFeeMenesMax': Nat, 'dollarCoins': Vec(Prin),
                 'feedAssets': Vec(FeedAssetT), 'xrc': Opt(Prin), 'menesIcpPool': Opt(Prin), 'priceMaxAgeSec': Nat,
                 'poolOpenMinUsd': Nat, 'routeMinUsd': Nat})
POOL_OPEN_OFF = {'poolFeeToken': [], 'poolOpenFeeUsd': 0, 'poolFeeWindowSec': 1800, 'poolFeeMinDepthUsd': 5_000_000_000,
                 'poolFeeMenesFallback': 0, 'poolFeeMenesMin': 0, 'poolFeeMenesMax': 0, 'dollarCoins': [], 'feedAssets': [],
                 'xrc': [], 'menesIcpPool': [], 'priceMaxAgeSec': 300, 'poolOpenMinUsd': 0, 'routeMinUsd': 0}
LedgerInit = Rec({'symbol': Text, 'decimals': Nat8, 'fee': Nat, 'minter': Prin, 'initial': Vec(Types.Tuple(Prin, Nat))})

SETTING_TYPES = {'feeTiers': Vec(Nat), 'hubs': Vec(Prin), 'launchQuote': Prin, 'launchController': Opt(Prin), 'feeSplitter': Opt(Prin), 'snsRoot': Opt(Prin)}


# src/Settings.mo hasMoney: the settings that move money or charge, set through dao_fee_settings; every other one is
# a trading setting, set through dao_settings
MONEY_SETTINGS = {'daoFeeDen', 'feeTiers', 'settingsDelaySec', 'curveFeeBps', 'launchQuote', 'graduationTarget', 'launchSupply',
                  'creatorFeeBps', 'launchPoolFee', 'launchFee', 'launchCycles', 'launchController', 'feeSplitter', 'snsRoot', 'maxLauncherShareBps', 'historyArchiveBytes'}
ListArg = Rec({'ledger': Prin, 'minPosition': Nat, 'delist': Types.Bool})
UpgradeArg = Rec({'moduleHash': Blob, 'reason': Text})


def change_arg(changes):
    """(type, value) of a settings Change holding only the given fields; Candid reads the fields left out as null.
    launchController and feeSplitter take [] (none) or [principal], as settings_plain gives them."""
    ps = lambda p: p.to_str() if hasattr(p, 'to_str') else p
    t, v = {}, {}
    for k, x in changes.items():
        if k == 'retentionSec': t[k] = Opt(Nat); v[k] = [x]; continue
        t[k] = Opt(SETTING_TYPES.get(k, Nat))
        if k == 'hubs': x = [ps(h) for h in x]
        elif k == 'launchQuote': x = ps(x)
        elif k in ('launchController', 'feeSplitter', 'snsRoot'): x = [ps(h) for h in x]
        v[k] = [x]
    return (Rec(t), v)


def settings_type(cur):
    """the settings record of whichever build answers: every field is Nat except those named above"""
    return Rec({k: SETTING_TYPES.get(k, Nat) for k in cur})


def settings_plain(cur):
    ps = lambda p: p.to_str() if hasattr(p, 'to_str') else p
    out = dict(cur)
    for k in ('hubs', 'launchController', 'feeSplitter'):
        if k in out: out[k] = [ps(x) for x in out[k]]
    if 'launchQuote' in out: out['launchQuote'] = ps(out['launchQuote'])
    return out


GOV = who(1)
MINTER = who(2)
BIG = 10 ** 30


class Env:
    """A fresh PocketIC with ledgers and one exchange. Users get balances and approvals on every ledger."""

    def __init__(self, ntokens=2, users=(), fee=10_000, exchange_wasm=None):
        self.pic = Pic(getattr(type(self), 'SUBNETS', None)())  if getattr(type(self), 'SUBNETS', None) else Pic()   # a subclass may name a topology
        self.p = self.pic.p
        self.users = list(users)
        self.ledgers = []
        self.launch_ledgers = {}   # launch ledger -> its ledger fee (read by blockcheck.py)
        lw = os.environ.get('XC_LEDGER') or os.path.join(ROOT, '.build/fault_ledger.wasm')   # XC_LEDGER: test/py/drain.py's counting ledger
        for i in range(ntokens):
            arg = enc((LedgerInit, {'symbol': f'T{i}', 'decimals': 8, 'fee': fee, 'minter': MINTER.to_str(),
                                    'initial': [(u.to_str(), BIG) for u in self.users]}))
            self.ledgers.append(self.pic.install(lw, arg))
        self.ledgers.sort(key=lambda c: c.bytes)
        xw = exchange_wasm or os.environ.get('XC_WASM') or os.path.join(ROOT, '.build/exchange.wasm')
        self.xw = xw
        self.xw_now = xw   # the module installed now (upgrade changes it); launchwasm.py reads its interface
        # the ledger modules this world installs, so listing finds them on ledgerModules
        self.modules = [(hashlib.sha256(open(lw, 'rb').read()).digest(), 'test ledger')] + list(getattr(type(self), 'EXTRA_MODULES', [])) + \
            [(h, f'test launch module {i + 1}') for i, h in enumerate(APPROVE_MODULES)]
        self.x = self.pic.install(xw, self.install_arg())
        self.xs = self.x.to_str()
        # every upgrade of the exchange in a test world takes the normal path: dao_announce_upgrade, the notice's
        # window waited out on the PocketIC clock, then the upgrade (the emergency door has its own tests)
        if not hasattr(self.pic, 'announcers'): self.pic.announcers = {}
        self.pic.announcers[self.x.bytes] = self.announce_upgrade
        # The notice is given when the world is made and its window is waited out at once, before any case builds its
        # state: the case then runs inside the open window (as trading goes on during a notice on the IC), and its
        # upgrade finds the notice open with no move of the clock in the middle of the case.
        if ANNOUNCE_AT_START:
            self.announce_upgrade(self.pic.as_installed(open(os.environ.get('XC_UPGRADE_WASM') or self.xw, 'rb').read()), settle=True)
        for u in self.users:
            for l in self.ledgers:
                self.call(u, l, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(self.x), 'amount': BIG, 'expected_allowance': [],
                                                                  'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
        for l in self.ledgers:
            self.list_token(l, 0)
        try:
            self.q(self.x, 'getRound', (Nat, 0)); self.has_rounds = True
        except Exception:
            self.has_rounds = False
        if os.environ.get('XC_TRACE'):   # trace validation (test/py/tracer.py); off unless set
            import tracer
            tracer.attach(self, os.environ['XC_TRACE'])

    def install_arg(self):
        """the exchange's install (and upgrade) argument: governance, and the ledger modules of this world. A build
        before ledgerModules ignores the field."""
        LM = Opt(Vec(Rec({'hash': Types.Vec(Types.Nat8), 'name': Types.Text})))
        mods = [{'hash': list(h), 'name': n} for h, n in getattr(self, 'modules', [])]
        po = self.pool_open() if hasattr(self, 'pool_open') else POOL_OPEN_OFF
        ro = self.rounds() if hasattr(self, 'rounds') else ROUNDS_COMPAT
        return enc((Rec({'governance': Prin, 'ledgerModules': LM, 'poolOpen': Opt(PoolOpenT), 'rounds': Opt(RoundsT)}),
                    {'governance': GOV.to_str(), 'ledgerModules': [mods] if mods else [], 'poolOpen': [po], 'rounds': [ro]}))

    def call(self, who_, cid, m, *tv):
        hook = POOLS_HOOK and cid == getattr(self, 'x', None) and POOLS_HOOK.wants(m)
        if hook: POOLS_HOOK.before(self, who_, m, tv)
        self.p.set_sender(who_)
        r = dec(self.pic.update(cid, m, enc(*tv)))
        if hook: POOLS_HOOK.after(self, who_, m, tv, r)
        return r

    def q(self, cid, m, *tv):
        self.p.set_anonymous_sender()
        return dec(self.pic.query(cid, m, enc(*tv)))

    def bal(self, ledger, p):
        return self.q(ledger, 'icrc1_balance_of', (Account, acct(p)))

    def submit(self, who_, cid, m, *tv):
        hook = POOLS_HOOK and cid == getattr(self, 'x', None) and POOLS_HOOK.wants(m)
        if hook: POOLS_HOOK.before(self, who_, m, tv)
        body = {"sender": base64.b64encode(who_.bytes).decode(), "effective_principal": "None",
                "canister_id": base64.b64encode(cid.bytes).decode(), "method": m, "payload": base64.b64encode(enc(*tv)).decode()}
        msg = self.p._get_ok(self.p._instance_post("update/submit_ingress_message", body))
        if hook: POOLS_HOOK.submitted(self, msg, who_, m, tv)
        return msg

    def status(self, msg):
        r = self.p._ingress_status(msg)
        if not r: return None
        try: out = dec(self.p._get_ok_data(r))
        except ValueError as e: out = {'reject': str(e)}
        if POOLS_HOOK: POOLS_HOOK.answered(self, msg, out)
        return out

    def run(self, rounds=1):
        for _ in range(rounds): self.p.tick()

    # cancel exits (docs/TESTS.md): a cancel of an order in an open round takes effect at that round's clear
    def step_until_out_of_rounds(self, rids, limit=80):
        """moves the clock to the due time of the rounds the given rows still sit in, and runs rounds, until none is in
        a round; then the sweeper settles (pulls and legs)"""
        for _ in range(limit):
            pids = set()
            for rid in rids:
                row = self.q(self.x, 'getRow', (Nat, rid))
                if row and row[0]['stage'].startswith('in round'): pids.add(int(row[0]['stage'].split()[-1]))
            if not pids: break
            dues = [rd['dueAt'] for pid in pids for rd in self.q(self.x, 'getRound', (Nat, pid))]
            if dues and min(dues) >= self.now(): self.p.set_time(min(dues) + 10 ** 9)
            self.run(3)
        else:
            raise AssertionError(f'rows {rids}: still in a round {limit} steps after their cancel')
        self.settle(hold=True)

    def cancel_through_clear(self, user, rid, already=False, limit=80):
        """cancelOrder (unless already sent), then the round's clear: returns the cancel's reply"""
        r = {'ok': None} if already else self.call(user, self.x, 'cancelOrder', (Nat, rid))
        if already or 'ok' in r: self.step_until_out_of_rounds([rid], limit)
        return r

    def cancel_many_through_clear(self, pairs, limit=80):
        """every (user, row) cancelled first, then the clears they wait for: {row: reply}"""
        replies = {rid: self.call(u, self.x, 'cancelOrder', (Nat, rid)) for u, rid in pairs}
        self.step_until_out_of_rounds([rid for rid, r in replies.items() if 'ok' in r], limit)
        return replies

    # exchange helpers
    def swap(self, u, tin, amt, route, tout, min_out=0, limit=None, deadline=None):
        return self.call(u, self.x, 'swap', (SwapArgs, self.swap_args(u, tin, amt, route, tout, min_out, limit, deadline)))

    def swap_args(self, u, tin, amt, route, tout, min_out=0, limit=None, deadline=None):
        return {'tokenIn': tin.to_str(), 'amountIn': amt, 'route': route, 'tokenOut': tout.to_str(), 'minOut': min_out,
                'sqrtPriceLimitX96': [] if limit is None else [limit], 'deadlineSec': [] if deadline is None else [deadline], 'to': [], 'fromSubaccount': []}

    def open_pool(self, u, fee, price, lower, upper, a0, a1, min_liq=0):
        t0, t1 = self.ledgers[0], self.ledgers[1]
        return self.call(u, self.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': t0.to_str(), 'tokenB': t1.to_str(), 'fee': fee, 'sqrtPriceX96': price}],
                                                                  'lower': lower, 'upper': upper, 'amount0': a0, 'amount1': a1, 'minLiquidity': min_liq,
                                                                  'deadlineSec': [], 'fromSubaccount': []}))

    def add(self, u, pool, lower, upper, a0, a1, min_liq=0):
        return self.call(u, self.x, 'addLiquidity', (AddArgs, {'pool': [pool], 'open': [], 'lower': lower, 'upper': upper, 'amount0': a0, 'amount1': a1,
                                                                 'minLiquidity': min_liq, 'deadlineSec': [], 'fromSubaccount': []}))

    def remove(self, u, pos, liq=None):
        return self.call(u, self.x, 'removeLiquidity', (Nat, pos), (Opt(Nat), [] if liq is None else [liq]), (Opt(Account), []))

    def collect(self, u, pos):
        return self.call(u, self.x, 'collectFees', (Nat, pos), (Opt(Account), []))

    def pool(self, pid):
        v = self.q(self.x, 'getPool', (Nat, pid))
        return v[0] if v else None

    def position(self, pid):
        v = self.q(self.x, 'getPosition', (Nat, pid))
        return v[0] if v else None

    def state_section(self, k, take=200, cid=None):
        """one section of stateTextPage, every page in order (docs: Exchange.mo stateTextPage)"""
        cid = cid or self.x
        out, after = [], []
        while True:
            r = self.q(cid, 'stateTextPage', (Nat, k), (Opt(Nat), after), (Nat, take))
            out.append(r['text'])
            if not r['next']: return ''.join(out)
            after = [r['next'][0]]

    def state_text(self, take=200, cid=None):
        """the whole-state text: stateTextPage's sections 0 to 5 in order; stateText on a build without the pages"""
        cid = cid or self.x
        try:
            t, used = ''.join(self.state_section(k, take, cid) for k in range(6)), 'stateTextPage'
        except Exception as ex:
            if 'stateTextPage' not in str(ex) and 'no query method' not in str(ex) and 'has no' not in str(ex): raise
            t, used = self.q(cid, 'stateText'), 'stateText'
        if getattr(self, '_state_read', None) != used:
            self._state_read = used; print(f'  state read: {used}', flush=True)
        return t

    def state_hash(self):
        return hashlib.sha256(self.state_text().encode()).hexdigest()

    def books_check(self):
        """Per token: ledger balance of the exchange == reserves + escrow + owed (exact)."""
        out = {}
        for b in self.q(self.x, 'books'):
            tok = b['token'].to_str() if hasattr(b['token'], 'to_str') else str(b['token'])
            led = self.q(Principal.from_str(tok), 'icrc1_balance_of', (Account, acct(self.x)))
            out[tok] = (led, b['total'], b['reserves'], b['escrow'], b['owed'])
        return out

    def books_ok(self):
        c = self.books_check()
        # a test ledger that holds a balance for the exchange in a token its books do not list is not equal (an
        # exchange whose state was reset lists nothing while the ledgers still hold the users' funds)
        for led in getattr(self, 'ledgers', []):
            if led.to_str() not in c and self.q(led, 'icrc1_balance_of', (Account, acct(self.x))) > 0: return False
        return all(v[0] == v[1] for v in c.values())

    # settings: set by governance, active after the delay (the real path, time advanced on PocketIC)
    def doors(self):
        """True when the module installed now governs through the dao_* doors only (the direct
        governance methods are gone). Builds before the doors are not driven by these harnesses."""
        return b'dao_list_token' in open(getattr(self, 'xw_now', self.xw), 'rb').read()

    def list_token(self, ledger, min_position=0, delist=False):
        """governance lists (or delists) a token; asserts that it took"""
        lstr = ledger.to_str() if hasattr(ledger, 'to_str') else ledger
        if self.doors():
            self.call(GOV, self.x, 'dao_list_token', (ListArg, {'ledger': lstr, 'minPosition': min_position, 'delist': delist}))
            t = [x for x in self.q(self.x, 'listTokens') if x['ledger'].to_str() == lstr]
            assert t and t[0]['delisted'] == delist and (delist or t[0]['minPosition'] == min_position), (lstr, t)
            return {'ok': None}
        r = self.call(GOV, self.x, 'delistToken' if delist else 'listToken', *([(Prin, lstr)] if delist else [(Prin, lstr), (Nat, min_position)]))
        assert 'ok' in r, r
        return r

    def schedule_settings(self, **changes):
        """governance schedules a settings change through dao_fee_settings (money) and dao_settings (trading), split
        as src/Settings.mo's hasMoney and hasTrading split it. Returns the time it takes effect."""
        money = {k: v for k, v in changes.items() if k in MONEY_SETTINGS}
        trading = {k: v for k, v in changes.items() if k not in MONEY_SETTINGS}
        for door, part in (('dao_fee_settings', money), ('dao_settings', trading)):
            if part: self.call(GOV, self.x, door, change_arg(part))
        pend = self.q(self.x, 'getPendingSettings')
        assert pend, f'nothing pending after {sorted(changes)}'
        return pend[0]['at']

    def set_settings(self, **changes):
        if self.doors():
            at = self.schedule_settings(**changes)
            self.p.set_time(max(self.now(), at) + 10 ** 9)
            self.run(2)
            assert self.call(GOV, self.x, 'activateSettings') is True or self.q(self.x, 'getPendingSettings') == []
            return self.q(self.x, 'getSettings')
        raise AssertionError('this harness drives modules governed through the dao_* doors')

    def now(self):
        return self.p.get_time()['nanos_since_epoch']

    def blocks(self, ledger):
        n = self.q(ledger, 'icrc3_get_blocks_q', (GetBlocks, [{'start': 0, 'length': 0}]))['log_length']
        out = []
        for s0 in range(0, n, 1000):
            out += self.q(ledger, 'icrc3_get_blocks_q', (GetBlocks, [{'start': s0, 'length': min(1000, n - s0)}]))['blocks']
        return out

    # management calls on the exchange, sent as ingress so the test can advance time while they wait
    def mgmt_submit(self, method, cid):
        arg = encode([{'type': Rec({'canister_id': Prin}), 'value': {'canister_id': cid.to_str()}}])
        body = {"sender": base64.b64encode(Principal.anonymous().bytes).decode(),
                "effective_principal": {"CanisterId": base64.b64encode(cid.bytes).decode()},
                "canister_id": base64.b64encode(Principal.management_canister().bytes).decode(), "method": method,
                "payload": base64.b64encode(arg).decode()}
        return self.p._get_ok(self.p._instance_post("update/submit_ingress_message", body))

    def announce_upgrade(self, installed, settle=False):
        """the notice before an upgrade, when the module installed now requires one (dao_announce_upgrade with the
        SHA-256 of the bytes install_code will receive), and the clock moved past the second its window opens"""
        if b'dao_announce_upgrade' not in open(getattr(self, 'xw_now', self.xw), 'rb').read(): return
        n = self.q(self.x, 'getUpgradeNotice')['notice']
        if n and bytes(n[0]['moduleHash']) == hashlib.sha256(installed).digest() and n[0]['opensAt'] * 10 ** 9 <= self.now(): return
        self.call(GOV, self.x, 'dao_announce_upgrade', (UpgradeArg, {'moduleHash': hashlib.sha256(installed).digest(), 'reason': 'test world upgrade'}))
        n = self.q(self.x, 'getUpgradeNotice')['notice'][0]
        wait = n['opensAt'] * 10 ** 9 - self.now()
        if wait > 0: self.p.advance_time(wait + 10 ** 9)
        self.run(2)
        if settle and wait > 0:
            # The IC charges a canister for its memory in arrears, at intervals: the charge for the whole window lands
            # a little after the clock moves (about 125 s on PocketIC, several billion cycles for a week). Suites that
            # measure a step's cost from the cycles balance would count it as that step's. Step the clock until it
            # has landed (a drop of at least 1B cycles), at most 600 s, before any case builds state.
            b = self.p.get_cycles_balance(self.x)
            for _ in range(120):
                self.p.advance_time(5 * 10 ** 9); self.run(1)
                nb = self.p.get_cycles_balance(self.x)
                if b - nb >= 10 ** 9: break
                b = nb

    def stop_upgrade_start(self, wasm=None, max_rounds=400):
        """the notice (announce_upgrade, while the canister runs), stop (waits for in-flight calls; bounded waits
        time out), upgrade keeping memory, start. Returns the rounds it took to stop."""
        target = wasm or os.environ.get('XC_UPGRADE_WASM') or self.xw
        self.announce_upgrade(self.pic.as_installed(open(target, 'rb').read()))
        m = self.mgmt_submit('stop_canister', self.x)
        k = 0
        while self.status(m) is None and k < max_rounds:
            self.p.advance_time(2 * 10 ** 9); self.run(1); k += 1
        st = self.status(m)
        assert st is not None, 'canister did not stop'
        assert not (isinstance(st, dict) and 'reject' in st), f'stop refused: {st}'
        # XC_UPGRADE_WASM: the module an upgrade of the build under test goes to, when that build carries a one-way
        # migration (it upgrades only from older builds): release/build.sh's exchange-steady.wasm
        self.pic.upgrade(self.x, target, self.install_arg(), announced=True)
        self.xw_now = wasm or os.environ.get('XC_UPGRADE_WASM') or self.xw
        m2 = self.mgmt_submit('start_canister', self.x)
        for _ in range(20):
            if self.status(m2) is not None: break
            self.run(1)
        st = self.status(m2)
        assert st is not None and not (isinstance(st, dict) and 'reject' in st), f'start not done: {st}'
        return k

    def settle(self, rounds=60, hold=None):
        """Run the sweeper until nothing is open (or rounds run out); with rounds, also let open rounds clear.
        Under carry (GATE6_CARRY=1) a cleared round's carried rests open the next round at once, so waiting for no
        open round would clear round after round: there it waits for pulls and legs only, and never moves the clock
        to an open round's due time, so each round clears only at the harness's own step (docs/TESTS.md, 1c lines)."""
        if hold is None: hold = os.environ.get('GATE6_CARRY') == '1'
        for _ in range(rounds):
            w = self.q(self.x, 'openWork')
            if hold:
                if w['pulls'] == 0 and w['legs'] == 0: return True
                dues = [r['dueAt'] for p in self.q(self.x, 'listPools') for r in self.q(self.x, 'getRound', (Nat, p['id']))] if self.has_rounds else []
                step = 6 * 10 ** 9
                if dues: step = min(step, min(dues) - self.now() - 10 ** 9)
                if step <= 0: self.run(3); continue
                self.p.advance_time(step); self.run(3)
                continue
            busy = self.has_rounds and any(self.q(self.x, 'getRound', (Nat, p['id'])) for p in self.q(self.x, 'listPools'))
            if w['pulls'] == 0 and w['legs'] == 0 and not busy: return True
            self.p.advance_time(self.settle_step(busy)); self.run(3)
        return False

    def settle_step(self, busy):
        """6 s, or, on a module with the sweep's schedule (costMeter) and no round open, the time to its next try of a
        pull or payout when that is later: an item that kept failing waits its back-off, and time passes until then."""
        step = 6 * 10 ** 9
        if busy or b'costMeter' not in open(getattr(self, 'xw_now', self.xw), 'rb').read(): return step
        nt = self.q(self.x, 'costMeter')['nextTry']
        if nt and int(nt[0]) - self.now() > step: return int(nt[0]) - self.now() + 10 ** 9
        return step

    def built_with(self, name):
        """whether the exchange module running now carries a method of this name"""
        return name.encode() in open(getattr(self, 'xw_now', self.xw), 'rb').read()

    def large_orders(self, entry_bps, old_bps, max_rounds=None):
        """Sets what makes an order large: roundEntryBps (a share of the first pool's reserve) on a build with the
        two-round rule, the retired largeOrderBps (a price move) on one before it. max_rounds, when given, is set with it."""
        if self.built_with('getRoundSettings'):
            ch = {'roundEntryBps': entry_bps}
            if max_rounds is not None: ch['maxRounds'] = max_rounds
            return self.set_settings(**ch)
        return self.set_settings(largeOrderBps=old_bps)

    def instant_lane(self):
        """Large-order line at its ceiling, so the swaps under test stay instant (gate 4). No-op without rounds."""
        if self.has_rounds: self.large_orders(9000, 1000)


def pl_open(w):
    """openWork's open pulls and legs. The reply may carry more fields (searching, from the resuming block search),
    which these comparisons leave aside."""
    return (w['pulls'], w['legs'])


def pos_id(receipt):
    m = re.search(r'position (\d+)', receipt['result'])
    return int(m.group(1)) if m else None


if os.environ.get('XC_POOLS_CHECK'):
    import pools_check
    POOLS_HOOK = pools_check.Checker(os.environ['XC_POOLS_CHECK'])
