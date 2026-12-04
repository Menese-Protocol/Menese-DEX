"""Gate 7: bonding-curve launch (pass line in docs/TESTS.md).

Proof 1 (exchange and ledgers) and proof 2 (curveref.py + launchx.py)
are checked side by side on every request of 20 seeded launches on one exchange.
usage: gate7.py <run_dir> [launches] [seed]"""
import json, os, random, sys, time
from launchx import *
import curveref as CR

E = 10 ** 8
TARGET, SUPPLY, OPEN_SEC = 10_000_000_000, 10 ** 17, 10
FAILS = []


def fail(lid, what):
    FAILS.append({'launch': lid, 'what': what[:400]})
    print(f'  FAIL launch {lid}: {what[:300]}', flush=True)


def is_err(r, needle=None):
    return isinstance(r, dict) and 'err' in r and (needle is None or needle in r['err'])


def model_of(v):
    m = CR.Curve(v['q0'], v['t0'], v['s'], v['feeBps'])
    m.q, m.t, m.sold = v['q'], v['t'], v['sold']
    m.priced_out = v['pricedOut']
    return m


def same_state(e, lid, m, where):
    v = e.view(lid)
    if (v['q'], v['t'], v['sold']) != (m.q, m.t, m.sold):
        fail(lid, f'{where}: curve state exchange {(v["q"], v["t"], v["sold"])} second implementation {(m.q, m.t, m.sold)}')
    if v['q'] < v['q0']: fail(lid, f'{where}: real quote reserve below zero')
    if not e.books_ok(): fail(lid, f'{where}: books differ from ledger balances {e.books_check()}')
    return v


def factory_checks(e, lid, creator, fee, target=None):
    # launch() builds nothing; the sweep builds the ledger on its next passes (N-2)
    for _ in range(30):
        if e.view(lid)['stage'] not in ('paying', 'creating', 'installing', 'verifying', 'handing over'): break
        e.p.advance_time(5 * 10 ** 9); e.run(2)
    v = e.view(lid)
    if v['stage'] != 'opening round': return fail(lid, f'launch stage {v["stage"]}')
    led = v['ledger'][0]
    e.launch_ledgers[led] = fee   # blockcheck.py reads this ledger too
    N = v['supply']
    if N != SUPPLY or v['s'] + v['poolTokens'] != N: fail(lid, f'supply {N} S+L {v["s"] + v["poolTokens"]}')
    q0, t0, s = CR.params(TARGET if target is None else target, SUPPLY)
    if (v['q0'], v['t0'], v['s']) != (q0, t0, s): fail(lid, f'params {(v["q0"], v["t0"], v["s"])} expected {(q0, t0, s)}')
    tot = e.q(led, 'icrc1_total_supply'); held = e.bal(led, e.x)
    if tot != N or held != N: fail(lid, f'ledger supply {tot} held by the exchange {held}')
    mint = e.q(led, 'icrc1_minting_account')
    if not mint or pstr(mint[0]['owner']) != 'aaaaa-aa': fail(lid, f'minting account {mint}')
    if pstr(e.q(led, 'getAdmin')) != GOV.to_str(): fail(lid, 'ICRC-ME admin is not the launch controller')
    if e.q(led, 'icrc1_fee') != fee or e.q(led, 'icrc1_decimals') != 8: fail(lid, 'fee or decimals')
    st = e.status_of(GOV, led)
    if st is None or st['controllers'] != [GOV.to_str()] or st['module_hash'] != e.me_sha:
        fail(lid, f'controllers or module hash: {st}')
    if e.status_of(creator, led) is not None: fail(lid, 'the creator can read the ledger status as a controller')
    ok, _ = e.mgmt_as(creator, 'stop_canister', led)
    if ok: fail(lid, 'the creator stopped the ledger')
    # mint attempts: as the minting account's owner (the management canister id) and as governance
    tries = []
    for sender in (MGMT, GOV, creator):
        try:
            r = e.call(sender, led, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(who(999)), 'amount': E,
                                                                  'fee': [], 'memo': [], 'created_at_time': []}))
            tries.append(str(r)[:80])
        except Exception as ex:
            tries.append('rejected: ' + str(ex)[:60])
    if e.q(led, 'icrc1_total_supply') != N or e.bal(led, who(999)) != 0: fail(lid, f'a mint went through: {tries}')
    return led, tries


def run_launch(e, users, lid_hint, rng, out):
    creator = users[lid_hint % len(users)]
    others = [u for u in users if u != creator]
    fee = rng.choice([1, 10_000, 1_000_000])
    r = e.launch(creator, f'Launch {lid_hint}', f'LX{lid_hint}', fee)
    if 'ok' not in r: return fail(-1, f'launch refused: {r}')
    lid = r['ok']['id']
    rec = {'launch': lid, 'fee': fee, 'ops': 0, 'graduated': False}
    out.append(rec)
    res = factory_checks(e, lid, creator, fee)
    if res is None: return
    led, mint_tries = res
    rec['mint_attempts'] = mint_tries
    v = e.view(lid)
    m = model_of(v)
    cap_net, ccap = v['openingCapNet'], v['creatorCapNet']
    X = v['s'] * 5000 // 10_000; Xc = v['s'] * 300 // 10_000
    if cap_net != v['q0'] * X // (v['t0'] - X) or ccap != Xc * v['q0'] // v['t0']: fail(lid, 'opening caps')

    # ── opening round ──
    orders, opening_net, creator_net = [], 0, 0
    cg = rng.randint(10 ** 7, 7 * 10 ** 7)
    plan = [(creator, cg, 0)] + [(rng.choice(others), rng.randint(2 * 10 ** 7, 25 * 10 ** 7), 0) for _ in range(rng.randint(1, 14))]
    plan.insert(rng.randint(1, len(plan)), (rng.choice(others), 5 * 10 ** 7, 10 ** 30))  # a minimum no fill meets
    for u, g, mo in plan:
        net = g - m.fee(g)
        expect_ok = opening_net + net <= cap_net and (u != creator or creator_net + net <= ccap)
        r = e.buy(u, lid, g, mo)
        got_ok = 'ok' in r and r['ok']['stage'].startswith('in the opening round')
        if got_ok != expect_ok: fail(lid, f'opening entry: expected {"in" if expect_ok else "refused"}, got {str(r)[:160]}')
        if got_ok:
            orders.append((r['ok']['row'], g, mo)); opening_net += net
            if u == creator: creator_net += net
    r = e.buy(creator, lid, ccap * 2, 0)
    if not (is_err(r, "creator's cap") or is_err(r, 'opening round full')): fail(lid, f'creator above the cap not refused: {r}')
    if e.view(lid)['openingNet'] != opening_net: fail(lid, 'opening net')
    e.p.advance_time((OPEN_SEC + 1) * 10 ** 9); e.run(4)
    v = e.view(lid)
    if v['stage'] != 'live': fail(lid, f'opening did not clear: {v["stage"]}')
    fills, left, (B, Xo), m2 = opening_with_removal(m, orders)
    rates = set()
    for rid, g, mo in orders:
        row = e.row(rid)
        if rid in left:
            if not row['stage'].startswith('refused') or legs_by(row, 'refund') != g: fail(lid, f'left order {rid}: {row["stage"]}')
        else:
            got = legs_by(row, 'tokens bought')
            if got != fills[rid][0]: fail(lid, f'opening fill {rid}: exchange {got} second implementation {fills[rid][0]}')
            rates.add(row['result'].split(' at ')[-1])
    if len(rates) > 1: fail(lid, f'opening rows at different rates: {rates}')
    if rates and rates != {m2.rate}: fail(lid, f'opening rate {rates} second implementation {m2.rate}')
    m = m2
    same_state(e, lid, m, 'after the opening round')
    if e.view(lid)['pricedOut'] != m.priced_out: fail(lid, f'priced out: exchange {e.view(lid)["pricedOut"]} second implementation {m.priced_out}')
    rec['opening'] = {'orders': len(orders), 'left': len(left), 'B': B, 'X': Xo}
    r = e.buy(creator, lid, 10 ** 7, 0)
    if not is_err(r, 'creator buys only'): fail(lid, f'creator buy outside the opening round not refused: {r}')

    # ── live: random buys and sells, round trips, sometimes a buy that crosses graduation ──
    approved = set()
    scale = rng.choice([(10 ** 7, 3 * 10 ** 8), (2 * 10 ** 8, 2 * 10 ** 9)])
    n_ops = rng.randint(30, 120)
    cross_at = rng.randint(5, n_ops - 1) if rng.random() < 0.5 else None
    trips = 0
    for i in range(n_ops):
        u = rng.choice(others)
        kind = 'cross' if i == cross_at else rng.choice(['buy', 'buy', 'sell', 'trip'])
        if kind == 'trip' and trips >= 3: kind = 'buy'
        if kind in ('buy', 'cross', 'trip'):
            g = 3 * TARGET if kind == 'cross' else rng.randint(*scale)
            b0 = e.bal(led, u)
            exp = CR.Curve(m.Q0, m.T0, m.S, m.fee_bps); exp.q, exp.t, exp.sold, exp.priced_out = m.q, m.t, m.sold, m.priced_out
            want = exp.buy(g)
            r = e.buy(u, lid, g, 0)
            if 'ok' not in r: fail(lid, f'op {i} buy refused: {r}'); continue
            row = r['ok']
            got, back = legs_by(row, 'tokens bought'), legs_by(row, 'unused input')
            if (got, back) != (want[0], want[2]): fail(lid, f'op {i} buy {g}: exchange out {got} back {back}; second implementation {want[0]} {want[2]}')
            m = exp
            rec['ops'] += 1
            if want[4]:
                vv = e.view(lid)   # same commit: graduated already, no timer in between
                if vv['stage'] != 'graduated': fail(lid, f'op {i}: crossing buy did not graduate in its commit ({vv["stage"]})')
                rec['graduated'] = True
                return graduation_checks(e, lid, led, creator, users, m, rec)
            same_state(e, lid, m, f'op {i} buy')
            if kind == 'trip':
                e.settle()
                if u not in approved: e.approve(u, led); approved.add(u)
                # what arrived, within what the person can pay for: the ledger also takes its fee from the
                # seller on the exchange's transfer_from, so one fee stays behind (as in the sell branch)
                n = min(got, e.bal(led, u) - fee)
                exp2 = CR.Curve(m.Q0, m.T0, m.S, m.fee_bps); exp2.q, exp2.t, exp2.sold, exp2.priced_out = m.q, m.t, m.sold, m.priced_out
                want2 = exp2.sell(n)
                r2 = e.sell(u, lid, n)
                if 'ok' not in r2: fail(lid, f'op {i} round trip sell refused: {r2}'); continue
                proceeds = legs_by(r2['ok'], 'sale proceeds')
                if proceeds != want2[0]: fail(lid, f'op {i} sell {n}: exchange {proceeds} second implementation {want2[0]}')
                if proceeds > g: fail(lid, f'op {i}: buy {g} then sell back {proceeds}: a gain')
                m = exp2; trips += 1
                same_state(e, lid, m, f'op {i} round trip')
        else:
            e.settle()
            have = e.bal(led, u)
            if have <= 2 * fee: continue
            if u not in approved:
                e.approve(u, led); approved.add(u); have = e.bal(led, u)
                if have <= fee: continue
            n = rng.randint(1, have - fee)
            exp = CR.Curve(m.Q0, m.T0, m.S, m.fee_bps); exp.q, exp.t, exp.sold, exp.priced_out = m.q, m.t, m.sold, m.priced_out
            want = exp.sell(n)
            r = e.sell(u, lid, n)
            if want[0] == 0:
                if not is_err(r, 'nothing to fill'): fail(lid, f'op {i} zero sale not refused: {r}')
                continue
            if 'ok' not in r: fail(lid, f'op {i} sell refused: {r}'); continue
            got = legs_by(r['ok'], 'sale proceeds')
            if got != want[0]: fail(lid, f'op {i} sell {n}: exchange {got} second implementation {want[0]}')
            m = exp; rec['ops'] += 1
            same_state(e, lid, m, f'op {i} sell')


def attempt(f, *a):
    try: return f(*a)
    except Exception as ex: return {'err': 'rejected by PocketIC: ' + str(ex)[:80]}


def graduation_checks(e, lid, led, creator, users, m, rec):
    v = e.view(lid)
    pid, pos = v['pool'][0], v['position'][0]
    R, L = m.q - m.Q0, m.L
    quote_is_token0 = e.quote.bytes < led.bytes
    _, _, sp = m.graduation(quote_is_token0)
    g = graduation_pool(R, L, quote_is_token0, 200)
    p = e.pool(pid)
    if p['sqrtPriceX96'] != sp or g['sqrtPriceX96'] != sp: fail(lid, f'pool price {p["sqrtPriceX96"]} curve price {sp}')
    if p['liquidity'] != g['liquidity']: fail(lid, f'pool liquidity {p["liquidity"]} second implementation {g["liquidity"]}')
    side = side_position(sp, not quote_is_token0, m.priced_out, 200)
    want = (g['a0'] + (m.priced_out if not quote_is_token0 else 0), g['a1'] + (m.priced_out if quote_is_token0 else 0))
    if (p['reserve0'], p['reserve1']) != want: fail(lid, f'pool reserves {(p["reserve0"], p["reserve1"])} expected {want}')
    sid = v['sidePosition'][0] if v['sidePosition'] else None
    if (side is None or side['liquidity'] == 0) != (sid is None): fail(lid, f'side position {sid} second implementation {side}')
    if sid is not None:
        sps = e.position(sid)
        if not sps or not sps['locked'] or (sps['lower'], sps['upper'], sps['liquidity']) != (side['lower'], side['upper'], side['liquidity']):
            fail(lid, f'side position {sps} second implementation {side}')
    if p['fee'] != 10000: fail(lid, 'pool fee level')
    ps = e.position(pos)
    if not ps or not ps['locked'] or ps['lower'] != g['lower'] or ps['upper'] != g['upper']: fail(lid, f'locked full-range position: {ps}')
    for who_ in (creator, GOV, e.x, users[0]):
        for lp in [pos] + ([sid] if sid is not None else []):
            r = attempt(e.remove, who_, lp)
            if 'ok' in r: fail(lid, f'locked position {lp} removed by {pstr(who_)}')
            rec.setdefault('locked_refusals', []).append(r['err'][:60])
            r = attempt(e.collect, who_, lp)
            if 'ok' in r: fail(lid, f'locked position {lp} fees collected directly by {pstr(who_)}')
    for r in (e.buy(users[1], lid, 10 ** 8, 0), e.sell(users[1], lid, 10 ** 8)):
        if not is_err(r, 'graduated'): fail(lid, f'curve still trades after graduation: {r}')
    if not e.books_ok(): fail(lid, f'books after graduation {e.books_check()}')
    # trade in the pool, then collect the locked position's fees
    trader = users[2]
    for k in range(4):
        tin, tout = (e.quote, led) if k % 2 == 0 else (led, e.quote)
        amt = 10 ** 9 if tin == e.quote else max(1, e.bal(led, trader) // 3)
        if tin == led:   # the approve fee is paid in the launch token: approve once the trader holds some (from swap 0)
            a = e.approve(trader, led)
            if 'Ok' not in a: fail(lid, f'approve on the launch token refused: {a}')
        r = e.swap(trader, tin, amt, [pid], tout)
        if 'ok' not in r: fail(lid, f'pool swap {k} refused: {r}')
        e.settle()
    dao0 = dict((pstr(t), v) for t, v in e.q(e.x, 'daoBookView'))
    r = e.call(users[3], e.x, 'collectLaunchFees', (Nat, lid))
    if 'ok' not in r: fail(lid, f'collectLaunchFees: {r}')
    else:
        import re as _re
        c0, c1, s0, s1 = map(int, _re.findall(r'\d+', r['ok']['result'])[:4])
        if s0 != c0 * 5000 // 10_000 or s1 != c1 * 5000 // 10_000: fail(lid, f'creator share {s0},{s1} of {c0},{c1}')
        if c0 + c1 == 0: fail(lid, 'no fees collected after four swaps')
        dao1 = dict((pstr(t), v) for t, v in e.q(e.x, 'daoBookView'))
        p = e.pool(pid)
        for tok, c, s_ in ((pstr(p['token0']), c0, s0), (pstr(p['token1']), c1, s1)):
            if dao1.get(tok, 0) - dao0.get(tok, 0) != c - s_: fail(lid, f'DAO share of {tok}')
    e.settle()
    if not e.books_ok(): fail(lid, f'books after fee collection {e.books_check()}')
    rec['graduation'] = {'R': R, 'L': L, 'sqrtPriceX96': sp, 'liquidity': g['liquidity'], 'unused': (g['a0'] - g['used0'], g['a1'] - g['used1']),
                         'priced_out': m.priced_out, 'side': side}


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 20261126
    t0 = time.time()
    users = [who(700 + i) for i in range(14)]
    e = LEnv(users, graduationTarget=TARGET, launchSupply=SUPPLY, openingSec=OPEN_SEC, launchFee=E)
    out = []
    for k in range(n):
        before = len(FAILS)
        run_launch(e, users, k, random.Random(seed + k), out)
        last = out[-1] if len(out) > k else {}
        print(f'launch {k}: {"ok" if len(FAILS) == before else "FAIL"}; ops {last.get("ops", 0)}; graduated {last.get("graduated")}', flush=True)
    e.settle(120)
    import blockcheck as BC
    found, _ = BC.reconcile(e)
    for f in found: fail(-1, 'blockcheck: ' + f)
    failing = len({f['launch'] for f in FAILS})
    json.dump({'launches': out, 'fails': FAILS}, open(os.path.join(run_dir, 'gate7.json'), 'w'), indent=1, default=str)
    grads = sum(1 for r in out if r.get('graduated'))
    print(f'RESULT {"PASS" if not FAILS else "FAIL"}: launches {n}; graduated {grads}; failing launches {failing}; findings {len(FAILS)}  ({time.time() - t0:.0f}s)')
