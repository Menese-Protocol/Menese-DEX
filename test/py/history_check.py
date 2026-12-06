"""Kept price history checks, shared by gate 1 and test/py/a43_history.py.
  all_steps(e, pid)        every swap row of a pool, read through swapsPage, following its archive redirects
  candles_from_log(rows)   the hourly and daily candles recomputed from the rows, as the exchange defines them
  stored_candles(e, pid)   the candles the exchange holds (closed rows, then the open bucket)
  check(e)                 for every pool: the recomputed candles equal the stored ones; returns (findings, info)"""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from xc import *

PERIODS = {'hour': 3_600, 'day': 86_400}


def variant(v):
    return next(iter(v)) if isinstance(v, dict) else v


def archive_page(e, canister, pid, after, take):
    c = Principal.from_str(canister) if isinstance(canister, str) else canister
    return e.q(c, 'swapsPage', (Nat, pid), (Opt(Nat), [] if after is None else [after]), (Nat, take))


def all_steps(e, pid, take=1_000):
    rows, after, hops = [], None, 0
    while True:
        p = e.q(e.x, 'swapsPage', (Nat, pid), (Opt(Nat), [] if after is None else [after]), (Nat, take))
        if p['archive']:
            got = archive_page(e, p['archive'][0], pid, after, take)
            hops += 1
            if not got: raise AssertionError(f'pool {pid}: archive {p["archive"][0]} returned no rows after {after}')
            rows += got; after = got[-1]['seq']; continue
        if not p['rows']: return rows, hops
        rows += p['rows']; after = p['rows'][-1]['seq']


def candles_from_log(rows, period):
    sec = PERIODS[period]
    out = []
    for r in rows:
        start = (r['time'] // 10 ** 9) // sec * sec
        px = {'sqrtPriceX96': r['sqrtPriceX96'], 'tick': r['tick']}
        if out and out[-1]['start'] == start:
            c = out[-1]
            c['swaps'] += 1
            if px['sqrtPriceX96'] > c['high']['sqrtPriceX96']: c['high'] = px
            if px['sqrtPriceX96'] < c['low']['sqrtPriceX96']: c['low'] = px
            c['close'] = px
            for k in ('in0', 'in1', 'fee0', 'fee1'): c[k] += r[k]
            c['reserve0'], c['reserve1'] = r['reserve0'], r['reserve1']
        else:
            out.append({'start': start, 'swaps': 1, 'open': px, 'high': px, 'low': px, 'close': px, 'in0': r['in0'], 'in1': r['in1'],
                        'fee0': r['fee0'], 'fee1': r['fee1'], 'reserve0': r['reserve0'], 'reserve1': r['reserve1']})
    return out


def stored_candles(e, pid, period):
    out, frm = [], None
    while True:
        page = e.q(e.x, 'candlesPage', (Nat, pid), (Var({'hour': Types.Null, 'day': Types.Null}), {period: None}), (Opt(Nat64), [] if frm is None else [frm]), (Nat, 1_000))
        new = [c for c in page if not out or c['start'] > out[-1]['start']]
        if not new: return out
        out += new
        if not new[-1]['seq']: return out           # the open bucket ends the list
        frm = new[-1]['start'] + 1


KEYS = ('start', 'swaps', 'open', 'high', 'low', 'close', 'in0', 'in1', 'fee0', 'fee1', 'reserve0', 'reserve1')


def check(e, pools=None):
    findings, info = [], {'pools': 0, 'rows': 0, 'candles': 0, 'archive_hops': 0}
    for p in (pools if pools is not None else [x['id'] for x in e.q(e.x, 'listPools')]):
        rows, hops = all_steps(e, p)
        info['pools'] += 1; info['rows'] += len(rows); info['archive_hops'] += hops
        if [r['seq'] for r in rows] != list(range(len(rows))): findings.append(f'pool {p}: seqs not 0..{len(rows) - 1}')
        if any(r['pool'] != p for r in rows): findings.append(f'pool {p}: a row of another pool')
        for period in PERIODS:
            want = candles_from_log(rows, period)
            have = stored_candles(e, p, period)
            info['candles'] += len(have)
            if len(want) != len(have): findings.append(f'pool {p} {period}: {len(have)} candles stored, {len(want)} from the log'); continue
            for w, h in zip(want, have):
                d = [k for k in KEYS if w[k] != h[k]]
                if d: findings.append(f'pool {p} {period} candle at {w["start"]}: {d[0]} stored {h[d[0]]} from the log {w[d[0]]}'); break
    return findings, info
