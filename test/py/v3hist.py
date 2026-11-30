"""Part B step 4 (docs/TESTS.md): a real pool's history replayed, the engine harness
against v3-core on anvil, compared after every operation, and v3-core's rows checked against the chain's events.

  python3 test/py/v3hist.py <run_dir> <logs.json> <last block>

logs.json is the pool's eth_getLogs output, from its creation block. The book is one op per event up to <last block>,
in chain order (Initialize, Mint, Burn, Collect, Swap; other events change no pool math and are counted).
S4-a: v3step's comparison, 0 differences. S4-b: every row against its event (docs/TESTS.md, "Part B step 4")."""
import json, os, sys
from collections import Counter
sys.path.insert(0, os.path.dirname(__file__))
import v3ref as R
import v3step as V

TOP = {'0x98636036cb66a9c19a37435efc1e90142190214e8abeb821bdba3f2990dd4c95': 'Initialize',
       '0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde': 'Mint',
       '0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c': 'Burn',
       '0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67': 'Swap',
       '0x70935338e69775456a85ddef226c395fb668b63fa0115f5f20610b388e6ca9c0': 'Collect'}
FEE = 3000
M = 1 << 256


def sgn(v, bits=256): return v - (1 << bits) if v >= 1 << (bits - 1) else v


def words(data): b = bytes.fromhex(data[2:]); return [int.from_bytes(b[i:i + 32], 'big') for i in range(0, len(b), 32)]


def book(logs, last, mode=None):
    """mode (pass 2): op index -> 'in' (an exact-in that used up its input: the event's input, the extreme limit) or
    'out' (an exact-out: the event's output, the extreme limit); other swaps keep the event's price as the limit"""
    mode = mode or {}
    ops, expect, other = [], [], Counter()
    ids = {}
    cur = None
    for l in logs:
        if int(l['blockNumber'], 16) > last: break
        name = TOP.get(l['topics'][0])
        if name is None: other[l['topics'][0][:10]] += 1; continue
        d = words(l['data']); tp = [int(t, 16) for t in l['topics']]
        where = (int(l['blockNumber'], 16), int(l['logIndex'], 16))
        if name == 'Initialize':
            cur = d[0]
            ops.append((9, FEE, 0, 0, 0, d[0], 0)); expect.append((name, where, {}))
            continue
        if name in ('Mint', 'Burn', 'Collect'):
            owner, lo, hi = tp[1], sgn(tp[2]), sgn(tp[3])
            pid = ids.setdefault((owner, lo, hi), len(ids) + 1)
            if name == 'Mint':      # data: sender, amount, amount0, amount1
                ops.append((0, pid, lo, hi, d[1], 0, 0)); expect.append((name, where, {'amount0': d[2], 'amount1': d[3]}))
            elif name == 'Burn':    # data: amount, amount0, amount1
                ops.append((1, pid, lo, hi, d[0], 0, 0)); expect.append((name, where, {'amount0': d[1], 'amount1': d[2]}))
            else:                   # data: recipient, amount0, amount1
                ops.append((2, pid, lo, hi, 0, d[1], d[2])); expect.append((name, where, {'amount0': d[1], 'amount1': d[2]}))
            continue
        # Swap data: amount0, amount1, sqrtPriceX96, liquidity, tick
        a0, a1, p, liq, tk = sgn(d[0]), sgn(d[1]), d[2], d[3], sgn(d[4])
        z = a0 > 0
        amt = a0 if z else a1
        ext = R.MIN_SQRT_RATIO + 1 if z else R.MAX_SQRT_RATIO - 1
        m = mode.get(len(ops))
        if m == 'in': ops.append((3, int(z), 0, 0, amt, ext, 0))
        elif m == 'out': ops.append((3, int(z), 0, 0, (a1 if z else a0), ext, 0))   # the output, negative: exact-out
        else: ops.append((3, int(z), 0, 0, amt, p if p != cur else ext, 0))
        expect.append((name, where, {'amount0': a0, 'amount1': a1, 'sqrtPriceX96': p, 'liquidity': liq, 'tick': tk, 'zeroForOne': z}))
        cur = p
    return ops, expect, other, len(ids)


def classify(ops, expect, run_dir):
    """pass 1 (docs/TESTS.md, "Part B step 4, run 1"): each swap classed from v3-core's row with the event's price as the limit"""
    cls, other = {}, []
    def on_row(i, a, b):
        name, where, ex = expect[i]
        if name != 'Swap': return
        got0, got1 = sgn(V.word_at(a, 1)), sgn(V.word_at(a, 33))
        p, tk, liq = V.word_at(a, 1 + 64), sgn(V.word_at(a, 1 + 96)), V.word_at(a, 1 + 128)
        gin, gout = (got0, got1) if ex['zeroForOne'] else (got1, got0)
        ein, eout = (ex['amount0'], ex['amount1']) if ex['zeroForOne'] else (ex['amount1'], ex['amount0'])
        state = a[0] == 1 and (p, tk, liq) == (ex['sqrtPriceX96'], ex['tick'], ex['liquidity'])
        if state and gin == ein and gout == eout: cls[i] = 'c'
        elif state and gout == eout and gin < ein: cls[i] = 'in'
        elif state and gin == ein and gout != eout: cls[i] = 'out'
        else:
            cls[i] = 'other'
            if len(other) < 20: other.append({'op': i, 'block': where[0], 'log': where[1], 'status': a[0], 'state': [p, tk, liq],
                                              'event_state': [ex['sqrtPriceX96'], ex['tick'], ex['liquidity']], 'input': [gin, ein], 'output': [gout, eout]})
    st = V.Step(os.path.join(run_dir, 'pass1')); st.on_row = on_row
    res = st.run(ops, 'pass1')
    return cls, other, res


def main():
    run_dir, logs_path, last = sys.argv[1], sys.argv[2], int(sys.argv[3])
    os.makedirs(run_dir, exist_ok=True)
    logs = json.load(open(logs_path))
    ops1, expect, other, npos = book(logs, last)
    open(os.path.join(run_dir, 'ops-pass1.bin'), 'wb').write(b''.join(V.w(v) for op in ops1 for v in op))
    kinds = Counter(e[0] for e in expect)
    print(f'  book: {len(ops1)} ops {dict(kinds)}; other events {dict(other)}; positions {npos}; last block {last}', flush=True)
    cls, odd, res1 = classify(ops1, expect, run_dir)
    counts = Counter(cls.values())
    p1 = {k: res1[k] for k in ('compared', 'first_difference', 'out_of_domain_from', 'anvil_peak_rss_kb', 'repeats', 'seconds') if k in res1}
    print(f'  pass 1: swap classes {dict(counts)} (c: as the event; in: exact-in that used up its input; out: exact-out); '
          f'engine against v3-core {p1}; first unclassed {odd[:3]}', flush=True)
    if counts.get('other') or len(cls) != kinds['Swap']:
        json.dump({'pass1': p1, 'classes': dict(counts), 'unclassed': odd}, open(os.path.join(run_dir, 'v3hist.json'), 'w'), indent=1, default=str)
        print(f'RESULT FAIL: v3hist: {counts.get("other", 0)} swaps fit no class in pass 1; pass 2 not run', flush=True)
        return
    ops = book(logs, last, {i: m for i, m in cls.items() if m in ('in', 'out')})[0]
    open(os.path.join(run_dir, 'ops.bin'), 'wb').write(b''.join(V.w(v) for op in ops for v in op))
    red, one_unit, checked = [], [], Counter()

    def on_row(i, a, b):
        name, where, ex = expect[i]
        st = a[0]
        got0, got1 = sgn(V.word_at(a, 1)), sgn(V.word_at(a, 33))
        bad = []
        if st != 1: bad.append('refused on v3-core')
        elif name in ('Mint', 'Burn', 'Collect'):
            if (got0, got1) != (ex['amount0'], ex['amount1']): bad.append(f'amounts {got0}, {got1}; event {ex["amount0"]}, {ex["amount1"]}')
        elif name == 'Swap':
            p, tk, liq = V.word_at(a, 1 + 64), sgn(V.word_at(a, 1 + 96)), V.word_at(a, 1 + 128)
            if (p, tk, liq) != (ex['sqrtPriceX96'], ex['tick'], ex['liquidity']):
                bad.append(f'state {p}, {tk}, {liq}; event {ex["sqrtPriceX96"]}, {ex["tick"]}, {ex["liquidity"]}')
            gin, gout = (got0, got1) if ex['zeroForOne'] else (got1, got0)
            ein, eout = (ex['amount0'], ex['amount1']) if ex['zeroForOne'] else (ex['amount1'], ex['amount0'])
            if gin != ein: bad.append(f'input {gin}; event {ein}')
            if gout != eout:
                if abs(gout - eout) == 1: one_unit.append({'op': i, 'block': where[0], 'log': where[1], 'output': gout, 'event': eout})
                else: bad.append(f'output {gout}; event {eout}')
        checked[name] += 1
        if bad and len(red) < 50: red.append({'op': i, 'event': name, 'class': cls.get(i), 'block': where[0], 'log': where[1], 'what': bad})
        elif bad: red.append(None)

    st = V.Step(run_dir)
    st.on_row = on_row
    res = st.run(ops, 'hist')
    res['pass1'] = p1; res['classes'] = dict(counts)
    res['s4b'] = {'checked': dict(checked), 'red': len(red), 'first_red': [r for r in red if r][:20],
                  'one_unit_output': len(one_unit), 'one_unit_first': one_unit[:20]}
    res['book'] = {'ops': len(ops), 'kinds': dict(kinds), 'other_events': dict(other), 'positions': npos, 'last_block': last}
    json.dump(res, open(os.path.join(run_dir, 'v3hist.json'), 'w'), indent=1, default=str)
    s4a = res['first_difference'] is None and res['out_of_domain_from'] is None and res['compared'] == len(ops)
    s4b = not red and sum(checked.values()) == len(ops)
    print('  ' + json.dumps({k: v for k, v in res.items() if k not in ('s4b',)}, default=str)[:1500], flush=True)
    print(f'  S4-b: {dict(checked)}; red {len(red)}; output 1 unit off {len(one_unit)}; first red {[r for r in red if r][:3]}', flush=True)
    print(f'RESULT {"PASS" if s4a and s4b else "FAIL"}: v3hist: S4-a {"green" if s4a else "red"} ({res["compared"]} of {len(ops)} ops compared), '
          f'S4-b {"green" if s4b else "red"} ({len(red)} red, {len(one_unit)} outputs 1 unit off); swap classes {dict(counts)}; anvil peak {res["anvil_peak_rss_kb"]} KB', flush=True)


if __name__ == '__main__':
    main()
