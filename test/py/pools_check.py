"""The pools-page reads' checks (docs/TESTS.md, lines 3-1 and 3-3), run after every update call to
the exchange when XC_POOLS_CHECK names an output dir (xc.Env.call calls before() and after()). Queries only: the gate
under test is not changed by them.

After each call, for the caller, the exchange's own principal, and every owner with an add still pending:
  3-1 proof 1  myPositions(o) paged by 100 to the end == the ids whose getPosition(id).owner is o, among the
               candidates (o's ids in the receipt model and the ids the index returned), in id order, none twice;
  3-1 proof 2  the same list == the receipt model: committed add rows "position N" by o, the graduation positions of
               every graduated launch for the exchange, minus the positions whose remove committed with liquidity null
               or at least the position's liquidity before the call;
  3-3 proof 1  for each of o's positions touched by the call (and those whose add has just committed):
               put = pulls credited on the add row - its "unused deposit" legs;
               back + feesPaid = the sum of the position's "withdrawal" and "fees" legs over its exit rows;
               back = the sum of its burns, each computed with v3ref from the pool's price before the call.
Every 1,000 calls, and when the Env is left (a new Env is seen, or at exit), the same over every owner and every
position seen. Then 3-3 proof 2, from ledger blocks only: the pull and payout amounts read from the blocks that
carry each memo; positions with any leg not paid are counted, not checked.
Findings go to <dir>/pools-check.json, and a POOLS-CHECK line is printed at exit."""
import atexit, json, os, re
import xc as X
import v3ref as R
import blockcheck as BC

FULL_EVERY = 1000


# a row past its commit: 'committed', or 'done' once every leg is paid (Exchange.mo stageText)
COMMITTED = ('committed', 'done')

class EnvState:
    def __init__(self, e):
        self.e = e
        self.model = {}          # owner text -> set of position ids (receipt model)
        self.owner_of = {}       # position id -> owner text
        self.add_row = {}        # position id -> add row id
        self.pending = []        # (add row id, owner text)
        self.exits = {}          # position id -> [exit row id]
        self.burns = {}          # position id -> [b0, b1] (v3ref)
        self.grad = set()        # graduation positions seen
        self.grad_put = {}       # graduation position id -> (put0, put1) from v3ref at the pool's first price, or None
        self.calls = 0
        self.before = None
        self.inflight = {}       # ingress message -> (caller, method, args, before-state)
        self.old = set()         # positions made before the upgrade that added the reads: basis must be null
        self.saved = {}          # row id -> (receipt, pulls) as last read live; a build with retention compacts finished rows


def row_pulls(checker, st, rid):
    """a row's receipt and pulls: read live, saved each time; a compacted row answers from what was saved before its
    compaction (docs/TESTS.md, journal retention); a compacted row never read live is a finding"""
    e = st.e
    r = e.q(e.x, 'getRow', (X.Nat, rid))
    row = r[0] if r else None
    if row is not None and row['stage'] != 'compacted':
        st.saved[rid] = (row, e.q(e.x, 'getPulls', (X.Nat, rid)))
        return st.saved[rid]
    if row is not None and rid in st.saved:
        checker.counts['compacted_read_from_saved'] += 1
        return st.saved[rid]
    if row is not None: checker.find(f'call {st.calls}: row {rid} answers compacted and was never read live')
    return row, []


class Checker:
    def __init__(self, out):
        self.out = out
        os.makedirs(out, exist_ok=True)
        self.findings = []
        self.counts = {'calls': 0, 'owner_checks': 0, 'position_checks': 0, 'full_checks': 0, 'envs': 0,
                       'proof2_positions': 0, 'proof2_skipped_unpaid': 0, 'grad_put_unchecked': 0, 'compacted_read_from_saved': 0}
        self.st = None
        atexit.register(self.at_exit)

    # ── the hook ─────────────────────────────────────────────────────────────
    def wants(self, m):
        return not m.startswith('icrc') and m not in ('setFaults', 'setRandomFaults', 'setGate')

    def env(self, e):
        if self.st is None or self.st.e is not e:
            if self.st is not None: self.leave()
            self.st = EnvState(e); self.counts['envs'] += 1
            self.__dict__.pop('_fx', None)   # row and payout ids belong to one exchange: a new one starts a new index
        return self.st

    def submitted(self, e, msg, who_, m, tv):
        """a call sent as ingress (gate 1): its checks run when its reply is read (answered)"""
        st = self.env(e)
        st.inflight[_key(msg)] = (who_, m, tv, st.before)

    def answered(self, e, msg, r):
        st = self.env(e)
        k = _key(msg)
        if k not in st.inflight: return
        who_, m, tv, b = st.inflight.pop(k)
        st.before = b
        self.after(e, who_, m, tv, r)

    def before(self, e, who_, m, tv):
        st = self.env(e)
        st.before = None
        if m == 'removeLiquidity':
            pos = tv[0][1]; arg = tv[1][1]
            v = e.position(pos)
            pv = e.pool(v['pool']) if v else None
            st.before = {'pos': pos, 'view': v, 'pool': pv, 'arg': arg}

    def after(self, e, who_, m, tv, r):
        st = self.env(e)
        st.calls += 1; self.counts['calls'] += 1
        o = who_.to_str()
        touched_owners = {o, e.x.to_str()}
        touched_pos = set()
        ok = isinstance(r, dict) and 'ok' in r
        if m == 'addLiquidity' and ok:
            st.pending.append((r['ok']['row'], o))
        elif m == 'removeLiquidity' and ok and st.before and st.before['view']:
            b = st.before; v = b['view']; pos = b['pos']
            if v['owner'].to_str() == o and r['ok']['stage'] in COMMITTED:
                amt = v['liquidity'] if not b['arg'] else min(b['arg'][0], v['liquidity'])
                b0, b1 = burn_amounts(b['pool'], v, amt)
                s = st.burns.setdefault(pos, [0, 0]); s[0] += b0; s[1] += b1
                st.exits.setdefault(pos, []).append(r['ok']['row']); row_pulls(self, st, r['ok']['row'])
                if not b['arg'] or b['arg'][0] >= v['liquidity']:
                    st.model.get(o, set()).discard(pos)
                touched_pos.add(pos)
        elif m == 'collectFees' and ok:
            pos = tv[0][1]
            if r['ok']['stage'] in COMMITTED:
                st.exits.setdefault(pos, []).append(r['ok']['row']); row_pulls(self, st, r['ok']['row']); touched_pos.add(pos)
        self.resolve(st, touched_owners, touched_pos)
        self.graduations(st)
        if st.calls % FULL_EVERY == 0:
            self.full(st)
        else:
            for ow in touched_owners: self.check_owner(st, ow)
            for p in touched_pos: self.check_basis(st, p)

    # ── checks ───────────────────────────────────────────────────────────────
    def folded_into(self, e, rebuild=False):
        """{leg id: the below-fee claims folded into it} (E-01), read from every row as ML-15's FoldIndex and gate 3 read
        them: a leg's or block's own amount is its amount less the claims whose state is "merged into <that leg>"; claims
        merged by mergeClaims are that leg's own amount and are not subtracted. Mutant: POOLS_NO_FOLD=1
        reads the recorded way (no fold), which must stay red on a run with folds."""
        if os.environ.get('POOLS_NO_FOLD') == '1': return {}
        if not hasattr(self, '_fx'): self._fx = {'seen': 0, 'open': set(), 'legs': {}}
        fx = self._fx; n = e.q(e.x, 'rowCount')
        # A row leaves the open set only when it can gain no more legs (its stage is past pulling and rounds) and every
        # leg it has is final. A row read while still pulling has no legs yet: it stays open, so that its legs, and a
        # subsequent "merged into" on one of them, are read (docs/TESTS.md, pools check).
        # rebuild=True re-reads every row id (the final check), keeping what was read of rows compacted since.
        ids = range(n) if rebuild else sorted(fx['open'] | set(range(fx['seen'], n)))
        for rid in ids:
            r = e.q(e.x, 'getRow', (X.Nat, rid))
            if not r: fx['open'].discard(rid); continue
            stage = r[0]['stage']
            if stage == 'compacted': fx['open'].discard(rid); continue
            fin = not (stage == 'pulling' or stage.startswith('in '))
            for l in r[0]['legs']:
                fx['legs'][l['id']] = (l['amount'], l['state'], l['why'])
                if not (l['state'].startswith('paid') or l['state'].startswith('merged') or l['state'].startswith('returned')): fin = False
            (fx['open'].discard if fin else fx['open'].add)(rid)
        fx['seen'] = n
        into = {}
        for lid, (a, st_, why) in fx['legs'].items():
            m = re.match(r'merged into (\d+)', st_)
            if m and fx['legs'].get(int(m.group(1)), (0, '', ''))[2] != 'merged claims': into[int(m.group(1))] = into.get(int(m.group(1)), 0) + a
        return into

    def find(self, what):
        if len(self.findings) < 2000: self.findings.append(what)

    def graduations(self, st):
        e = st.e
        try: ls = e.q(e.x, 'listLaunches')
        except Exception: return
        ex = e.x.to_str()
        for l in ls:
            if l['stage'] != 'graduated': continue
            for p in [l['position'][0] if l['position'] else None, l['sidePosition'][0] if l['sidePosition'] else None]:
                if p is None or p in st.grad: continue
                st.grad.add(p); st.model.setdefault(ex, set()).add(p); st.owner_of[p] = ex
                v = e.position(p); pv = e.pool(l['pool'][0])
                act = e.q(e.x, 'poolActivity', (X.Nat, l['pool'][0]))
                fresh = act and act[0]['in0_24h'] == 0 and act[0]['in1_24h'] == 0
                st.grad_put[p] = mint_amounts(pv, v, v['liquidity']) if (v and fresh) else None

    def index_of(self, e, o):
        out, after, pages = [], [], 0
        while True:
            page = e.q(e.x, 'myPositions', (X.Prin, o), (X.Opt(X.Nat), after), (X.Nat, 100))
            pages += 1
            if len(page) > 100: self.find(f'myPositions({o[:10]}) gave {len(page)} > 100')
            out += [v['id'] for v in page]
            if len(page) < 100 or pages > 60: break
            after = [page[-1]['id']]
        return out

    def check_owner(self, st, o):
        e = st.e
        self.counts['owner_checks'] += 1
        idx = self.index_of(e, o)
        if idx != sorted(set(idx)): self.find(f'call {st.calls}: index of {o[:10]} not increasing or repeats: {idx[:20]}')
        model = st.model.get(o, set())
        cand = set(idx) | model
        scan = sorted(c for c in cand if (lambda v: v is not None and v['owner'].to_str() == o)(e.position(c)))
        if idx != scan: self.find(f'call {st.calls}: 3-1 proof 1 {o[:10]}: index {idx[:12]} != scan {scan[:12]}')
        if idx != sorted(model): self.find(f'call {st.calls}: 3-1 proof 2 {o[:10]}: index {idx[:12]} != receipts {sorted(model)[:12]}')

    def check_basis(self, st, p):
        e = st.e
        v = e.position(p)
        if v is None: return
        self.counts['position_checks'] += 1
        b = v['basis'][0] if v['basis'] else None
        if p in st.old:
            if b is not None: self.find(f'call {st.calls}: position {p} made before the upgrade has basis {b}')
            return
        if b is None:
            self.find(f'call {st.calls}: position {p} made during the run has basis null'); return
        pv = e.pool(v['pool'])
        t0, t1 = pv['token0'].to_str(), pv['token1'].to_str()
        if p in st.grad:
            exp = st.grad_put.get(p)
            if exp is None: self.counts['grad_put_unchecked'] += 1
            elif (b['put0'], b['put1']) != exp: self.find(f'call {st.calls}: 3-3 proof 1 graduation position {p}: put {(b["put0"], b["put1"])} != v3ref {exp}')
        else:
            rid = st.add_row.get(p)
            if rid is None: self.find(f'position {p}: no add row seen'); return
            row, pulls = row_pulls(self, st, rid)
            cred = {t0: 0, t1: 0}
            for q in pulls:
                if q['state'].startswith('credited'): cred[q['token'].to_str()] += q['amount']
            unused = {t0: 0, t1: 0}
            into = self.folded_into(e)
            for g in row['legs']:
                if g['why'] == 'unused deposit': unused[g['token'].to_str()] += g['amount'] - into.get(g['id'], 0)
            put = (cred[t0] - unused[t0], cred[t1] - unused[t1])
            if (b['put0'], b['put1']) != put: self.find(f'call {st.calls}: 3-3 proof 1 position {p}: put {(b["put0"], b["put1"])} != receipts {put}')
        if p in st.grad:
            if (b['back0'], b['back1']) != (0, 0): self.find(f'call {st.calls}: graduation position {p}: back {(b["back0"], b["back1"])} on a locked position')
            return
        out = {t0: 0, t1: 0}
        into = self.folded_into(e)
        for rid in st.exits.get(p, []):
            row, _ = row_pulls(self, st, rid)
            for g in row['legs']:
                if g['why'] in ('withdrawal', 'fees'): out[g['token'].to_str()] += g['amount'] - into.get(g['id'], 0)
        if (b['back0'] + b['fees0Paid'], b['back1'] + b['fees1Paid']) != (out[t0], out[t1]):
            self.find(f'call {st.calls}: 3-3 proof 1 position {p}: back+feesPaid {(b["back0"] + b["fees0Paid"], b["back1"] + b["fees1Paid"])} != legs {(out[t0], out[t1])}')
        bu = st.burns.get(p, [0, 0])
        if (b['back0'], b['back1']) != tuple(bu): self.find(f'call {st.calls}: 3-3 proof 1 position {p}: back {(b["back0"], b["back1"])} != v3ref burns {tuple(bu)}')

    def resolve(self, st, touched_owners, touched_pos):
        """adds that have committed since they were made: into the model; refused ones leave it; open ones wait"""
        still = []
        for rid, ow in st.pending:
            row, _ = row_pulls(self, st, rid)
            if row is None: still.append((rid, ow)); continue
            mm = re.match(r'position (\d+) liquidity', row['result'])
            if row['stage'] in COMMITTED and mm:
                pid = int(mm.group(1))
                st.model.setdefault(ow, set()).add(pid); st.owner_of[pid] = ow; st.add_row[pid] = rid
                touched_pos.add(pid); touched_owners.add(ow)
            elif row['stage'] in ('pulling',) or row['stage'].startswith('in '):
                still.append((rid, ow)); touched_owners.add(ow)
        st.pending = still

    def held_index(self, st):
        """the owner index itself, as stateText carries it after "|pools-reads|" (Exchange.mo stateText): owner -> ids.
        myPositions skips an id whose position record is gone, so a stale entry shows only here and in the per-owner
        limit (ownedCount); the full check compares this with the scan and the receipts"""
        txt = st.e.state_section(3) if hasattr(st.e, 'state_section') else st.e.q(st.e.x, 'stateText')
        part = txt.split('|pools-reads|', 1)
        if len(part) != 2: self.find(f'call {st.calls}: the state text has no pools-reads part'); return {}
        out = {}
        for o, ids in re.findall(r'\("owner", ([a-z0-9-]+), \[([0-9_, ]*)\]\)', part[1]):   # debug_show writes 1_020
            out[o] = sorted(int(x.replace('_', '')) for x in ids.replace(' ', '').split(',') if x)
        return out

    def full(self, st):
        self.counts['full_checks'] += 1
        self.resolve(st, set(), set())    # adds that committed in ticks after the last call
        e = st.e
        held = self.held_index(st)
        for o in set(held) | {k for k, v in st.model.items() if v}:
            h = held.get(o, [])
            scan = sorted(c for c in set(h) | st.model.get(o, set()) if (lambda v: v is not None and v['owner'].to_str() == o)(e.position(c)))
            if h != scan: self.find(f'call {st.calls}: 3-1 proof 1 {o[:10]}: index held {h[:12]} != scan {scan[:12]}')
            if h != sorted(st.model.get(o, set())): self.find(f'call {st.calls}: 3-1 proof 2 {o[:10]}: index held {h[:12]} != receipts {sorted(st.model.get(o, set()))[:12]}')
        self.counts['held_index_checks'] = self.counts.get('held_index_checks', 0) + 1
        for o in set(st.model) | {st.e.x.to_str()}: self.check_owner(st, o)
        for p in list(st.owner_of): self.check_basis(st, p)

    def proof2(self, st):
        """3-3 proof 2, from ledger blocks only"""
        e = st.e
        by = {}
        fees = {}
        for l in list(e.ledgers) + list(getattr(e, 'launch_ledgers', {})):
            fees[l.to_str()] = e.q(l, 'icrc1_fee')
            for bl in BC.parse(e, l):
                m = bl['memo']
                if m and len(m) == 11 and m[:2] == b'MX': by.setdefault((l.to_str(), m[2], int.from_bytes(m[3:], 'big')), []).append(bl)
        into2 = self.folded_into(e)
        for p in list(st.owner_of):
            if p in st.grad or p in st.old: continue
            v = e.position(p)
            if v is None or not v['basis']: continue
            b = v['basis'][0]
            pv = e.pool(v['pool']); t0, t1 = pv['token0'].to_str(), pv['token1'].to_str()
            rows = [st.add_row[p]] + st.exits.get(p, [])
            unpaid = False
            put = {t0: 0, t1: 0}; got = {t0: 0, t1: 0}
            for q in row_pulls(self, st, st.add_row[p])[1]:
                bs = by.get((q['token'].to_str(), BC.PULL, q['id']), [])
                put[q['token'].to_str()] += sum(x['amt'] for x in bs)
            for i, rid in enumerate(rows):
                for g in row_pulls(self, st, rid)[0]['legs']:
                    if (i == 0 and g['why'] != 'unused deposit') or (i > 0 and g['why'] not in ('withdrawal', 'fees')): continue
                    if g['amount'] == 0: continue
                    tok = g['token'].to_str()
                    bs = by.get((tok, BC.PAY, g['id']), [])
                    if len(bs) != 1: unpaid = True; continue
                    amt = bs[0]['amt'] + fees[tok] - into2.get(g['id'], 0)
                    if i == 0: put[tok] -= amt
                    else: got[tok] += amt
            if unpaid: self.counts['proof2_skipped_unpaid'] += 1; continue
            self.counts['proof2_positions'] += 1
            if (b['put0'], b['put1']) != (put[t0], put[t1]): self.find(f'3-3 proof 2 position {p}: put {(b["put0"], b["put1"])} != blocks {(put[t0], put[t1])}')
            if (b['back0'] + b['fees0Paid'], b['back1'] + b['fees1Paid']) != (got[t0], got[t1]):
                self.find(f'3-3 proof 2 position {p}: back+feesPaid != blocks {(got[t0], got[t1])}')

    def leave(self):
        st = self.st
        if st is None: return
        try:
            self.folded_into(st.e, rebuild=True)
            self.full(st)
            self.proof2(st)
        except Exception as ex:
            self.find(f'final checks failed: {type(ex).__name__}: {str(ex)[:200]}')
        self.st = None

    def at_exit(self):
        self.leave()
        rep = {'counts': self.counts, 'findings': self.findings}
        json.dump(rep, open(os.path.join(self.out, 'pools-check.json'), 'w'), indent=1, default=str)
        print(f'POOLS-CHECK {"PASS" if not self.findings else "FAIL"}: findings {len(self.findings)}; {self.counts}', flush=True)


def _key(msg):
    return json.dumps(msg, sort_keys=True, default=str)


def _amounts(pv, v, liq, up):
    sl, su = R.getSqrtRatioAtTick(v['lower']), R.getSqrtRatioAtTick(v['upper'])
    sp, tick = pv['sqrtPriceX96'], pv['tick']
    if liq == 0: return (0, 0)
    if tick < v['lower']: return (R.getAmount0Delta(sl, su, liq, up), 0)
    if tick < v['upper']: return (R.getAmount0Delta(sp, su, liq, up), R.getAmount1Delta(sl, sp, liq, up))
    return (0, R.getAmount1Delta(sl, su, liq, up))


def burn_amounts(pv, v, liq):
    """principal a burn of `liq` returns (v3: rounded down), from the pool's price before it"""
    return _amounts(pv, v, liq, False)


def mint_amounts(pv, v, liq):
    """what a mint of `liq` uses (v3: rounded up), at the pool's price"""
    return _amounts(pv, v, liq, True)
