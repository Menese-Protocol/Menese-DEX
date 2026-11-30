"""SO-8, from the old builds (docs/TESTS.md): gate 9 with S as the target from a source build.
Every stage of test/py/upgrade.py runs as written, with the exchange installed from XC_FROM and each upgrade going to
XC_WASM (S). Added after each upgrade: every pool has its ring seeded (standingRing has at least one observation).
Added at the end of each stage, after its own checks: once one window has passed, getAverage answers for every pool.
  XC_FROM=<source wasm> XC_WASM=<S wasm> python3 test/py/standing_upgrade.py <run_dir>"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
import xc
import upgrade as U
from standingx import ring, average

SRC, DST = os.environ['XC_FROM'], os.environ['XC_WASM']
found = []
_init, _up = xc.Env.__init__, xc.Env.stop_upgrade_start


def init(self, ntokens=2, users=(), fee=10_000, exchange_wasm=None):
    _init(self, ntokens, users, fee, exchange_wasm or SRC)


def up(self, wasm=None, max_rounds=400):
    k = _up(self, DST, max_rounds)
    for p in self.q(self.x, 'listPools'):
        if not ring(self, p['id']): found.append(f'pool {p["id"]}: no ring after the upgrade from {os.path.basename(SRC)}')
    self.upgraded = True
    return k


xc.Env.__init__, xc.Env.stop_upgrade_start = init, up
_finish = U.finish


def finish(e, pid, name, asks, extra=None):
    if name == 'settings pending' and extra is not None:
        # the sweeper applies a due setting; after an upgrade to another module the timers first run a replica round
        # or two after (to S, two rounds after the stage's time jump), so the stage's own check reads once no setting
        # is pending, or after 10 rounds with the clock held (docs/TESTS.md, the SO-8-from corrections)
        own = extra
        def extra():
            for _ in range(10):
                if not e.q(e.x, 'getPendingSettings'): break
                e.run(1)
            return own()
    res = _finish(e, pid, name, asks, extra)
    if getattr(e, 'upgraded', False):
        w = e.q(e.x, 'getStandingSettings')['current']['standingAvgWindowSec']
        e.p.advance_time((w + 1) * 10 ** 9); e.run(4)
        for p in e.q(e.x, 'listPools'):
            if average(e, p['id']) is None: res['proof1'].append(f'pool {p["id"]}: no average {w + 1} s after the upgrade')
    else: res['proof1'].append('the stage did not upgrade')
    res['proof1'] += found; found.clear()
    return res


U.finish = finish
# the stage that upgrades during a clear pass builds its state on the source's per-pool clears (meters.clears);
# a source without them (no clearOne in its module) cannot reach that state, and the stage is reported as such
NO_PASS = b'clearOne' not in open(SRC, 'rb').read()
if NO_PASS: U.STAGES = [f for f in U.STAGES if f is not U.stage_during_pass]

if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time(); rep = []
    for f in U.STAGES:
        try: r = f()
        except Exception as ex:
            import traceback; traceback.print_exc()
            r = {'stage': '?', 'proof1': [f'exception {type(ex).__name__}: {str(ex)[:300]}'], 'proof2': ['not run']}
        rep.append(r)
        print(('PASS ' if not r['proof1'] and not r['proof2'] else 'FAIL ') + r['stage'], {k: v for k, v in r.items() if k not in ('stage',)}, flush=True)
    n = sum(1 for r in rep if not r['proof1'] and not r['proof2'])
    na = ['upgrade during a clear pass: not applicable, the source has no per-pool clears'] if NO_PASS else []
    for x in na: print('NOT APPLICABLE ' + x, flush=True)
    print(f'RESULT {n} of {len(rep)} stages from {os.path.basename(SRC)} to {os.path.basename(DST)}{", " + str(len(na)) + " not applicable" if na else ""}  ({time.time() - t:.0f}s)')
    json.dump({'pass': n == len(rep), 'from': SRC, 'to': DST, 'stages': rep, 'not applicable': na}, open(os.path.join(run_dir, 'upgrade.json'), 'w'), indent=1, default=str)
