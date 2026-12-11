"""Thin PocketIC client over the REST API (server: pocket-ic-server)."""
import gzip
import os, base64, sys, time
from collections import Counter
os.environ.setdefault("POCKET_IC_BIN", "pocket-ic-server")
from pocket_ic import PocketIC
import pocket_ic.pocket_ic_server as _PS


class ServerStatus(ConnectionError):
    """the PocketIC server answered with an error status (docs/TESTS.md, "pic.py: an update is submitted once")"""
    def __init__(self, status, body):
        super().__init__(f'PocketIC server returned status code {status}: {body}')
        self.status = status


class AmbiguousSubmit(RuntimeError):
    """a submit failed in a way that may have queued the message: it is not resent"""


def _check_status_code(self, response):
    if response.status_code not in (200, 201, 202):
        try: body = response.text[:300]
        except Exception: body = '(no body)'
        raise ServerStatus(response.status_code, body)


_PS.PocketICServer._check_status_code = _check_status_code   # the library's raises KeyError 'message' on most bodies

# endpoints whose repeat changes nothing (reads, an absolute time, a memory write) or adds one round (tick)
_SAFE = ('update/set_time', 'update/set_stable_memory', 'update/tick')


def _not_sent(e):
    if isinstance(e, ServerStatus): return e.status == 409
    return 'Connection refused' in str(e) or 'Errno 111' in str(e) or isinstance(e, ConnectionRefusedError)
import ic
from ic.candid import Types


def leb(n):
    out = bytearray()
    while True:
        b = n & 0x7f; n >>= 7
        if n: out.append(b | 0x80)
        else: out.append(b); return bytes(out)


def sleb(n):
    out = bytearray()
    while True:
        b = n & 0x7f; n >>= 7
        if (n == 0 and not b & 0x40) or (n == -1 and b & 0x40):
            out.append(b); return bytes(out)
        out.append(b | 0x80)


def read_leb(b, i):
    r = s = 0
    while True:
        x = b[i]; i += 1; r |= (x & 0x7f) << s; s += 7
        if not x & 0x80: return r, i


def arg_nat_blob(n, blob):
    return b'DIDL\x01\x6d\x7b\x02\x7d\x00' + leb(n) + leb(len(blob)) + blob


def arg_int_nat(i, n):
    return b'DIDL\x00\x02\x7c\x7d' + sleb(i) + leb(n)


def ret_blob(r):
    r = bytes(r)
    assert r.startswith(b'DIDL\x01\x6d\x7b\x01\x00'), r[:16]
    n, i = read_leb(r, 9)
    return r[i:i + n]


def ret_nat(r):
    r = bytes(r)
    assert r.startswith(b'DIDL\x00\x01\x7d'), r[:16]
    return read_leb(r, 7)[0]



def _post(retries, real, endpoint, body):
    """one instance request, retried by its endpoint (docs/TESTS.md, "pic.py: an update is submitted once")"""
    method = body.get('method', '-') if isinstance(body, dict) else '-'
    safe = endpoint.startswith('read/') or endpoint in _SAFE
    k = 0; busy_since = None; busy_said = 0.0
    while k < 8:
        try:
            r = real(endpoint, body)
            if isinstance(r, dict) and 'state_label' in r and 'op_id' in r and 'Ok' not in r and 'Err' not in r:
                # the server's 202: the operation outlasted its wait and goes on running (docs/TESTS.md, "a started answer")
                if endpoint == 'update/tick': return r
                if not safe:
                    sys.stderr.write(f'pic: submit of {method} ambiguous (started): not resent\n'); sys.stderr.flush()
                    raise AmbiguousSubmit(f'{endpoint} {method}: started {str(r)[:160]}')
                now = time.time()
                if busy_since is None: busy_since = now
                if now - busy_since > 7200: raise ServerStatus(202, f'started for over 7200 s: {str(r)[:160]}')
                if now - busy_said >= 60:
                    busy_said = now
                    sys.stderr.write(f'pic retry: {endpoint} {method} started, asked again: {str(r)[:160]}\n'); sys.stderr.flush()
                time.sleep(0.5); continue
            if busy_since is not None:
                sys.stderr.write(f'pic retry: {endpoint} {method} busy cleared after {time.time() - busy_since:.0f} s\n'); sys.stderr.flush()
            return r
        except OSError as e:          # ServerStatus, requests' errors, socket errors
            err = e
            if isinstance(e, ServerStatus) and e.status == 409:
                # the instance is busy with an earlier operation (it answered 202 and runs on): nothing was applied
                now = time.time()
                if busy_since is None: busy_since = now
                if now - busy_since > 7200: k = 8; break
                if now - busy_said >= 60:
                    busy_said = now
                    sys.stderr.write(f'pic retry: {endpoint} {method} busy for {now - busy_since:.0f} s: {str(e)[:160]}\n'); sys.stderr.flush()
                time.sleep(0.5); continue
            if not safe and not _not_sent(e):
                sys.stderr.write(f'pic: submit of {method} ambiguous ({type(e).__name__}: {str(e)[:200]}): not resent\n'); sys.stderr.flush()
                raise AmbiguousSubmit(f'{endpoint} {method}: {type(e).__name__}: {str(e)[:200]}') from e
        retries[(endpoint, method)] += 1
        note = ' (a repeated tick is one more round)' if endpoint == 'update/tick' else ''
        sys.stderr.write(f'pic retry: {endpoint} {method} attempt {k + 1} of 8 failed: {type(err).__name__}: {str(err)[:200]}{note}\n')
        sys.stderr.flush()
        time.sleep(0.5 * (k + 1)); k += 1
    sys.stderr.write(f'pic retry: {endpoint} {method} gave up after 8 attempts\n'); sys.stderr.flush()
    raise err


class Pic:
    def __init__(self, subnet_config=None):
        self.p = PocketIC(subnet_config) if subnet_config is not None else PocketIC()
        self.retries = Counter()   # (kind, method) -> retries (docs/TESTS.md, R18)
        # the wrappers hold no reference back to self.p, so a dropped world's instance is deleted at once
        # (PocketIC.__del__; docs/TESTS.md, "pic.py: the wrapper kept every PocketIC instance alive")
        import weakref
        retries, pref = self.retries, weakref.ref(self.p)
        post_f, get_f = type(self.p)._instance_post, type(self.p)._instance_get
        self.p._instance_post = lambda endpoint, body: _post(retries, lambda ep, b: post_f(pref(), ep, b), endpoint, body)
        self.p._instance_get = lambda endpoint: _post(retries, lambda ep, _b: get_f(pref(), ep), endpoint, None)

    def _post(self, real, endpoint, body):
        return _post(self.retries, real, endpoint, body)


    def install(self, wasm_path, arg=b'DIDL\x00\x00', cycles=10**15):
        cid = self.p.create_canister()
        self.p.add_cycles(cid, cycles)
        self.install_raw(cid, open(wasm_path, 'rb').read(), arg, 'install')
        return cid

    @staticmethod
    def as_installed(wasm):
        """the bytes install_code receives, whose SHA-256 is the canister's module hash: a module too large for one
        ingress message (2 MiB) goes in gzipped, as on the IC (`gzip -n -9` bytes; the replica decompresses them);
        smaller modules go in as they are"""
        if len(wasm) > 2_000_000 and wasm[:2] != b'\x1f\x8b': return gzip.compress(wasm, compresslevel=9, mtime=0)
        return wasm

    def install_raw(self, cid, wasm, arg, mode):
        wasm = self.as_installed(wasm)
        mode_v = {"install": None} if mode == 'install' else {"upgrade": [{"wasm_memory_persistence": [{"keep": None}], "skip_pre_upgrade": []}]}
        T = Types.Record({
            "wasm_module": Types.Vec(Types.Nat8), "canister_id": Types.Principal, "arg": Types.Vec(Types.Nat8),
            "mode": Types.Variant({"install": Types.Null, "reinstall": Types.Null,
                                   "upgrade": Types.Opt(Types.Record({
                                       "wasm_memory_persistence": Types.Opt(Types.Variant({"keep": Types.Null, "replace": Types.Null})),
                                       "skip_pre_upgrade": Types.Opt(Types.Bool)}))})})
        payload = ic.encode([{"type": T, "value": {"wasm_module": wasm, "arg": arg, "canister_id": cid.bytes, "mode": mode_v}}])
        eff = {"CanisterId": base64.b64encode(cid.bytes).decode()}
        self.p.set_anonymous_sender()   # the controller that created the canister; the sender is otherwise whoever called last
        self.p.update_call_with_effective_principal(None, eff, "install_code", payload)

    def upgrade(self, cid, wasm_path, arg=b'DIDL\x00\x00', announced=False):
        """an upgrade keeping memory. A canister with an announcer (xc.Env registers one for the exchange) is upgraded
        through its normal path: the announcer gives the notice for this module and waits out its window first, unless
        the caller already did (announced=True). install_raw is the upgrade without that path."""
        wasm = open(wasm_path, 'rb').read()
        hook = getattr(self, 'announcers', {}).get(cid.bytes)
        if hook and not announced: hook(self.as_installed(wasm))
        self.install_raw(cid, wasm, arg, 'upgrade')

    def _retry(self, f, *a, kind='call', method='?'):
        """Retry transient server errors (HTTP status, connection); a canister reject is raised at once.
        Every retry is written to stderr and counted: an update whose reply was lost runs again on
        the retry, so a red can be checked against these lines."""
        for k in range(8):
            try:
                return f(*a)
            except ValueError as e:
                if 'rejection error' in str(e): raise
                err = e
            except (KeyError, OSError) as e:
                err = e
            self.retries[(kind, method)] += 1
            sys.stderr.write(f'pic retry: {kind} {method} attempt {k + 1} of 8 failed: {type(err).__name__}: {str(err)[:200]}\n')
            sys.stderr.flush()
            time.sleep(0.5 * (k + 1))
        sys.stderr.write(f'pic retry: {kind} {method} gave up after 8 attempts\n'); sys.stderr.flush()
        raise err

    def query(self, cid, method, arg):
        return self.p.query_call(cid, method, arg)      # its read is retried by _post

    def update(self, cid, method, arg):
        return self.p.update_call(cid, method, arg)     # submitted once; its ticks and status reads are retried by _post
