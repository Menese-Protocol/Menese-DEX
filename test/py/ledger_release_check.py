"""The check a ledger module passes before a proposal puts it on ledgerModules (tools/ledger_releases.py runs it on
every new release). The exchange's no-double-payout argument (docs/INVARIANTS.md; G1, test/py/nodedup.py) rests on
one property of a listed module: it refuses a repeated transfer. This tests that property on the module itself, in
PocketIC, and then runs the exchange against it.

  python3 test/py/ledger_release_check.py <module.wasm or .wasm.gz> <kind> <run_dir> [ledger.did]
    kind: icrc  a DFINITY ICRC-1 ledger (ledger-suite-icrc-*), installed with LedgerArg Init (encoded by didc from
                the release's ledger.did, the fourth argument)
          test  the test ledger's interface (test/ledger/FaultLedger.mo and modules built from it)

Lines:
  1 the same icrc1_transfer (same created_at_time and memo) twice: the first applies, the second is refused as
    Duplicate naming the first block; the balances moved once;
  2 the same icrc2_transfer_from twice: the same;
  3 the block log (icrc3_get_blocks) reads back exactly one block for each applied call (approve, transfer,
    transfer_from), and none for the refused repeats;
  4 the exchange lists a token on this module (its hash on ledgerModules), opens a pool against a test token, pays
    out in it (a swap into it) and pulls through it (a deposit and a swap out of it); the books equal the ledgers.
The result is written to <run_dir>/ledger_release_check.json; exit 0 only if every line holds."""
import hashlib, json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc

for n in ('Ok', 'Err', 'Duplicate', 'duplicate_of', 'log_length', 'blocks', 'id', 'block', 'archived_blocks'):
    xc.NAMES[f'_{idl_hash(n)}'] = n

E = 10 ** 8
FEE = 10_000
LINES = {}
TransferFromArgs = Rec({'spender_subaccount': Opt(Blob), 'from': Account, 'to': Account, 'amount': Nat, 'fee': Opt(Nat),
                        'memo': Opt(Blob), 'created_at_time': Opt(Nat64)})
BlocksArg = Vec(Rec({'start': Nat, 'length': Nat}))


def line(k, ok, why=''):
    LINES[k] = LINES.get(k, True) and bool(ok)
    print(f'  line {k} {"ok" if ok else "RED"}: {why}'[:500], flush=True)


def icrc_init(did, users, minter):
    bal = '; '.join(f'record {{ record {{ owner = principal "{u.to_str()}"; subaccount = null }}; {10 ** 17} : nat }}' for u in users)
    v = (f'(variant {{ Init = record {{ minting_account = record {{ owner = principal "{minter.to_str()}"; subaccount = null }}; '
         f'transfer_fee = {FEE} : nat; decimals = opt (8 : nat8); token_symbol = "RLS"; token_name = "Release under check"; '
         f'metadata = vec {{}}; initial_balances = vec {{ {bal} }}; feature_flags = opt record {{ icrc2 = true }}; '
         f'archive_options = record {{ num_blocks_to_archive = 1000 : nat64; trigger_threshold = 2000 : nat64; '
         f'controller_id = principal "{minter.to_str()}" }} }} }})')
    out = subprocess.run(['didc', 'encode', '-d', did, '-t', '(LedgerArg)', v], capture_output=True, text=True)
    if out.returncode: raise SystemExit(f'didc: {out.stderr[:400]}')
    return bytes.fromhex(out.stdout.strip())


def test_init(users, minter):
    return enc((LedgerInit, {'symbol': 'RLS', 'decimals': 8, 'fee': FEE, 'minter': minter.to_str(), 'initial': [(u.to_str(), 10 ** 17) for u in users]}))


def log_length(e, m):
    return e.call(MINTER, m, 'icrc3_get_blocks', (BlocksArg, [{'start': 0, 'length': 0}]))['log_length']


def is_dup(r, first):
    return isinstance(r, dict) and 'Err' in r and isinstance(r['Err'], dict) and 'Duplicate' in r['Err'] and r['Err']['Duplicate']['duplicate_of'] == first


def main(module, kind, run_dir, did=None):
    t = time.time()
    raw = open(module, 'rb').read()
    sha = hashlib.sha256(raw).digest()
    lp, U, V, W = who(1600), who(1601), who(1602), who(1603)

    test_ledger = hashlib.sha256(open(os.path.join(ROOT, '.build/fault_ledger.wasm'), 'rb').read()).digest()

    class World(Env):   # the module under check on ledgerModules (the test ledger is there already)
        EXTRA_MODULES = [] if sha == test_ledger else [(sha, 'the module under check')]
    e = World(1, [lp, U, V, W])
    init = icrc_init(did, [lp, U, V], MINTER) if kind == 'icrc' else test_init([lp, U, V], MINTER)
    m = e.pic.install(module, init)
    e.ledgers.append(m)
    now = lambda: e.now()

    # 1: icrc1_transfer twice
    n0 = log_length(e, m)
    b0 = (e.bal(m, U), e.bal(m, W))
    a = {'from_subaccount': [], 'to': acct(W), 'amount': 5 * E, 'fee': [FEE], 'memo': [b'release-check-1'], 'created_at_time': [now()]}
    r1 = e.call(U, m, 'icrc1_transfer', (TransferArgs, a))
    r2 = e.call(U, m, 'icrc1_transfer', (TransferArgs, a))
    b1 = (e.bal(m, U), e.bal(m, W))
    first = r1.get('Ok') if isinstance(r1, dict) else None
    line(1, first is not None and is_dup(r2, first) and b1 == (b0[0] - 5 * E - FEE, b0[1] + 5 * E),
         f'first {r1}; repeat {r2}; balances {b0} -> {b1}')

    # 2: icrc2_transfer_from twice
    ap = e.call(U, m, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(V), 'amount': 100 * E, 'expected_allowance': [],
                                                      'expires_at': [], 'fee': [FEE], 'memo': [], 'created_at_time': []}))
    b0 = (e.bal(m, U), e.bal(m, W))
    f = {'spender_subaccount': [], 'from': acct(U), 'to': acct(W), 'amount': 7 * E, 'fee': [FEE], 'memo': [b'release-check-2'], 'created_at_time': [now()]}
    r3 = e.call(V, m, 'icrc2_transfer_from', (TransferFromArgs, f))
    r4 = e.call(V, m, 'icrc2_transfer_from', (TransferFromArgs, f))
    b1 = (e.bal(m, U), e.bal(m, W))
    first2 = r3.get('Ok') if isinstance(r3, dict) else None
    line(2, 'Ok' in ap and first2 is not None and is_dup(r4, first2) and b1 == (b0[0] - 7 * E - FEE, b0[1] + 7 * E),
         f'approve {ap}; first {r3}; repeat {r4}; balances {b0} -> {b1}')

    # 3: the block log
    n1 = log_length(e, m)
    got = e.call(MINTER, m, 'icrc3_get_blocks', (BlocksArg, [{'start': n0, 'length': n1 - n0}]))
    ids = sorted(b['id'] for b in got['blocks'])
    line(3, n1 - n0 == 3 and ids == [n0, n0 + 1, n0 + 2] and first == n0 and first2 == n0 + 2,
         f'log {n0} -> {n1}; blocks read back {ids}; transfer at {first}, transfer_from at {first2}')

    # 4: the exchange on this module
    for u in (lp, U, V):
        e.call(u, m, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(e.x), 'amount': 10 ** 17, 'expected_allowance': [],
                                                     'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
    try:
        e.list_token(m, 0)
        listed = True
    except AssertionError as x:
        listed = False
        line(4, False, f'not listed: {str(x)[:200]}')
    if listed:
        t0 = e.ledgers[0]
        r = e.call(lp, e.x, 'addLiquidity', (AddArgs, {'pool': [], 'open': [{'tokenA': t0.to_str(), 'tokenB': m.to_str(), 'fee': 3000, 'sqrtPriceX96': 2 ** 96}],
                                                       'lower': -887220, 'upper': 887220, 'amount0': 1_000 * E, 'amount1': 1_000 * E, 'minLiquidity': 0,
                                                       'deadlineSec': [], 'fromSubaccount': []}))
        e.settle(30, hold=False)
        pid = e.q(e.x, 'listPools')[0]['id'] if 'ok' in r else None
        v0 = e.bal(m, V)
        s1 = e.swap(V, t0, 10 * E, [pid], m); e.settle(30, hold=False)
        v1 = e.bal(m, V)
        s2 = e.swap(V, m, 5 * E, [pid], t0); e.settle(30, hold=False)
        v2 = e.bal(m, V)
        rows_done = all(e.q(e.x, 'getRow', (Nat, s['ok']['row']))[0]['stage'] in ('done', 'committed') for s in (s1, s2) if 'ok' in s)
        line(4, 'ok' in r and 'ok' in s1 and 'ok' in s2 and v1 > v0 and v2 == v1 - 5 * E - FEE and rows_done and e.books_ok(),
             f'pool {pid}; paid out {v1 - v0} in this token; pulled {v1 - v2}; rows done {rows_done}; books {e.books_ok()}')

    os.makedirs(run_dir, exist_ok=True)
    res = {'module': module, 'sha256': sha.hex(), 'kind': kind, 'lines': {str(k): v for k, v in sorted(LINES.items())},
           'pass': all(LINES.values()) and len(LINES) == 4, 'seconds': round(time.time() - t)}
    json.dump(res, open(os.path.join(run_dir, 'ledger_release_check.json'), 'w'), indent=1)
    print(f'ledger_release_check {sha.hex()[:16]}:', ' '.join(f'{k}:{"green" if v else "RED"}' for k, v in sorted(LINES.items())), flush=True)
    sys.exit(0 if res['pass'] else 1)


if __name__ == '__main__':
    main(os.path.abspath(sys.argv[1]), sys.argv[2], os.path.abspath(sys.argv[3]), sys.argv[4] if len(sys.argv) > 4 else None)
