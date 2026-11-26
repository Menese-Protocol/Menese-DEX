"""Independent check for gates 8 and 9: the ledgers' own block logs against the exchange's journal.

It reads only ledger blocks (the ledger's record, which the fault ledger never falsifies), the exchange's
journal views (rows, pulls, legs, claims) and ledger balances. It does not use the exchange's books
except to compare them with the total it computes from the blocks.

Findings (any one fails the gate):
  - a memo (pull or payout id) appears on a ledger more than once: something moved twice
  - a block carries an exchange memo the journal does not know
  - a pull marked credited has no matching block (amount, from, to, index), or a failed pull has one
  - a payout marked paid has no matching block (amount less the ledger fee, to, index), or a claim has one
  - a claim is not listed among the owner's claims
  - any pull or payout is still unfinished
  - the exchange's balance from the blocks differs from the ledger balance or from the books
"""
from xc import *

PULL, PAY = 0x50, 0x4C


def val(v):
    """ICRC-3 Value (decoded candid variant) to plain Python."""
    (k, x), = v.items()
    if k == 'Map':
        out = {}
        for ent in x:
            if isinstance(ent, dict): kk, vv = (ent[j] for j in sorted(ent))  # a tuple decoded as a record
            else: kk, vv = ent
            out[kk] = val(vv)
        return out
    if k == 'Array': return [val(i) for i in x]
    if k == 'Blob': return bytes(x)
    return x


def acct_of(a):
    if a is None: return None
    if isinstance(a, dict):   # the map form ICRC-ME writes: {owner, subaccount}
        owner = Principal(bytes(a['owner'])).to_str()
        sub = bytes(a.get('subaccount', b''))
        return (owner, b'' if sub == bytes(32) else sub)
    owner = Principal(bytes(a[0])).to_str()
    sub = bytes(a[1]) if len(a) > 1 else b''
    return (owner, b'' if sub == bytes(32) else sub)


def acct_key(a):
    o = a['owner'].to_str() if hasattr(a['owner'], 'to_str') else str(a['owner'])
    sub = bytes(a['subaccount'][0]) if a['subaccount'] else b''
    return (o, b'' if sub == bytes(32) else sub)


def me_blocks(e, ledger):
    """All blocks of an ICRC-ME ledger through its query (it keeps every block locally unless archived)."""
    n = e.q(ledger, 'icrc3_get_blocks', (GetBlocks, [{'start': 0, 'length': 0}]))['log_length']
    out = []
    for s0 in range(0, n, 1000):
        out += e.q(ledger, 'icrc3_get_blocks', (GetBlocks, [{'start': s0, 'length': min(1000, n - s0)}]))['blocks']
    if len(out) != n: raise AssertionError(f'ledger {ledger.to_str()[:5]} returned {len(out)} of {n} blocks')
    return out


def aid(k):
    """the ICP account identifier of an account key (owner text, subaccount bytes or b'')"""
    import hashlib, zlib
    owner, sub = k
    h = hashlib.sha224(b'\x0aaccount-id' + Principal.from_str(owner).bytes + (sub if sub else bytes(32))).digest()
    return zlib.crc32(h).to_bytes(4, 'big') + h


def icp_set(e): return {l.to_str() for l in getattr(e, 'icp_ledgers', [])}


def norm(e, tok, k):
    """an account key as the token's blocks name it: the key itself, or its account identifier on the ICP ledger"""
    return aid(k) if tok in icp_set(e) else k


IcpArgs = Rec({'start': Types.Nat64, 'length': Types.Nat64})


def parse_icp(e, ledger):
    """All blocks of an ICP ledger through query_blocks and the archives it names, in the dict form parse gives;
    accounts are account identifiers"""
    n = e.q(ledger, 'query_blocks', (IcpArgs, {'start': 0, 'length': 0}))['chain_length']
    got = {}
    for s0 in range(0, n, 1000):
        r = e.q(ledger, 'query_blocks', (IcpArgs, {'start': s0, 'length': min(1000, n - s0)}))
        for k, b in enumerate(r['blocks']): got[r['first_block_index'] + k] = b
        for a in r['archived_blocks']:
            cb = a['callback']   # a func reference: (canister, method)
            cid, meth = (cb[0], cb[1]) if isinstance(cb, (list, tuple)) else (cb['principal'], cb['method'])
            cid = cid if hasattr(cid, 'to_str') else Principal.from_str(str(cid))
            st = 0
            while st < a['length']:
                rr = e.q(cid, meth, (IcpArgs, {'start': a['start'] + st, 'length': a['length'] - st}))
                bl = rr['Ok']['blocks'] if 'Ok' in rr else []
                if not bl: break
                for k, b in enumerate(bl): got[a['start'] + st + k] = b
                st += len(bl)
    if len(got) != n: raise AssertionError(f'ICP ledger {ledger.to_str()[:5]} returned {len(got)} of {n} blocks')
    out = []
    for i in range(n):
        tx = got[i]['transaction']
        op = (tx['operation'] or [None])[0] if isinstance(tx['operation'], list) else tx['operation']
        frm = to = None; amt = fee = 0
        if op:
            (kind, v), = op.items()
            amt = v.get('amount', {}).get('e8s', 0) if isinstance(v.get('amount'), dict) else 0
            fee = v.get('fee', {}).get('e8s', 0) if isinstance(v.get('fee'), dict) else 0
            frm = bytes(v['from']) if 'from' in v else None
            to = bytes(v['to']) if 'to' in v else None
            if kind == 'Approve': amt = 0; to = None
        memo = bytes(tx['icrc1_memo'][0]) if tx['icrc1_memo'] else None
        out.append({'i': i, 'btype': None, 'amt': amt, 'fee': fee, 'from': frm, 'to': to, 'memo': memo})
    return out


def parse(e, ledger):
    if ledger.to_str() in icp_set(e): return parse_icp(e, ledger)
    out = []
    src = e.blocks(ledger) if ledger.to_str() in {l.to_str() for l in e.ledgers} else me_blocks(e, ledger)
    for b in src:
        v = val(b['block'])
        tx = v.get('tx', {})
        memo = tx.get('memo')
        fee = v.get('fee', tx.get('fee', 0)) or 0
        out.append({'i': b['id'], 'btype': v.get('btype'), 'amt': tx.get('amt', 0), 'fee': fee,
                    'from': acct_of(tx.get('from')), 'to': acct_of(tx.get('to')), 'memo': memo})
    return out


def reconcile(e, fee=10_000, saved=None):
    findings = []
    X = (e.x.to_str(), b'')
    extra = getattr(e, 'launch_ledgers', {})
    fees = {l.to_str(): fee for l in e.ledgers}
    fees.update({l.to_str(): f for l, f in extra.items()})
    led = {l.to_str(): parse(e, l) for l in list(e.ledgers) + list(extra)}
    by_memo = {}
    for tok, bl in led.items():
        for b in bl:
            m = b['memo']
            if m and len(m) == 11 and m[:2] == b'MX':
                key = (tok, m[2], int.from_bytes(m[3:], 'big'))
                by_memo.setdefault(key, []).append(b)
    for k, bs in by_memo.items():
        if len(bs) > 1: findings.append(f'moved twice: token {k[0][:5]} kind {hex(k[1])} id {k[2]} blocks {[b["i"] for b in bs]}')
    seen = set()
    nrow = e.q(e.x, 'rowCount')
    claims_by_owner = {}
    for rid in range(1, nrow):
        r = e.q(e.x, 'getRow', (Nat, rid))
        if not r: continue
        r = r[0]
        pulls_of = None
        if r['stage'] == 'compacted':
            # journal retention: a compacted row is checked from the receipt and pulls saved before it was
            # compacted (the retention test checks those against the canister's chain)
            if saved is None or rid not in saved: findings.append(f'row {rid} is compacted and no saved receipt was given'); continue
            r, pulls_of = saved[rid]
        for p in (pulls_of if pulls_of is not None else e.q(e.x, 'getPulls', (Nat, rid))):
            tok = p['token'].to_str()
            key = (tok, PULL, p['id']); seen.add(key)
            bs = by_memo.get(key, [])
            st = p['state']
            if st.startswith('credited'):
                idx = int(st.split()[1])
                ok = len(bs) == 1 and bs[0]['i'] == idx and bs[0]['amt'] == p['amount'] and bs[0]['to'] == norm(e, tok, X) and bs[0]['from'] == norm(e, tok, acct_key(p['from']))
                if not ok: findings.append(f'pull {p["id"]} credited at {idx} but ledger shows {[(b["i"], b["amt"]) for b in bs]}')
            elif st.startswith('failed'):
                if bs: findings.append(f'pull {p["id"]} marked failed but the ledger applied it at {[b["i"] for b in bs]}')
            else:
                findings.append(f'pull {p["id"]} unfinished: {st}')
        for g in r['legs']:
            tok = g['token'].to_str()
            key = (tok, PAY, g['id']); seen.add(key)
            bs = by_memo.get(key, [])
            st = g['state']
            if st.startswith('paid'):
                idx = int(st.split()[1])
                ok = len(bs) == 1 and bs[0]['i'] == idx and bs[0]['amt'] + fees[tok] == g['amount'] and bs[0]['to'] == norm(e, tok, acct_key(g['to'])) and bs[0]['from'] == norm(e, tok, X)
                if not ok: findings.append(f'payout {g["id"]} paid at {idx} but ledger shows {[(b["i"], b["amt"]) for b in bs]}')
            elif st.startswith('returned'):   # a DAO fee forward refused for good, back in the DAO book
                if bs: findings.append(f'payout {g["id"]} returned to the DAO book but the ledger paid it at {[b["i"] for b in bs]}')
            elif st.startswith('claim') or st.startswith('merged'):
                if bs: findings.append(f'payout {g["id"]} is a {st.split(":")[0]} but the ledger paid it at {[b["i"] for b in bs]}')
                if st.startswith('claim'):
                    owner = r_owner(e, rid, r, pulls_of)
                    if owner is None: findings.append(f'claim {g["id"]}: row {rid} names no owner (no pull and no leg to read it from)'); continue
                    if owner not in claims_by_owner:
                        claims_by_owner[owner] = {c['id'] for c in e.q(e.x, 'myClaims', (Prin, owner))}
                    if g['id'] not in claims_by_owner[owner]: findings.append(f'claim {g["id"]} not listed for its owner')
            else:
                findings.append(f'payout {g["id"]} unfinished: {st}')
    for k in by_memo:
        if k not in seen: findings.append(f'unknown exchange memo on the ledger: kind {hex(k[1])} id {k[2]}')
    books = {b['token'].to_str(): b['total'] for b in e.q(e.x, 'books')}
    for tok, bl in led.items():
        bal = 0
        xk = norm(e, tok, X)
        for b in bl:
            if b['to'] == xk: bal += b['amt']
            if b['from'] == xk: bal -= b['amt'] + b['fee']
        lb = e.q(Principal.from_str(tok), 'icrc1_balance_of', (Account, acct(e.x)))
        if bal != lb: findings.append(f'token {tok[:5]}: balance from blocks {bal} != ledger balance {lb}')
        if books.get(tok, 0) != bal: findings.append(f'token {tok[:5]}: books {books.get(tok, 0)} != balance from blocks {bal}')
    return findings, by_memo


_owners = {}


def r_owner(e, rid, row=None, pulls=None):
    """The owner of a row's payouts: read from the row's pulls or legs (the person who asked). For a compacted row
    the caller passes the receipt and pulls saved before compaction, since the canister keeps neither. None when
    there is no pull and no leg to read it from."""
    if rid in _owners: return _owners[rid]
    ps = pulls if pulls is not None else e.q(e.x, 'getPulls', (Nat, rid))
    if ps: o = ps[0]['from']['owner']
    else:
        if row is None:
            got = e.q(e.x, 'getRow', (Nat, rid))
            row = got[0] if got else None
        if row is None or not row['legs']: return None
        o = row['legs'][0]['to']['owner']
    o = o.to_str() if hasattr(o, 'to_str') else o
    _owners[rid] = o
    return o


def outcome(e, person, tin, tout, by_memo, fee=10_000):
    """From blocks only: what a person who made one swap request ended with.
    Returns 'nothing taken', 'input back', 'output', 'claim', or 'mixed: ...'."""
    P = (person.to_str(), b'')
    pulled = sum(b['amt'] for (t, k, _), bs in by_memo.items() if k == PULL and t == tin.to_str() for b in bs if b['from'] == P)
    back = [b for (t, k, _), bs in by_memo.items() if k == PAY and t == tin.to_str() for b in bs if b['to'] == P]
    got = [b for (t, k, _), bs in by_memo.items() if k == PAY and t == tout.to_str() for b in bs if b['to'] == P]
    claims = e.q(e.x, 'myClaims', (Prin, person.to_str()))
    back_total = sum(b['amt'] + fee for b in back)
    if pulled == 0:
        return 'nothing taken' if not back and not got and not claims else f'mixed: paid {len(back) + len(got)} without a pull'
    if got:
        if back_total >= pulled: return f'mixed: full input back and an output'
        return 'output'
    if back_total == pulled and not claims: return 'input back'
    if claims and back_total + sum(c['amount'] for c in claims if c['token'].to_str() == tin.to_str()) == pulled: return 'claim'
    if claims and any(c['token'].to_str() == tout.to_str() for c in claims) and back_total < pulled: return 'claim'
    return f'mixed: pulled {pulled}, back {back_total}, claims {[(c["amount"], c["state"]) for c in claims]}'
