"""The launch ledger module's approval and upload, for both interfaces:
- without piece lists (earlier builds): dao_launch_wasm({sha256; size}), then uploadLaunchWasm(offset, bytes) in order;
- with piece lists: dao_launch_wasm({sha256; size; pieces}), the module cut every 1,000,000 bytes and each piece's
  SHA-256 listed in order, then uploadLaunchWasm(bytes) in any order.
The interface is read from the installed module's own candid (its candid:service custom section, icp:public or
icp:private)."""
import hashlib
from xc import Rec, Blob, Nat, Vec, GOV

PIECE = 1_000_000
WasmArgOld = Rec({'sha256': Blob, 'size': Nat})
WasmArgPieces = Rec({'sha256': Blob, 'size': Nat, 'pieces': Vec(Blob)})


def _leb(b, i):
    r = sh = 0
    while True:
        x = b[i]; i += 1; r |= (x & 0x7f) << sh; sh += 7
        if x < 0x80: return r, i


def module_candid(path):
    """The candid:service custom section of the wasm module at path (icp:public or icp:private), as text."""
    b = open(path, 'rb').read()
    if b[:4] != b'\x00asm': raise ValueError(f'{path}: not a raw wasm module')
    i = 8
    while i < len(b):
        sid = b[i]; i += 1
        n, i = _leb(b, i); end = i + n
        if sid == 0:
            ln, j = _leb(b, i)
            if b[j:j + ln] in (b'icp:public candid:service', b'icp:private candid:service'): return b[j + ln:end].decode()
        i = end
    raise ValueError(f'{path}: no candid:service section')


def pieces_api(e):
    return b'uploadLaunchWasm: (bytes: blob)' in open(getattr(e, 'xw_now', e.xw), 'rb').read()


def cut(w):
    return [w[i:i + PIECE] for i in range(0, len(w), PIECE)]


def arg_of(e, w, sha=None, pieces=None):
    """(type, value) for dao_launch_wasm of module w; sha and pieces override what w gives (for refusal tests)."""
    sha = sha if sha is not None else hashlib.sha256(w).digest()
    if not pieces_api(e): return WasmArgOld, {'sha256': list(sha), 'size': len(w)}
    ps = pieces if pieces is not None else [hashlib.sha256(p).digest() for p in cut(w)]
    return WasmArgPieces, {'sha256': list(sha), 'size': len(w), 'pieces': [list(h) for h in ps]}


def candid_arg(e, w):
    """dao_launch_wasm's argument in candid text, as the package writes it."""
    bl = lambda b: ''.join(f'\\{x:02x}' for x in b)
    head = f'sha256 = blob "{bl(hashlib.sha256(w).digest())}"; size = {len(w)}'
    if not pieces_api(e): return f'(record {{ {head} }})'
    ps = '; '.join(f'blob "{bl(hashlib.sha256(p).digest())}"' for p in cut(w))
    return f'(record {{ {head}; pieces = vec {{ {ps} }} }})'


def upload(e, uploader, w, order=None):
    """Uploads module w; returns the replies. Pieces API: the pieces in `order` (default as listed)."""
    out = []
    if pieces_api(e):
        ps = cut(w)
        for i in (order or range(len(ps))):
            out.append(e.call(uploader, e.x, 'uploadLaunchWasm', (Blob, list(ps[i]))))
    else:
        step = 900_000
        for off in range(0, len(w), step):
            out.append(e.call(uploader, e.x, 'uploadLaunchWasm', (Nat, off), (Blob, list(w[off:off + step]))))
    return out
