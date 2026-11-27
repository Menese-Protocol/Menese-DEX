"""Trace recorder for trace validation (proofs/tla/JournalTrace.tla).

Attached to an Env when XC_TRACE=<dir> is set (xc.py). After every update call the test makes through Env.call
and every Env.run, it reads each open item's state (getPulls for pulls, getRow for legs) and the number of
ledger blocks carrying the item's memo, and appends a line to <dir>/trace-<pid>-<n>.jsonl when either changed.
Reads only queries; the sender the test had set is restored after each read.

Line format: {"item": "pull:<id>" | "leg:<id>", "token": <text>, "t": <seconds, replica time>,
              "raw": <the state text>, "applied": <blocks with the memo>}
The first line of a file is {"settings": getSettings(), "exchange": <id>}.
"""
import itertools, json, os

from xc import Nat

PULL, PAY = 0x50, 0x4C
_seq = itertools.count()


class Tracer:
    def __init__(self, e, out_dir):
        self.e = e
        os.makedirs(out_dir, exist_ok=True)
        self.path = os.path.join(out_dir, f'trace-{os.getpid()}-{next(_seq)}.jsonl')
        self.f = open(self.path, 'a')
        self.rows = set()          # row ids that have an item not yet final, or a claim (a claim can be taken again)
        self.next_id = 0           # ids below this were probed with getRow
        self.last = {}             # item -> (raw state, applied)
        self.memos = {}            # (kind, id) -> number of blocks
        self.seen_blocks = {}      # ledger text -> blocks read so far
        self.busy = False
        self.skipped = 0           # samples skipped because a canister was not running (stopped for an upgrade)
        try: settings = self._q(e.x, 'getSettings')
        except Exception: settings = None   # a build from before the settings module
        self.f.write(json.dumps({'exchange': e.xs, 'settings': settings}, default=str) + '\n')

    def _q(self, cid, m, *tv):
        p = self.e.p
        sender = p.sender
        try: return self.e.q(cid, m, *tv)
        finally: p.sender = sender

    def _ledgers(self):
        return list(self.e.ledgers) + list(getattr(self.e, 'launch_ledgers', {}))

    def _read_blocks(self):
        from blockcheck import val
        for l in self._ledgers():
            key = l.to_str()
            m = 'icrc3_get_blocks_q' if key in {x.to_str() for x in self.e.ledgers} else 'icrc3_get_blocks'
            from xc import GetBlocks
            n = self._q(l, m, (GetBlocks, [{'start': 0, 'length': 0}]))['log_length']
            s0 = self.seen_blocks.get(key, 0)
            while s0 < n:
                got = self._q(l, m, (GetBlocks, [{'start': s0, 'length': min(1000, n - s0)}]))['blocks']
                if not got: raise AssertionError(f'ledger {key[:5]}: no blocks returned from {s0} of {n}')
                for b in got:
                    memo = val(b['block']).get('tx', {}).get('memo')
                    if memo and len(memo) == 11 and memo[:2] == b'MX':
                        k = (memo[2], int.from_bytes(memo[3:], 'big'))
                        self.memos[k] = self.memos.get(k, 0) + 1
                s0 += len(got)
                self.seen_blocks[key] = s0   # page by page: a read that fails on a following page never counts these again

    @staticmethod
    def _final(kind, raw):
        if kind == 'pull': return raw.startswith('credited') or raw.startswith('failed')
        return raw.startswith('paid') or raw.startswith('merged') or raw.startswith('returned')

    def snap(self):
        if self.busy: return
        self.busy = True
        try:
            e = self.e
            t = e.now() // 10 ** 9
            n = self._q(e.x, 'rowCount')
            for i in range(self.next_id, n):
                if self._q(e.x, 'getRow', (Nat, i)): self.rows.add(i)
            self.next_id = n
            self._read_blocks()
            keep = set()
            for rid in sorted(self.rows):
                r = self._q(e.x, 'getRow', (Nat, rid))
                if not r: continue
                items = [('pull', p['id'], p['token'], p['state']) for p in self._q(e.x, 'getPulls', (Nat, rid))]
                items += [('leg', g['id'], g['token'], g['state']) for g in r[0]['legs']]
                for kind, iid, tok, raw in items:
                    name = f'{kind}:{iid}'
                    applied = self.memos.get((PULL if kind == 'pull' else PAY, iid), 0)
                    if self.last.get(name) != (raw, applied):
                        self.last[name] = (raw, applied)
                        self.f.write(json.dumps({'item': name, 'token': tok.to_str(), 't': t, 'raw': raw, 'applied': applied}) + '\n')
                    if not self._final(kind, raw): keep.add(rid)
            self.rows = keep
            self.f.flush()
        except ValueError as x:
            # a canister stopped by the test (an upgrade) rejects queries; this sample is skipped and the next call
            # or run samples again. Any other rejection is raised as before.
            if 'is not running' not in str(x) and 'CanisterStopp' not in str(x): raise
            self.skipped += 1
            with open(self.path + '.skipped', 'w') as g: g.write(f'{self.skipped}\n')
        finally:
            self.busy = False


def attach(e, out_dir):
    tr = Tracer(e, out_dir)
    call, run = e.call, e.run
    def traced_call(*a, **k):
        try: return call(*a, **k)
        finally: tr.snap()
    def traced_run(*a, **k):
        try: return run(*a, **k)
        finally: tr.snap()
    e.call, e.run = traced_call, traced_run
    e.tracer = tr
    return tr
