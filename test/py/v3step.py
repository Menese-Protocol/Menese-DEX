"""Part B step 1 (docs/TESTS.md): the engine against v3-core, compared after every op.

  python3 test/py/v3step.py <run_dir> ops <ops.bin> [<ops.bin> ...]        replay saved op files (S1-a)
  python3 test/py/v3step.py <run_dir> flip <ops.bin> <op> <word>             S1-d: the comparator, given one changed word
                                                                            in the engine's row of <op>, must stop there
As a module: Step(run_dir).run(ops, name) -> result, used by gate3.py and the scale runs.

The oracle is v3-core (unmodified) on anvil, through oracle/src/PoolOracleStep.sol: one chunk of K ops per
transaction, one Row log per op, the pool state carried from transaction to transaction. anvil runs under
ulimit -v 24 GB with /usr/bin/time -v (its peak RSS is written), and with --prune-history so its memory does not
grow with the blocks. The engine is test/harness/PoolStep.mo (the engine's own Pool module) on PocketIC, the same
chunks, its state carried in the canister. Each op's row (status, amounts, price, tick, liquidity, fee growth, the
DAO part, the op's position, its two range ticks, the pool's balances) and its crossed ticks are compared word for
word; the first difference stops the run and names the op, the word and both values.
Rows from the first op whose pool balance reaches 2^127 on v3-core are outside the exchange's domain
(Pool.RESERVE_CAP: the exchange refuses reserves at or above 2^127); the run stops comparing there and says so."""
import json, threading, os, resource, socket, subprocess, sys, time
import urllib.request
sys.path.insert(0, os.path.dirname(__file__))
from pic import Pic, leb, ret_blob, ret_nat

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
ANVIL = os.path.join(ROOT, 'oracle/foundry/bin/anvil')
ART = os.path.join(ROOT, '.tmp/forge-out/PoolOracleStep.sol/PoolOracleStep.json')
WASM = os.environ.get('V3STEP_WASM') or os.path.join(ROOT, '.build/pool_step-SK.wasm')   # the stepAt build (docs/TESTS.md, "gate3-SK-run1")
CAP_KB = 67108864            # 64 GB of address space for anvil
RSS_CAP_KB = 25165824        # 24 GB resident: the memory guard kills anvil above it
K = int(os.environ.get('V3STEP_CHUNK', '200'))
ROW = 769
M = 1 << 256
RESERVE_CAP = 1 << 127
NAMES = ['status/amount0', 'amount1', 'sqrtPriceX96', 'tick', 'liquidity', 'feeGrowthGlobal0', 'feeGrowthGlobal1', 'dao0', 'dao1',
         'position liquidity', 'position feeGrowthInside0Last', 'position feeGrowthInside1Last', 'position owed0', 'position owed1',
         'tickA gross', 'tickA net', 'tickA out0', 'tickA out1', 'tickB gross', 'tickB net', 'tickB out0', 'tickB out1',
         'balance0 / reserve0', 'balance1 / reserve1']
TICK_NAMES = ['tick', 'gross', 'net', 'out0', 'out1']


def w(v): return (v % M).to_bytes(32, 'big')
def word_at(b, i): return int.from_bytes(b[i:i + 32], 'big')


def free_port():
    s = socket.socket(); s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p


def split_rows(blob):
    """rows of the step format: 769 bytes, a count word, then 160 bytes per crossed tick"""
    out, i = [], 0
    while i < len(blob):
        n = word_at(blob, i + ROW)
        end = i + ROW + 32 + 160 * n
        out.append(blob[i:end]); i = end
    return out


def first_diff(a, b):
    """(where, oracle value, engine value) of the first word that differs, or None"""
    if a[0] != b[0]: return ('status', a[0], b[0])
    for k in range(24):
        x, y = word_at(a, 1 + 32 * k), word_at(b, 1 + 32 * k)
        if x != y: return (NAMES[k] if k else 'amount0', x, y)
    na, nb = word_at(a, ROW), word_at(b, ROW)
    if na != nb: return ('crossed ticks count', na, nb)
    for j in range(na):
        for k in range(5):
            x, y = word_at(a, ROW + 32 + 160 * j + 32 * k), word_at(b, ROW + 32 + 160 * j + 32 * k)
            if x != y: return (f'crossed tick {j} {TICK_NAMES[k]}', x, y)
    if len(a) != len(b): return ('row length', len(a), len(b))
    return None


class Anvil:
    def __init__(self, run_dir, name):
        self.port = free_port()
        self.time_file = os.path.join(run_dir, f'anvil-{name}.time')
        # MALLOC_ARENA_MAX=2 (docs/TESTS.md, "Part B step 3, run 4"): the cap is on address space, and glibc's per-thread
        # arenas reserve address space that is never resident
        cmd = (f'ulimit -v {CAP_KB}; export MALLOC_ARENA_MAX=2; exec /usr/bin/time -v -o {self.time_file} {ANVIL} --port {self.port} --silent --prune-history '
               f'--disable-code-size-limit --disable-block-gas-limit --hardfork cancun')
        self.proc = subprocess.Popen(['bash', '-c', cmd], stdout=subprocess.DEVNULL, stderr=open(os.path.join(run_dir, f'anvil-{name}.err'), 'w'))
        self.url = f'http://127.0.0.1:{self.port}'
        for _ in range(200):
            try: self.rpc('eth_chainId', []); break
            except Exception: time.sleep(0.1)
        else: raise RuntimeError('anvil did not answer')
        self.acct = self.rpc('eth_accounts', [])[0]
        self.run_dir, self.name = run_dir, name
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self):
        """anvil's resident memory is read every second; above RSS_CAP_KB it is killed and the
        reading is written to anvil-<name>.rss-kill"""
        pid = None
        while self.proc.poll() is None:
            if pid is None:
                kids = subprocess.run(['pgrep', '-P', str(self.proc.pid)], capture_output=True, text=True).stdout.split()
                pid = int(kids[0]) if kids else None
            if pid is not None:
                try:
                    rss = next(int(l.split()[1]) for l in open(f'/proc/{pid}/status') if l.startswith('VmRSS:'))
                except Exception:
                    rss = 0
                if rss > RSS_CAP_KB:
                    open(os.path.join(self.run_dir, f'anvil-{self.name}.rss-kill'), 'w').write(f'VmRSS {rss} KB > {RSS_CAP_KB} KB at {time.time():.0f}\n')
                    try: os.kill(pid, 9)
                    except Exception: pass
                    return
            time.sleep(1)

    def rpc(self, m, params):
        req = urllib.request.Request(self.url, data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': m, 'params': params}).encode(),
                                     headers={'Content-Type': 'application/json'})
        r = json.loads(urllib.request.urlopen(req, timeout=600).read())
        if 'error' in r: raise RuntimeError(f'{m}: {r["error"]}')
        return r['result']

    def send(self, to, data):
        tx = {'from': self.acct, 'data': '0x' + data.hex(), 'gas': hex(30_000_000_000)}
        if to: tx['to'] = to
        h = self.rpc('eth_sendTransaction', [tx])
        # anvil mines after the call returns: the receipt is polled for (a chunk of 200 ops can take seconds)
        rc, t0 = None, time.time()
        while rc is None and time.time() - t0 < 1800:
            rc = self.rpc('eth_getTransactionReceipt', [h])
            if rc is None: time.sleep(0.05)
        if rc is None or rc['status'] != '0x1': raise RuntimeError(f'transaction failed: {rc}')
        return rc

    def stop(self):
        # the anvil process is the child of bash's exec of time: stop time's child, then wait for time to write
        try:
            kids = subprocess.run(['pgrep', '-P', str(self.proc.pid)], capture_output=True, text=True).stdout.split()
            for k in kids: os.kill(int(k), 15)
        except Exception: pass
        try: self.proc.wait(timeout=30)
        except Exception: self.proc.kill()
        peak = None
        try:
            for line in open(self.time_file):
                if 'Maximum resident set size' in line: peak = int(line.split(':')[1])
        except Exception: pass
        return peak


class Step:
    def __init__(self, run_dir, pic=None):
        self.run_dir = run_dir; os.makedirs(run_dir, exist_ok=True)
        self.pic = pic or Pic()
        a = json.load(open(ART))
        self.code = bytes.fromhex(a['bytecode']['object'][2:])
        self.sel = bytes.fromhex(a['methodIdentifiers']['stepChunk(bytes,uint256)'])
        self.on_row = None   # on_row(i, v3-core row, engine row), called for every op compared

    def oracle_chunk(self, an, addr, chunk, base):
        data = self.sel + w(64) + w(base) + w(len(chunk)) + chunk + bytes((-len(chunk)) % 32)
        rc = an.send(addr, data)
        rows = {}
        for lg in rc['logs']:
            if lg['address'].lower() != addr.lower(): continue
            i = int(lg['topics'][1], 16); d = bytes.fromhex(lg['data'][2:])
            n = word_at(d, 32); rows[i] = d[64:64 + n]
        return [rows[base + j] for j in range(len(chunk) // 224)]

    def run(self, ops, name, flip=None, stop_on_diff=True):
        """ops: list of 7-tuples. Returns a dict with compared, first_difference, out_of_domain_from, peaks"""
        t = time.time()
        an = Anvil(self.run_dir, name)
        res = {'name': name, 'ops': len(ops), 'compared': 0, 'first_difference': None, 'differences': 0, 'out_of_domain_from': None,
               'chunk': K}
        try:
            addr = an.send(None, self.code)['contractAddress']
            cid = self.pic.install(WASM)
            blob = b''.join(w(v) for op in ops for v in op)
            for c in range(0, len(ops), K):
                chunk = blob[c * 224:(c + K) * 224]
                sol = self.oracle_chunk(an, addr, chunk, c)
                mo = engine_rows(self.pic, cid, c, chunk)
                if len(mo) != len(sol): raise RuntimeError(f'chunk at {c}: engine gave {len(mo)} rows, v3-core {len(sol)}')
                for j, (a, b) in enumerate(zip(sol, mo)):
                    i = c + j
                    if max(word_at(a, 1 + 32 * 22), word_at(a, 1 + 32 * 23)) >= RESERVE_CAP:
                        res['out_of_domain_from'] = i; break
                    if flip and flip[0] == i:
                        k = 1 + 32 * flip[1]; b = b[:k] + w(word_at(b, k) + 1) + b[k + 32:]
                    d = first_diff(a, b)
                    if self.on_row: self.on_row(i, a, b)
                    res['compared'] += 1
                    if d:
                        res['differences'] += 1
                        if res['first_difference'] is None:
                            res['first_difference'] = {'op_index': i, 'op': list(ops[i]), 'word': d[0], 'v3_core': str(d[1]), 'engine': str(d[2])}
                            print(f'  DIFF {name} op {i} {ops[i][:5]}: {d[0]}: v3-core {d[1]}, engine {d[2]}', flush=True)
                        if stop_on_diff: break
                if res['out_of_domain_from'] is not None or (res['first_difference'] and stop_on_diff): break
                if (c // K) % 50 == 0: print(f'  {name}: {c + len(sol)} of {len(ops)} ops compared ({time.time() - t:.0f}s)', flush=True)
        finally:
            try: res['repeats'] = repeats(self.pic, cid)
            except Exception as x: res['repeats'] = f'not read: {str(x)[:80]}'
            res['anvil_peak_rss_kb'] = an.stop()
            res['driver_peak_rss_kb'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            res['seconds'] = round(time.time() - t)
        return res


def engine_rows(pic, cid, base, chunk):
    """the engine's rows for a chunk through PoolStep.stepAt; a reply over the IC's 2 MiB limit is refused and changes
    no state, so the chunk is split in two and each half sent at its own base (docs/TESTS.md, "Part B step 3, run 3")"""
    try:
        return split_rows(ret_blob(pic.update(cid, 'stepAt', step_at_arg(base, chunk))))
    except ValueError as x:
        n = len(chunk) // 224
        # a reply over 2 MiB, or a chunk over one message's instructions (docs/TESTS.md, "Part B step 3, run 4"): a refused or
        # trapped stepAt applies nothing, so the chunk is sent again as two halves
        if n <= 1 and 'instructions for single message' in str(x): raise RuntimeError(f"op {base} alone exceeds one message's instructions") from x
        # a chunk whose message exceeds the canister's Wasm memory (docs/TESTS.md, "Part B step 3: the reading and the correction")
        # is split as well: a refused update applies nothing
        if not ('payload size' in str(x) or 'instructions for single message' in str(x) or 'Wasm memory limit' in str(x)) or n <= 1: raise
        h = n // 2
        return engine_rows(pic, cid, base, chunk[:h * 224]) + engine_rows(pic, cid, base + h, chunk[h * 224:])


def step_at_arg(base, chunk):
    """candid (nat, blob) for PoolStep.stepAt"""
    return b'DIDL\x01\x6d\x7b\x02\x7d\x00' + leb(base) + leb(len(chunk)) + chunk


def repeats(pic, cid):
    """PoolStep.repeats(): chunks sent again after a lost reply and answered with the saved rows"""
    return ret_nat(pic.query(cid, 'repeats', b'DIDL\x00\x00'))


def read_ops(path):
    b = open(path, 'rb').read()
    return [tuple(int.from_bytes(b[(r * 7 + k) * 32:(r * 7 + k + 1) * 32], 'big') for k in range(7)) for r in range(len(b) // 224)]


def main():
    run_dir, mode = sys.argv[1], sys.argv[2]
    st = Step(run_dir); out = []
    if mode == 'ops':
        for p in sys.argv[3:]:
            r = st.run(read_ops(p), os.path.basename(os.path.dirname(p)) or 'ops'); out.append(r)
            print('  ' + json.dumps(r), flush=True)
        ok = all(r['first_difference'] is None and r['compared'] > 0 for r in out)
        label = f'{sum(r["compared"] for r in out)} ops compared in {len(out)} files'
    elif mode == 'flip':
        p, op, k = sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
        r = st.run(read_ops(p)[:op + 50], 'flip', flip=(op, k)); out.append(r)
        print('  ' + json.dumps(r), flush=True)
        fd = r['first_difference'] or {}
        want = NAMES[k] if k else 'amount0'
        ok = fd.get('op_index') == op and fd.get('word') == want
        label = f'the changed word at op {op} word {k} ({want}): stopped at {fd.get("op_index")} {fd.get("word")}'
    else: raise SystemExit(__doc__)
    json.dump(out, open(os.path.join(run_dir, 'v3step.json'), 'w'), indent=1)
    print(f'RESULT {"PASS" if ok else "FAIL"}: v3step {mode}: {label}; anvil peak {max((r["anvil_peak_rss_kb"] or 0) for r in out)} KB')


if __name__ == '__main__':
    main()
