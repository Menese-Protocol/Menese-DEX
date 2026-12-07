"""Launch helpers (gate 7, gate 9 mid-curve): typed calls, settings with the launch
fields, and the second implementation's pieces that are not the curve itself (curveref.py): the opening
round's removal rule and the graduation pool (full range, liquidity, unused units)."""
import base64, hashlib, os, re
from xc import *
import xc
import v3ref as V
import curveref as CR

for n in re.findall(r'([A-Za-z_][A-Za-z0-9_]*)\s*:', open(os.path.join(ROOT, '.build', 'exchange.did')).read()):
    xc.NAMES[f'_{idl_hash(n)}'] = n
for n in ('module_hash', 'settings', 'controllers', 'out', 'used', 'back', 'fee', 'graduates', 'gross'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

ME_WASM = os.path.join(ROOT, '.build', 'icrc_me.wasm')
MGMT = Principal.management_canister()

LaunchArgs = Rec({'name': Text, 'symbol': Text, 'tokenFee': Nat, 'fromSubaccount': Opt(Blob)})
BuyArgs = Rec({'launch': Nat, 'amountIn': Nat, 'minOut': Nat, 'deadlineSec': Opt(Nat), 'to': Opt(Account), 'fromSubaccount': Opt(Blob)})
SellArgs = Rec({'launch': Nat, 'amount': Nat, 'minOut': Nat, 'deadlineSec': Opt(Nat), 'to': Opt(Account), 'fromSubaccount': Opt(Blob)})
SettingsF = Rec({'daoFeeDen': Nat, 'feeTiers': Vec(Nat), 'tickCap': Nat, 'largeOrderBps': Nat, 'instantCapBps': Nat, 'roundSec': Nat,
                 'settingsDelaySec': Nat, 'callTimeoutSec': Nat, 'maxInFlightPerToken': Nat, 'maxPositionsPerOwner': Nat,
                 'maxOrdersPerRound': Nat, 'defaultDeadlineSec': Nat, 'claimAutoRetries': Nat, 'curveFeeBps': Nat, 'hubs': Vec(Prin),
                 'launchQuote': Prin, 'graduationTarget': Nat, 'launchSupply': Nat, 'openingSec': Nat, 'openingMaxBps': Nat,
                 'creatorMaxBuyBps': Nat, 'creatorFeeBps': Nat, 'launchPoolFee': Nat, 'launchFee': Nat, 'launchCycles': Nat,
                 'launchController': Opt(Prin)})
StatusArg = Rec({'canister_id': Prin})


def pstr(p): return p.to_str() if hasattr(p, 'to_str') else str(p)


class LEnv(Env):
    """Env with one quote ledger (a FaultLedger) and the ICRC-ME wasm set as the launch ledger."""

    def __init__(self, users, **settings):
        super().__init__(1, users)
        self.quote = self.ledgers[0]
        self.set_settings_f(launchQuote=self.quote.to_str(), **settings)
        w = open(ME_WASM, 'rb').read()
        self.me_sha = hashlib.sha256(w).digest()
        self.set_launch_wasm(w)

    def set_launch_wasm(self, w):
        """governance puts module w in use as the launch ledger: through dao_launch_wasm and the piece upload when the
        build has the doors, else through setLaunchWasm, as earlier builds had it"""
        sha = hashlib.sha256(w).digest()
        if not self.doors():
            r = self.call(GOV, self.x, 'setLaunchWasm', (Blob, list(w)), (Blob, list(sha)))
            assert 'ok' in r, r
            return
        import launchwasm as LW
        self.call(GOV, self.x, 'dao_launch_wasm', LW.arg_of(self, w))
        for r in LW.upload(self, GOV, w): assert 'ok' in r, r
        for _ in range(30):
            h = self.q(self.x, 'getLaunchWasmHash')
            if h and bytes(h[0]) == sha: return
            self.p.advance_time(6 * 10 ** 9); self.run(3)
        raise AssertionError(f'launch module not in use after its upload: {self.q(self.x, "getLaunchWasmHash")}')

    def set_settings_f(self, **changes):
        if self.doors():
            s = self.set_settings(**changes)
            for k, v in changes.items():
                got = s[k]
                got = pstr(got) if hasattr(got, 'to_str') else got
                assert got == v or (isinstance(v, list) and [pstr(x) for x in got] == v), (k, got, v)
            return s
        raise AssertionError('this harness drives modules governed through the dao_* doors')
        s = self.q(self.x, 'getSettings')
        for k, v in changes.items():
            got = s[k]
            got = pstr(got) if hasattr(got, 'to_str') else got
            assert got == v or (isinstance(v, list) and [pstr(x) for x in got] == v), (k, got, v)
        return s

    def launch(self, u, name, symbol, fee):
        return self.call(u, self.x, 'launch', (LaunchArgs, {'name': name, 'symbol': symbol, 'tokenFee': fee, 'fromSubaccount': []}))

    def view(self, lid):
        v = self.q(self.x, 'getLaunch', (Nat, lid))
        return v[0] if v else None

    BUILDING = ('paying', 'creating', 'installing', 'verifying', 'handing')

    def built(self, lid, limit_s=300):
        """the launch's view once the sweep has built its ledger (launch() returns while it is built,
        §1): the clock moves 2 s and three rounds run until the stage leaves the build, at most limit_s seconds"""
        for _ in range(limit_s // 2):
            v = self.view(lid)
            if v is None or v['stage'] not in self.BUILDING: return v
            self.p.advance_time(2 * 10 ** 9); self.run(3)
        raise AssertionError(f'launch {lid} still being built after {limit_s} s: {self.view(lid)}')

    def buy(self, u, lid, gross, min_out=0, deadline=None):
        return self.call(u, self.x, 'launchBuy', (BuyArgs, {'launch': lid, 'amountIn': gross, 'minOut': min_out,
                                                           'deadlineSec': [] if deadline is None else [deadline], 'to': [], 'fromSubaccount': []}))

    def sell(self, u, lid, n, min_out=0):
        return self.call(u, self.x, 'launchSell', (SellArgs, {'launch': lid, 'amount': n, 'minOut': min_out, 'deadlineSec': [], 'to': [], 'fromSubaccount': []}))

    def approve(self, u, ledger):
        return self.call(u, ledger, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(self.x), 'amount': BIG, 'expected_allowance': [],
                                                                    'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))

    def row(self, rid):
        v = self.q(self.x, 'getRow', (Nat, rid))
        return v[0] if v else None

    def mgmt_as(self, sender, method, cid):
        """A management call sent as `sender` (PocketIC); returns (ok, reply or error text)."""
        try:
            self.p.set_sender(sender)
            eff = {"CanisterId": base64.b64encode(cid.bytes).decode()}
            raw = self.p.update_call_with_effective_principal(None, eff, method, encode([{'type': StatusArg, 'value': {'canister_id': cid.to_str()}}]))
            return True, raw
        except Exception as ex:
            return False, str(ex)[:200]

    def status_of(self, sender, cid):
        ok, raw = self.mgmt_as(sender, 'canister_status', cid)
        if not ok: return None
        d = decode(bytes(raw))[0]['value']
        d = named(d)
        ctl = [pstr(x) for x in d['settings']['controllers']]
        mh = d['module_hash']
        return {'controllers': ctl, 'module_hash': bytes(mh[0]) if mh else None}


def legs_by(receipt_or_row, why):
    return sum(l['amount'] for l in receipt_or_row['legs'] if l['why'] == why)


# ── second implementation pieces ─────────────────────────────────────────────

def opening_with_removal(curve_state, orders):
    """orders: list of (row id, gross, minOut) in arrival order. Returns (fills {row: (tokens, fee)}, left [row ids], plan).
    Rule: an order whose fill is 0 or below its minimum leaves, newest first, and the round is solved again."""
    live = list(orders)
    while True:
        c = CR.Curve(curve_state.Q0, curve_state.T0, curve_state.S, curve_state.fee_bps)
        c.q, c.t, c.sold = curve_state.q, curve_state.t, curve_state.sold
        c.priced_out = curve_state.priced_out
        fills, B, X = c.opening([(i, g) for i, g, _ in live])
        bad = [k for k, (i, g, m) in enumerate(live) if fills[i][0] == 0 or fills[i][0] < m]
        if not bad:
            return fills, [o[0] for o in orders if o[0] not in fills], (B, X), c
        live.pop(bad[-1])


def trunc_div(a, b):
    return -((-a) // b) if (a < 0) != (b < 0) else a // b


def side_position(sp, launch_is_token0, n, spacing):
    """The second locked position: n launch tokens wholly on the launch token's side of the
    price sp, from the next tick boundary past the price to the end of the full range; None when n is 0 or no
    liquidity fits. 'unused' is what the position leaves of n."""
    if n == 0: return None
    tick = V.getTickAtSqrtRatio(sp)
    if launch_is_token0: lo, hi = (tick // spacing + 1) * spacing, trunc_div(V.MAX_TICK, spacing) * spacing
    else: lo, hi = trunc_div(V.MIN_TICK, spacing) * spacing, (tick // spacing) * spacing
    sl, su = V.getSqrtRatioAtTick(lo), V.getSqrtRatioAtTick(hi)
    if launch_is_token0:
        liq = (n * ((sl * su) // V.Q96)) // (su - sl)
        amt = lambda l: V.getAmount0Delta(sl, su, l, True)
    else:
        liq = (n * V.Q96) // (su - sl)
        amt = lambda l: V.getAmount1Delta(sl, su, l, True)
    liq = min(liq, (1 << 127) - 1)
    tries = 0
    while liq > 0 and tries < 8:
        if amt(liq) <= n: break
        liq -= 1; tries += 1
    if liq == 0: return {'liquidity': 0, 'unused': n}
    return {'lower': lo, 'upper': hi, 'liquidity': liq, 'used': amt(liq), 'unused': n - amt(liq)}


def graduation_pool(R, L, quote_is_token0, spacing):
    """Full-range position: price, ticks, liquidity (periphery rule with the step-down fit), unused units."""
    a0, a1 = (R, L) if quote_is_token0 else (L, R)
    sp = CR.isqrt((a1 << 192) // a0)
    lower = trunc_div(V.MIN_TICK, spacing) * spacing
    upper = trunc_div(V.MAX_TICK, spacing) * spacing
    sl, su = V.getSqrtRatioAtTick(lower), V.getSqrtRatioAtTick(upper)
    l0 = (a0 * ((sp * su) // V.Q96)) // (su - sp)
    l1 = (a1 * V.Q96) // (sp - sl)
    liq = min(l0, l1, (1 << 127) - 1)

    def amounts(l):
        return V.getAmount0Delta(sp, su, l, True), V.getAmount1Delta(sl, sp, l, True)
    tries = 0
    while liq > 0 and tries < 8:
        n0, n1 = amounts(liq)
        if n0 <= a0 and n1 <= a1: break
        liq -= 1; tries += 1
    n0, n1 = amounts(liq)
    return {'sqrtPriceX96': sp, 'lower': lower, 'upper': upper, 'liquidity': liq, 'used0': n0, 'used1': n1, 'a0': a0, 'a1': a1}
