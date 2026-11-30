"""Part B step 3 (docs/TESTS.md): 1,000,000 generated operations on one pool,
the engine harness (the engine's own Pool module) against v3-core on anvil, compared after every operation.

  python3 test/py/v3gen.py <run_dir> <fee> <seed> <n>

The book is generated a chunk (v3step.K operations) at a time. Each chunk is aimed at the pool as v3-core left it after
the chunk before (its last row's price and tick), and the generator's own record of positions and initialized ticks is
updated from v3-core's status for each operation, so a refused operation changes nothing in it. Operations that need
the exact current price (a limit at it, or one unit past it) are put first in a chunk. The whole book is written to
<run_dir>/ops.bin as it goes, so it can be replayed with `v3step.py <run_dir> ops <run_dir>/ops.bin`.
The adversarial classes are counted in <run_dir>/v3gen.json. Pass: 0 differences on every operation, and no operation
outside the exchange's domain (a v3-core balance reaching 2^127 means the generator's bounds are wrong: red)."""
import json, os, random, resource, sys, time
from collections import Counter
sys.path.insert(0, os.path.dirname(__file__))
import v3ref as R
import v3step as V
from pic import Pic, leb, ret_blob

MAX128 = (1 << 128) - 1
SPACING = {500: 10, 3000: 60, 10000: 200}
POSITION_BOUND = 2000   # positions with liquidity, so at most 4,000 initialized ticks (each op's row at most ~640 KB)


class Gen:
    def __init__(self, fee, seed):
        self.rng = random.Random(seed)
        self.fee, self.sp = fee, SPACING[fee]
        self.lo_u = -(887272 // self.sp) * self.sp; self.hi_u = -self.lo_u
        t0 = self.rng.randint(-50000, 50000) // self.sp * self.sp + self.rng.choice([0, self.sp // 2])
        self.sqrtP, self.tick = R.getSqrtRatioAtTick(t0), t0
        self.pos = {}            # id -> [lower, upper, liquidity], as v3-core confirmed
        self.ticks = Counter()   # initialized ticks: boundaries of positions with liquidity
        self.next_id = 1
        self.live, self.live_at = [], {}   # positions with liquidity, as v3-core confirmed (a list for O(1) choice)
        self.classes = Counter()
        self.tick_range = (t0, t0)   # the lowest and highest tick seen at a chunk's end

    # ── helpers ──
    def al(self, t): return max(self.lo_u, min(self.hi_u, t // self.sp * self.sp))

    def amount_L(self, lo, hi):
        r = self.rng.random()
        if r < 0.15: L = self.rng.randint(1, 1000); self.classes['mint dust'] += 1
        elif r < 0.85: L = int(10 ** self.rng.uniform(6, 20)); self.classes['mint typical'] += 1
        else: L = int(10 ** self.rng.uniform(20, 22)); self.classes['mint large'] += 1
        # the exchange's domain (balances below 2^127): the most of each token the position can ever hold (all token0
        # with the price below its range, all token1 above it) is kept at or below 2^90, so that the pool's balances,
        # the sum of the positions' holdings and fees, stay far inside 2^127 over the whole book
        sa, sb = R.getSqrtRatioAtTick(lo), R.getSqrtRatioAtTick(hi)
        most = max(-(-L * (sb - sa) * (1 << 96) // (sa * sb)), -(-L * (sb - sa) >> 96))
        if most > 1 << 90:
            L = max(1, L * (1 << 90) // most); self.classes['mint scaled to the bound'] += 1
        return L

    def range_(self):
        sp, t = self.sp, self.al(self.tick)
        k = lambda: self.rng.randint(1, 40)
        c = self.rng.random()
        if c < 0.08: name, lo, hi = 'full range', self.lo_u, self.hi_u
        elif c < 0.20: name, lo, hi = 'one spacing at the price', t, t + sp
        elif c < 0.26: name, lo, hi = 'lowest ticks', self.lo_u, self.lo_u + sp * k()
        elif c < 0.32: name, lo, hi = 'highest ticks', self.hi_u - sp * k(), self.hi_u
        elif c < 0.50 and self.ticks:
            b = self.rng.choice(list(self.ticks))
            name = 'shares a boundary'
            lo, hi = (b, b + sp * k()) if self.rng.random() < 0.5 else (b - sp * k(), b)
        elif c < 0.75: name, lo, hi = 'straddles the price', t - sp * k(), t + sp * k()
        elif c < 0.875: a = k(); name, lo, hi = 'below the price', t - sp * (a + k()), t - sp * a
        else: a = k(); name, lo, hi = 'above the price', t + sp * a, t + sp * (a + k())
        lo, hi = max(self.lo_u, lo), min(self.hi_u, hi)
        if lo >= hi: name, lo, hi = 'full range', self.lo_u, self.hi_u
        return name, lo, hi

    def swap_amount(self):
        r = self.rng.random()
        if r < 0.01: self.classes['swap amount 0'] += 1; return 0
        if r < 0.11: self.classes['swap dust'] += 1; a = self.rng.randint(1, 1000)
        elif r < 0.85: self.classes['swap typical'] += 1; a = int(10 ** self.rng.uniform(3, 20))
        else: self.classes['swap large'] += 1; a = int(10 ** self.rng.uniform(20, 26))
        if self.rng.random() < 0.3: self.classes['exact-out'] += 1; return -a
        self.classes['exact-in'] += 1; return a

    def limit(self, z, first):
        r = self.rng.random()
        if first and r < 0.04:
            self.classes['limit at the current price'] += 1; return self.sqrtP
        if first and r < 0.08:
            self.classes['limit one unit past the price'] += 1; return self.sqrtP - 1 if z else self.sqrtP + 1
        if r < 0.11:
            self.classes['limit on the wrong side'] += 1
            return min(R.MAX_SQRT_RATIO - 1, self.sqrtP + 1 + self.rng.randint(0, 10 ** 6)) if z else max(R.MIN_SQRT_RATIO + 1, self.sqrtP - 1 - self.rng.randint(0, 10 ** 6))
        if r < 0.30 and self.ticks:
            side = sorted(t for t in self.ticks if (t < self.tick if z else t > self.tick))
            if side:
                self.classes['limit at an initialized tick'] += 1
                return R.getSqrtRatioAtTick(side[-min(len(side), self.rng.randint(1, 5))] if z else side[min(len(side), self.rng.randint(1, 5)) - 1])
        if r < 0.50:
            self.classes['limit at the extreme'] += 1
            return R.MIN_SQRT_RATIO + 1 if z else R.MAX_SQRT_RATIO - 1
        # a limit up to 20,000 ticks away: swaps that cross many ticks and stop inside the range
        self.classes['limit up to 20,000 ticks away'] += 1
        k = self.rng.randint(1, 20000)
        return R.getSqrtRatioAtTick(max(R.MIN_TICK + 1, self.tick - k) if z else min(R.MAX_TICK - 1, self.tick + k))

    # ── one chunk ──
    def set_live(self, i, on):
        if on and i not in self.live_at: self.live_at[i] = len(self.live); self.live.append(i)
        elif not on and i in self.live_at:
            k = self.live_at.pop(i); last = self.live.pop()
            if last != i: self.live[k] = last; self.live_at[last] = k

    def chunk(self, n):
        """n operations, each with the effect to apply if v3-core accepts it"""
        out = []
        new_ids, burned = 0, set()
        for j in range(n):
            r = self.rng.random()
            first = j == 0
            if (r < 0.17 or not self.pos) and self.live and len(self.live) - len(burned) + new_ids >= POSITION_BOUND:
                # the position bound (docs/TESTS.md, "Part B step 3, run 3"): a mint becomes burning all of a live position
                i = self.live[self.rng.randrange(len(self.live))]
                if i not in burned:
                    lo, hi, L = self.pos[i]; burned.add(i); self.classes['burn: all (position bound)'] += 1
                    out.append(((1, i, lo, hi, L, 0, 0), ('burn', i, L))); continue
            if r < 0.17 or not self.pos:                               # mint
                if self.pos and self.rng.random() < 0.3:
                    i = self.rng.choice(list(self.pos)); lo, hi, _ = self.pos[i]; name = 'mint more on a position'
                else:
                    i = self.next_id; self.next_id += 1; new_ids += 1; name, lo, hi = self.range_()
                L = self.amount_L(lo, hi); self.classes[f'mint: {name}'] += 1
                out.append(((0, i, lo, hi, L, 0, 0), ('mint', i, lo, hi, L)))
            elif r < 0.31:                                             # burn
                live = [i for i, p in self.pos.items() if p[2] > 0]
                c = self.rng.random()
                if c < 0.02 or not live:
                    i = self.next_id + 10 ** 6; lo, hi = self.range_()[1:]; self.classes['burn: no such position'] += 1
                    out.append(((1, i, lo, hi, self.rng.randint(0, 10 ** 6), 0, 0), None)); continue
                i = self.rng.choice(live); lo, hi, L = self.pos[i]
                if c < 0.05: a = L + self.rng.randint(1, 10 ** 6); self.classes['burn: more than held'] += 1
                elif c < 0.15: a = 0; self.classes['burn: zero (poke)'] += 1
                elif c < 0.55: a = L; self.classes['burn: all'] += 1
                else: a = self.rng.randint(1, max(1, L - 1)); self.classes['burn: part'] += 1
                out.append(((1, i, lo, hi, a, 0, 0), ('burn', i, a)))
            elif r < 0.38:                                             # collect
                i = self.rng.choice(list(self.pos)); lo, hi, _ = self.pos[i]
                c = self.rng.random()
                if c < 0.6: x, y = MAX128, MAX128; self.classes['collect: all'] += 1
                elif c < 0.9: x, y = self.rng.randint(0, 10 ** 12), self.rng.randint(0, 10 ** 12); self.classes['collect: part'] += 1
                else: x, y = 0, 0; self.classes['collect: zero'] += 1
                out.append(((2, i, lo, hi, 0, x, y), None))
            elif r < 0.99:                                             # swap or quote
                kind = 3 if r < 0.82 else 4
                z = self.rng.random() < 0.5
                self.classes['quote' if kind == 4 else 'swap'] += 1
                out.append(((kind, int(z), 0, 0, self.swap_amount(), self.limit(z, first), 0), None))
            else:                                                      # an invalid range
                i = self.next_id; self.next_id += 1
                t = self.al(self.tick)
                lo, hi = (t + self.sp, t) if self.rng.random() < 0.5 else (t + 1, t + self.sp * 3)
                self.classes['invalid range'] += 1
                out.append(((0, i, lo, hi, 10 ** 6, 0, 0), None))
        return out

    def confirm(self, effects, rows):
        """apply each operation's effect when v3-core accepted it, then take its price and tick"""
        for eff, row in zip(effects, rows):
            if eff is None or row[0] != 1: continue
            if eff[0] == 'mint':
                _, i, lo, hi, L = eff
                p = self.pos.setdefault(i, [lo, hi, 0])
                if p[2] == 0 and L > 0: self.ticks[lo] += 1; self.ticks[hi] += 1
                p[2] += L
                self.set_live(i, p[2] > 0)
            else:
                _, i, a = eff
                p = self.pos[i]
                if a and p[2] - a == 0:
                    for t in (p[0], p[1]):
                        self.ticks[t] -= 1
                        if self.ticks[t] == 0: del self.ticks[t]
                p[2] -= a
                self.set_live(i, p[2] > 0)
        last = rows[-1]
        self.sqrtP = V.word_at(last, 1 + 32 * 2)
        tk = V.word_at(last, 1 + 32 * 3); self.tick = tk - (1 << 256) if tk >= 1 << 255 else tk
        self.tick_range = (min(self.tick_range[0], self.tick), max(self.tick_range[1], self.tick))


def main():
    run_dir, fee, seed, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
    os.makedirs(run_dir, exist_ok=True)
    g = Gen(fee, seed)
    st = V.Step(run_dir)
    an = V.Anvil(run_dir, f'gen{fee}')
    book = open(os.path.join(run_dir, 'ops.bin'), 'wb')
    cid = None
    res = {'fee': fee, 'seed': seed, 'ops': n, 'compared': 0, 'first_difference': None, 'out_of_domain_from': None,
           'v3core_reverted': 0, 'chunk': V.K}
    t = time.time()
    try:
        addr = an.send(None, st.code)['contractAddress']
        cid = st.pic.install(V.WASM)
        done = 0
        pending = [((9, fee, 0, 0, 0, g.sqrtP, 6), None), ((0, 0, g.lo_u, g.hi_u, 10 ** 18, 0, 0), ('mint', 0, g.lo_u, g.hi_u, 10 ** 18))]
        while done < n:
            items = pending + g.chunk(min(V.K, n - done) - len(pending)); pending = []
            ops = [o for o, _ in items]
            blob = b''.join(V.w(v) for op in ops for v in op); book.write(blob)
            sol = st.oracle_chunk(an, addr, blob, done)
            mo = V.engine_rows(st.pic, cid, done, blob)
            if len(mo) != len(sol): raise RuntimeError(f'chunk at {done}: engine gave {len(mo)} rows, v3-core {len(sol)}')
            for j, (a, b) in enumerate(zip(sol, mo)):
                i = done + j
                if max(V.word_at(a, 1 + 32 * 22), V.word_at(a, 1 + 32 * 23)) >= V.RESERVE_CAP: res['out_of_domain_from'] = i; break
                res['v3core_reverted'] += a[0] != 1
                d = V.first_diff(a, b); res['compared'] += 1
                if d:
                    res['first_difference'] = {'op_index': i, 'op': [str(x) for x in ops[j]], 'word': d[0], 'v3_core': str(d[1]), 'engine': str(d[2])}
                    print(f'  DIFF fee {fee} op {i} {ops[j][:5]}: {d[0]}: v3-core {d[1]}, engine {d[2]}', flush=True); break
            if res['first_difference'] or res['out_of_domain_from'] is not None: break
            g.confirm([e for _, e in items], sol)
            done += len(ops)
            if (done // V.K) % 250 == 0: print(f'  fee {fee}: {done} of {n} compared ({time.time() - t:.0f}s); positions {len(g.pos)}, ticks {len(g.ticks)}', flush=True)
    finally:
        book.close()
        try: res['repeats'] = V.repeats(st.pic, cid)
        except Exception as x: res['repeats'] = f'not read: {str(x)[:80]}'
        res['anvil_peak_rss_kb'] = an.stop()
        res['driver_peak_rss_kb'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        res['seconds'] = round(time.time() - t)
        res['positions_live'] = len(g.live); res['positions'] = len(g.pos); res['initialized_ticks'] = len(g.ticks); res['tick_range_at_chunk_ends'] = g.tick_range
        res['classes'] = dict(sorted(g.classes.items()))
        json.dump(res, open(os.path.join(run_dir, 'v3gen.json'), 'w'), indent=1)
    ok = res['first_difference'] is None and res['out_of_domain_from'] is None and res['compared'] == n
    print('  ' + json.dumps({k: v for k, v in res.items() if k != 'classes'}), flush=True)
    print(f'RESULT {"PASS" if ok else "FAIL"}: v3gen fee {fee} seed {seed}: {res["compared"]} of {n} ops compared, '
          f'{res["v3core_reverted"]} refused on both sides; anvil peak {res["anvil_peak_rss_kb"]} KB', flush=True)


if __name__ == '__main__':
    main()
