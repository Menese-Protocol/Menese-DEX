"""Bounds on every caller-sized number (docs/TESTS.md, 8-2 and 8-4).

  python3 test/py/entry_bounds.py <exchange.wasm> <run_dir>            8-2: every (method, nat or int field)
  python3 test/py/entry_bounds.py --edges <exchange.wasm> <run_dir>    8-4: the edges of each bound

8-2 reads the module's own candid:service and lists every method and every nat or int reachable in its arguments,
through records, options, vectors and variants. Each (method, field) is called twice from the caller canister
(test/canisters/Caller.mo), as any canister on the IC can call: once with 1 in that place (the control) and once with a
60,000-byte number. Every other value is a base argument: a real one for the methods that move money or read a pool,
and the type's plain value elsewhere. Pass: the 60,000-byte call costs at most 100 x control + 10^8 instructions
(from cycles, at the calibrated price), and rowCount, stateText and books are unchanged by it.
8-4 calls each edge as the user, by ingress, and checks the refusal text named in docs/TESTS.md."""
import json, os, re, sys, time
from xc import *
from load11 import calibrate
import launchwasm as LW
import ic.candid as K
from ic.parser.DIDEmitter import DIDEmitter, DIDLexer, DIDParser
from antlr4 import CommonTokenStream, ParseTreeWalker
from antlr4.InputStream import InputStream

Q96 = 2 ** 96
BIG = 2 ** (8 * 60_000) - 1
MIN_SQRT = 4_295_128_739
MAX_SQRT = 1_461_446_703_485_210_103_287_273_052_203_988_822_378_723_970_342
MSG = {'amount': 'amount too large', 'id': 'id too large', 'tick': 'tick out of range', 'price': 'sqrt price out of range',
       'deadline': 'deadline too long'}


def actor(wasm):
    """the module's own candid:service, parsed by ic-py. Its grammar has no argument names, so comment lines are
    dropped and a name before ':' at the start of an argument list or after its ',' is removed ('(id: nat, gross:
    nat)' -> '(nat, nat)'); record fields and variant cases are separated by ';' and keep their names."""
    did = LW.module_candid(wasm)
    did = '\n'.join(l for l in did.split('\n') if not l.lstrip().startswith('//'))
    did = re.sub(r'([(,])\s*[A-Za-z_][A-Za-z0-9_]*\s*:(?!:)', r'\1 ', did)
    tree = DIDParser(CommonTokenStream(DIDLexer(InputStream(did)))).program()
    em = DIDEmitter(); ParseTreeWalker().walk(em, tree)
    return em.getActor()['methods']


def inner(t):
    while isinstance(t, K.RecClass): t = t.getType()
    return t


def paths(t, pre=()):
    """every nat or int reachable in t, as a path of steps: ('f', name) record field, ('o',) option, ('v',) vector
    element, ('c', tag) variant case, ('t', i) tuple element"""
    t = inner(t)
    if isinstance(t, (K.NatClass, K.IntClass)): return [pre]
    if isinstance(t, (K.OptClass, K.VecClass)):
        return paths(t._type, pre + (('o',) if isinstance(t, K.OptClass) else ('v',)))
    if isinstance(t, K.TupleClass):
        return [p for i, (_, v) in enumerate(t._fields.items()) for p in paths(v, pre + (('t', i),))]
    if isinstance(t, K.RecordClass):
        return [p for k, v in t._fields.items() for p in paths(v, pre + (('f', k),))]
    if isinstance(t, K.VariantClass):
        return [p for k, v in t._fields.items() for p in paths(v, pre + (('c', k),))]
    return []


def plain(t, prin):
    t = inner(t)
    if isinstance(t, K.NatClass): return 1
    if isinstance(t, K.IntClass): return 0
    if isinstance(t, (K.FixedNatClass, K.FixedIntClass)): return 0
    if isinstance(t, K.TextClass): return 'x'
    if isinstance(t, K.BoolClass): return False
    if isinstance(t, K.PrincipalClass): return prin
    if isinstance(t, (K.NullClass, K.ReservedClass)): return None
    if isinstance(t, K.OptClass): return []
    if isinstance(t, K.VecClass): return []
    if isinstance(t, K.TupleClass): return tuple(plain(v, prin) for v in t._fields.values())
    if isinstance(t, K.RecordClass): return {k: plain(v, prin) for k, v in t._fields.items()}
    if isinstance(t, K.VariantClass):
        k, v = next(iter(t._fields.items())); return {k: plain(v, prin)}
    raise ValueError(f'no plain value for {t.name}')


def put(t, base, path, leaf, prin):
    """base with the value at path replaced by leaf (options and vectors made to hold one element)"""
    t = inner(t)
    if not path: return leaf
    s, rest = path[0], path[1:]
    if s[0] == 'o':
        cur = base[0] if base else plain(t._type, prin)
        return [put(t._type, cur, rest, leaf, prin)]
    if s[0] == 'v':
        cur = base[0] if base else plain(t._type, prin)
        return [put(t._type, cur, rest, leaf, prin)]
    if s[0] == 't':
        out = list(base); ty = list(t._fields.values())[s[1]]
        out[s[1]] = put(ty, out[s[1]], rest, leaf, prin); return tuple(out)
    if s[0] == 'f':
        out = dict(base); out[s[1]] = put(t._fields[s[1]], base[s[1]], rest, leaf, prin); return out
    if s[0] == 'c':
        ty = t._fields[s[1]]
        cur = base[s[1]] if s[1] in base else plain(ty, prin)
        return {s[1]: put(ty, cur, rest, leaf, prin)}
    raise ValueError(s)


def pstr(path):
    return '.'.join({'f': lambda s: s[1], 'o': lambda s: '?', 'v': lambda s: '[]', 'c': lambda s: '#' + s[1],
                     't': lambda s: str(s[1])}[s[0]](s) for s in path) or '(nat)'


def setup(w):
    LP, U = who(911), who(912)
    e = Env(2, [LP, U], exchange_wasm=w)
    t0, t1 = e.ledgers
    e.open_pool(LP, 3000, Q96, -887220, 887220, 10 ** 12, 10 ** 12)
    e.settle()
    pid = e.q(e.x, 'listPools')[0]['id']
    return e, LP, U, t0, t1, pid


def textify(v):
    """a decoded value made encodable again: principals as text"""
    if isinstance(v, Principal): return v.to_str()
    if isinstance(v, dict): return {k: textify(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)): return [textify(x) for x in v]
    return v


def bases(e, U, t0, t1, pid, ms):
    """real arguments for the methods that move money or read a pool; the plain value elsewhere"""
    T0, T1 = t0.to_str(), t1.to_str()
    cur = textify(e.q(e.x, 'getSettings'))
    b = {
        'swap': [dict(e.swap_args(U, t0, 10 ** 6, [pid], t1), opId=[])],
        'quote': [T0, 10 ** 6, [pid], []],
        'bestRoute': [T0, 10 ** 6, T1],
        'routeCandidates': [T0, T1],
        'addLiquidity': [{'pool': [pid], 'open': [], 'lower': -887220, 'upper': 887220, 'amount0': 10 ** 6, 'amount1': 10 ** 6,
                          'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': [], 'maxPoolFee': [], 'opId': []}],
        'poolFor': [T0, T1, 3000],
        'getPool': [pid], 'poolTicks': [pid], 'getRound': [pid], 'getNextRound': [pid],
        'validateSettings': [cur],
    }
    out = {}
    for m, f in ms.items():
        out[m] = b.get(m) or [plain(t, T0) for t in f.argTypes]
    return out


def run_all(w, run_dir):
    e, LP, U, t0, t1, pid = setup(w)
    ms = actor(w)
    price, _ = calibrate(e)
    e.p.set_anonymous_sender()   # calibrate leaves another sender set; the installer is the anonymous controller
    caller = e.pic.install(os.path.join(ROOT, '.build/caller.wasm'), enc())
    base = bases(e, U, t0, t1, pid, ms)
    T0 = t0.to_str()

    def books(): return json.dumps(e.q(e.x, 'books'), default=str, sort_keys=True)

    def hit(m, args):
        raw = enc(*[(t, v) for t, v in zip(ms[m].argTypes, args)])
        c0 = e.p.get_cycles_balance(e.x)
        r = e.call(U, caller, 'forward', (Prin, e.x.to_str()), (Text, m), (Blob, raw))
        r = {('reply' if k == f'_{idl_hash("reply")}' else 'reject' if k == f'_{idl_hash("reject")}' else k): v for k, v in r.items()}
        ins = (c0 - e.p.get_cycles_balance(e.x)) / price
        if 'reject' in r: told = 'reject: ' + r['reject'][:100]
        else:
            try: told = 'reply: ' + str([named(x['value']) for x in decode(bytes(r['reply']))])[:100]
            except Exception as x: told = f'reply (not decoded: {type(x).__name__})'
        return ins, told, len(raw)

    listing, rows, p1, p2 = {}, [], [], []
    t = time.time()
    for m in sorted(ms):
        f = ms[m]
        ps = [(i, p) for i, ty in enumerate(f.argTypes) for p in paths(ty)]
        listing[m] = [f'arg{i}:{pstr(p)}' for i, p in ps] or 'no nat or int'
        for i, p in ps:
            ty = f.argTypes[i]
            args_c = list(base[m]); args_c[i] = put(ty, base[m][i], p, 1, T0)
            args_b = list(base[m]); args_b[i] = put(ty, base[m][i], p, BIG, T0)
            ci, ct, _ = hit(m, args_c)
            e.settle()
            h0, n0, k0 = e.state_hash(), e.q(e.x, 'rowCount'), books()
            bi, bt, size = hit(m, args_b)
            h1, n1, k1 = e.state_hash(), e.q(e.x, 'rowCount'), books()
            bound = 100 * ci + 10 ** 8
            row = {'method': m, 'field': f'arg{i}:{pstr(p)}', 'control_instructions': round(ci), 'control': ct,
                   'big_instructions': round(bi), 'big': bt, 'arg_bytes': size, 'bound': round(bound),
                   'state_same': h1 == h0, 'rowCount': [n0, n1], 'books_same': k1 == k0}
            rows.append(row)
            if bi > bound: p1.append(f'{m} {row["field"]}: {bi:.3e} instructions (bound {bound:.3e}; control {ci:.3e})')
            if (h1, n1, k1) != (h0, n0, k0):
                p2.append(f'{m} {row["field"]}: state changed (stateText same {h1 == h0}, rowCount {n0}->{n1}, books same {k1 == k0})')
            print(f'  {m} {row["field"]}: control {ci:.2e}, big {bi:.2e}, {bt[:60]}', flush=True)
    named_all = sorted(listing) == sorted(ms)
    if not named_all: p1.append('the listing does not name every method')
    out = {'price_cycles_per_instruction': price, 'methods': len(ms), 'pairs': len(rows), 'listing': listing, 'rows': rows,
           'seconds': round(time.time() - t)}
    return out, p1, p2


def run_edges(w, run_dir):
    e, LP, U, t0, t1, pid = setup(w)
    T0, T1 = t0.to_str(), t1.to_str()
    p1, p2, res = [], [], []

    QUERIES = ('quote',)   # inspect serves no query as an ingress update (ML-08): queries are called as queries

    def call(m, *tv):
        try: r = e.q(e.x, m, *tv) if m in QUERIES else e.call(U, e.x, m, *tv)
        except Exception as x: r = {'rejected': str(x)[:200]}
        return r

    def text(r):
        if isinstance(r, dict) and 'err' in r: return 'err ' + str(r['err'])
        return str(r)[:160]

    def check(name, r, msg, refused):
        s = text(r)
        res.append({'case': name, 'reply': s[:160], 'msg': msg, 'refused_expected': refused})
        if refused and s != 'err ' + msg: p1.append(f'{name}: expected "{msg}", got {s[:120]}')
        if not refused and msg in s: p1.append(f'{name}: refused with "{msg}": {s[:120]}')

    def stable_call(name, f, msg, refused):
        e.settle()
        h0, n0 = e.state_hash(), e.q(e.x, 'rowCount')
        r = f()
        if refused:
            h1, n1 = e.state_hash(), e.q(e.x, 'rowCount')
            if (h1, n1) != (h0, n0): p2.append(f'{name}: state changed on a refused call')
        check(name, r, msg, refused)

    A = MSG['amount']
    for amt, refused in ((2 ** 256 - 1, False), (2 ** 256, True)):
        stable_call(f'swap amountIn {"2^256" if refused else "2^256-1"}', lambda: call('swap', (SwapArgs, e.swap_args(U, t0, amt, [pid], t1))), A, refused)
        stable_call(f'quote amountIn {"2^256" if refused else "2^256-1"}', lambda: call('quote', (Prin, T0), (Nat, amt), (Vec(Nat), [pid]), (Opt(Nat), [])), A, refused)
    stable_call('cancelOrder 2^64-1', lambda: call('cancelOrder', (Nat, 2 ** 64 - 1)), MSG['id'], False)
    r = call('cancelOrder', (Nat, 2 ** 64 - 1))
    if text(r) != 'err no order': p1.append(f'cancelOrder 2^64-1: expected "no order", got {text(r)}')
    stable_call('cancelOrder 2^64', lambda: call('cancelOrder', (Nat, 2 ** 64)), MSG['id'], True)

    def add(lower, upper):
        return call('addLiquidity', (AddArgs, {'pool': [pid], 'open': [], 'lower': lower, 'upper': upper, 'amount0': 10 ** 6, 'amount1': 10 ** 6,
                                               'minLiquidity': 0, 'deadlineSec': [], 'fromSubaccount': [], 'maxPoolFee': [], 'opId': []}))
    stable_call('addLiquidity lower -887272', lambda: add(-887272, 887220), MSG['tick'], False)
    stable_call('addLiquidity lower -887273', lambda: add(-887273, 887220), MSG['tick'], True)
    stable_call('addLiquidity upper 887272', lambda: add(-887220, 887272), MSG['tick'], False)
    stable_call('addLiquidity upper 887273', lambda: add(-887220, 887273), MSG['tick'], True)
    for lim, refused, nm in ((MIN_SQRT, False, 'MIN'), (MAX_SQRT, False, 'MAX'), (MIN_SQRT - 1, True, 'MIN-1'), (MAX_SQRT + 1, True, 'MAX+1')):
        stable_call(f'quote sqrtPriceLimitX96 {nm}', lambda: call('quote', (Prin, T0), (Nat, 10 ** 6), (Vec(Nat), [pid]), (Opt(Nat), [lim])), MSG['price'], refused)
    stable_call('swap deadlineSec 86400', lambda: call('swap', (SwapArgs, e.swap_args(U, t0, 10 ** 6, [pid], t1, deadline=86_400))), MSG['deadline'], False)
    stable_call('swap deadlineSec 86401', lambda: call('swap', (SwapArgs, e.swap_args(U, t0, 10 ** 6, [pid], t1, deadline=86_401))), MSG['deadline'], True)
    e.settle()
    if not e.books_ok(): p2.append(f'books differ {e.books_check()}')
    return {'cases': res}, p1, p2


if __name__ == '__main__':
    edges = sys.argv[1] == '--edges'
    w, run_dir = sys.argv[2:4] if edges else sys.argv[1:3]
    os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    try:
        out, p1, p2 = (run_edges if edges else run_all)(w, run_dir)
    except Exception as ex:
        import traceback; traceback.print_exc()
        out, p1, p2 = {}, [f'exception {type(ex).__name__}: {str(ex)[:300]}'], []
    out['proof1'], out['proof2'] = p1, p2
    name = 'entry_bounds_edges.json' if edges else 'entry_bounds.json'
    json.dump(out, open(os.path.join(run_dir, name), 'w'), indent=1, default=str)
    for x in p1: print('PROOF1', x)
    for x in p2: print('PROOF2', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: {"edges" if edges else "every entry"}; proof1 findings {len(p1)}; '
          f'proof2 findings {len(p2)}  ({time.time() - t:.0f}s)')
