"""A2-1: account identifiers (docs/TESTS.md, A2-1).

  python3 test/py/icp_ids.py <run_dir> <icp_id_harness.wasm>
1,000 seeded accounts: owners of 1 to 29 bytes, a third with no subaccount, a sixth with 32 zero bytes, the rest
with random subaccounts. Each identifier is computed three ways:
- by src/IcpBlocks.mo in a canister (test/harness/IcpIdHarness.mo, PocketIC);
- in Python (hashlib sha224, zlib crc32), written from the ICP ledger documentation, not from the Motoko;
- by the ICP ledger itself, ryjl3-tyaaa-aaaaa-aaaba-cai's `account_identifier` query on the IC (read-only,
  anonymous).
Proof 1: all three agree for every account. Proof 2: the CRC32 table equals the table built from the polynomial,
and the table's CRC of each single byte equals zlib's, for all 256. ryjl3's module hash is read (read-only) and
must equal the SHA-256 of the ledger wasm the A2-2 run installs."""
import hashlib, json, os, random, re, subprocess, sys, time, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
from ic.client import Client
from ic.identity import Identity
from ic.agent import Agent

ICP = 'ryjl3-tyaaa-aaaaa-aaaba-cai'
WASM = 'pocket-ic/ledger.wasm.gz'


def py_id(owner, sub):
    h = hashlib.sha224(b'\x0aaccount-id' + owner + (sub if sub else bytes(32))).digest()
    return zlib.crc32(h).to_bytes(4, 'big') + h


def accounts(n=1000):
    rng = random.Random(20261127)
    out = []
    for k in range(n):
        owner = bytes(rng.randrange(256) for _ in range(rng.randint(1, 29)))
        sub = None if k % 3 == 0 else bytes(32) if k % 6 == 1 else bytes(rng.randrange(256) for _ in range(32))
        out.append((owner, sub))
    return out


def poly_table():
    t = []
    for i in range(256):
        c = i
        for _ in range(8): c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
        t.append(c)
    return t


def main():
    run_dir, hw = sys.argv[1], sys.argv[2]; os.makedirs(run_dir, exist_ok=True)
    t = time.time()
    acc = accounts()
    p1, p2, info = [], [], {'accounts': len(acc)}
    pic = Pic(); cid = pic.install(hw)
    arg = lambda batch: (Vec(Account), [{'owner': Principal(o).to_str(), 'subaccount': [] if s is None else [list(s)]} for o, s in batch])
    mo = []
    for i in range(0, len(acc), 100):
        pic.p.set_anonymous_sender()
        mo += [bytes(x) for x in dec(pic.query(cid, 'ids', enc(arg(acc[i:i + 100]))))]
    # the CRC table is read now: the ICP ledger queries below take minutes, past the PocketIC server's idle limit
    pic.p.set_anonymous_sender()
    tab = dec(pic.query(cid, 'table', enc()))
    py = [py_id(o, s) for o, s in acc]
    agent = Agent(Identity(anonymous=True), Client(url='https://icp-api.io'))
    ic = []
    for o, s in acc:
        for k in range(5):
            try:
                r = agent.query_raw(ICP, 'account_identifier', encode([{'type': Account, 'value': {'owner': Principal(o).to_str(), 'subaccount': [] if s is None else [list(s)]}}]))
                ic.append(bytes(r[0]['value'])); break
            except Exception as ex:
                if k == 4: raise
                time.sleep(2)
    for k, (a, b, c) in enumerate(zip(mo, py, ic)):
        if not (a == b == c): p1.append(f'account {k}: Motoko {a.hex()}, Python {b.hex()}, ryjl3 {c.hex()}')
    want = poly_table()
    if list(tab) != want: p2.append(f'CRC table differs at {[i for i in range(256) if tab[i] != want[i]][:8]}')
    for b in range(256):
        c = 0xFFFFFFFF
        c = tab[(c ^ b) & 0xFF] ^ (c >> 8)
        if c ^ 0xFFFFFFFF != zlib.crc32(bytes([b])): p2.append(f'byte {b}: table CRC {c ^ 0xFFFFFFFF:08x}, zlib {zlib.crc32(bytes([b])):08x}')
    out = subprocess.run(['dfx', 'canister', 'info', ICP, '--network', 'ic', '--identity', 'anonymous'], capture_output=True, text=True)
    m = re.search(r'Module hash:\s*0x([0-9a-f]{64})', out.stdout)
    want_hash = hashlib.sha256(open(WASM, 'rb').read()).hexdigest()
    info.update({'ryjl3_module_hash': m.group(1) if m else out.stdout[-300:] + out.stderr[-300:], 'wasm_sha256': want_hash,
                 'sample': [{'owner': acc[k][0].hex(), 'sub': acc[k][1].hex() if acc[k][1] else None, 'id': py[k].hex()} for k in (0, 1, 2, 999)]})
    if not m or m.group(1) != want_hash: p2.append(f'ryjl3 module hash {info["ryjl3_module_hash"]} is not the wasm the run installs ({want_hash})')
    info['proof1'], info['proof2'] = p1[:50], p2
    json.dump(info, open(os.path.join(run_dir, 'icp_ids.json'), 'w'), indent=1)
    for x in p1[:10]: print('FAIL proof 1:', x)
    for x in p2: print('FAIL proof 2:', x)
    print(f'RESULT {"PASS" if not p1 and not p2 else "FAIL"}: account identifiers, {len(acc)} accounts three ways; proof 1 {len(p1)} findings, proof 2 {len(p2)}  ({time.time() - t:.0f}s)')


if __name__ == '__main__':
    main()
