"""Journal retention. Pass lines in docs/TESTS.md ("Journal retention").

  python3 test/py/retention.py <run_dir> [exchange.wasm]
"""
import os, sys, json, time, hashlib, subprocess
sys.path.insert(0, os.path.dirname(__file__))
from xc import *
import blockcheck as BC

E = 10 ** 8
DAY = 86_400
P1, P2, INFO = [], [], {}


def f1(m): P1.append(m[:400]); print('  P1 FAIL', m[:300], flush=True)
def f2(m): P2.append(m[:400]); print('  P2 FAIL', m[:300], flush=True)


def did_path(e):
    d = e.xw.replace('.wasm', '.did')
    return d if os.path.exists(d) else os.path.join(ROOT, '.build', 'exchange.did')


def didc_enc(did, t, v):
    out = subprocess.run(['didc', 'encode', '-d', did, '-t', t, v], capture_output=True, text=True)
    if out.returncode: raise ValueError(f'didc encode {t}: {out.stderr.strip()[:300]}')
    return bytes.fromhex(out.stdout.strip())


def raw(e, sender, method, b):
    try:
        e.p.set_sender(sender); return 'ok', e.pic.update(e.x, method, b)
    except Exception as ex: return 'reject', str(ex)[:300]


def tick(e, n=60, sec=6):
    for _ in range(n): e.p.advance_time(sec * 10 ** 9); e.run(3)


# ── the canonical text, from the views only (Exchange.mo canon) ──

def lp(t): return f'{len(t)}:{t}'


def ptext(p): return p.to_str() if hasattr(p, 'to_str') else str(p)


def sub_hex(s):
    if not s: return ''
    b = s[0]
    return bytes(b).hex() if not isinstance(b, (bytes, bytearray)) else b.hex()


def acct_text(a): return ptext(a['owner']) + '.' + sub_hex(a['subaccount'])


def canon(row, pulls):
    t = lp('row') + lp(str(row['row'])) + lp(row['stage']) + lp(row['result'])
    for p in pulls:
        t += lp('pull') + lp(str(p['id'])) + lp(ptext(p['token'])) + lp(acct_text(p['from'])) + lp(str(p['amount'])) + lp(p['state'])
    for g in row['legs']:
        t += lp('leg') + lp(str(g['id'])) + lp(ptext(g['token'])) + lp(str(g['amount'])) + lp(acct_text(g['to'])) + lp(g['state']) + lp(g['why'])
    return t


def chain_of(texts):
    c = b'\0' * 32
    for t in texts: c = hashlib.sha256(c + hashlib.sha256(t.encode()).digest()).digest()
    return c


def finished(row, pulls):
    if not (row['stage'] == 'done' or row['stage'].startswith('refused')): return False
    if any(not (p['state'].startswith('credited') or p['state'].startswith('failed')) for p in pulls): return False
    return all(g['state'].startswith(('paid', 'returned', 'merged')) for g in row['legs'])


def snapshot(e):
    s = {}
    for rid in range(1, e.q(e.x, 'rowCount')):
        r = e.q(e.x, 'getRow', (Nat, rid))
        if not r or r[0]['stage'] == 'compacted': continue
        s[rid] = (r[0], e.q(e.x, 'getPulls', (Nat, rid)))
    return s


def answers(e, ids):
    out = {}
    for rid in ids:
        r = e.q(e.x, 'getRow', (Nat, rid))
        out[rid] = r[0] if r else None
    return out


def compacted_index(a):
    c = a.get('compacted') if a else None
    return c[0]['chainIndex'] if c else None


def main(run_dir, wasm):
    LP, U, V, W, H = who(1500), who(1501), who(1502), who(1503), who(1504)
    e = Env(2, [LP, U, V, H], exchange_wasm=wasm)
    t0, t1 = e.ledgers
    did = did_path(e)
    e.open_pool(LP, 3000, 2 ** 96, -887220, 887220, 10_000 * E, 10_000 * E)
    pid = e.q(e.x, 'listPools')[0]['id']
    pos = pos_id(e.add(LP, pid, -1200, 1200, 500 * E, 500 * E)['ok'])
    e.settle()
    # traffic that finishes
    for k in range(20): e.swap(U, t0 if k % 2 else t1, (5 + k) * E, [pid], t1 if k % 2 else t0)
    e.set_settings(largeOrderBps=10)
    for k in range(3): e.swap(U, t0, (200 + 50 * k) * E, [pid], t1)
    e.settle(120)
    e.collect(LP, pos); e.remove(LP, pos, None); e.settle()
    # two claims in t1 for V: every attempt refused (1 plus claimAutoRetries each), then faults off
    retries = e.q(e.x, 'getSettings')['claimAutoRetries']
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'errGeneric': None}] * (2 * (retries + 1))))
    claim_rows = [e.swap(V, t0, 3 * E, [pid], t1)['ok']['row'] for _ in range(2)]
    tick(e, 80)
    e.call(GOV, t1, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))
    claims = [g for g in e.q(e.x, 'myClaims', (Prin, V.to_str())) if g['state'].startswith('claim')]
    if len(claims) != 2: f1(f'setup: claims made {[g["state"] for g in e.q(e.x, "myClaims", (Prin, V.to_str()))]}')
    # 30 requests from a caller with no allowance: their pulls fail on the doubt rule's proof
    for l in e.ledgers:
        e.call(MINTER, l, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(W), 'amount': 10 ** 13, 'fee': [], 'memo': [], 'created_at_time': []}))
    count0 = e.q(e.x, 'rowCount')
    failed_rows = []
    for k in range(30):
        r = e.swap(W, t1, 10 ** 6, [pid], t0)
        if 'ok' in r: failed_rows.append(r['ok']['row'])
    k = 0
    while e.q(e.x, 'openWork')['pulls'] > 0 and k < 600: tick(e, 1); k += 1
    INFO['failed_rows'] = len(failed_rows)
    # one pull held in flight (H swaps t0 for t1) and one payout held in flight (H swaps t1 for t0, payout in t0)
    HOLDS = 400
    e.call(GOV, t0, 'setGate', (Text, 'h'), (Bool, False))
    e.call(GOV, t0, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), [{'hold': 'h'}] * HOLDS))
    m_pull = e.submit(H, e.x, 'swap', (SwapArgs, e.swap_args(H, t0, 4 * E, [pid], t1)))
    e.run(4)
    e.call(GOV, t0, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), [{'hold': 'h'}] * HOLDS))
    rc_leg = e.q(e.x, 'rowCount')
    m_leg = e.submit(H, e.x, 'swap', (SwapArgs, e.swap_args(H, t1, 4 * E, [pid], t0)))   # its reply waits on the held payout
    e.run(6)
    BLOCKS_OFF = [{'rejectBefore': None}] * 1_000   # one argument's decoding limit; topped up below
    def blocks_off(): e.call(GOV, t0, 'setFaults', (Text, 'icrc3_get_blocks'), (Vec(Mode), BLOCKS_OFF))
    def blocks_on(): e.call(GOV, t0, 'setFaults', (Text, 'icrc3_get_blocks'), (Vec(Mode), []))
    blocks_off()   # past the dedupe window the exchange reads blocks to decide; refused reads keep the pull open
    held_pull_row = max(rid for rid in range(1, e.q(e.x, 'rowCount')) if (e.q(e.x, 'getRow', (Nat, rid)) or [{}])[0].get('stage') == 'pulling')
    held_leg_row = next((rid for rid in range(rc_leg, e.q(e.x, 'rowCount'))
                         if any(l.get('state') == 'sending' for l in ((e.q(e.x, 'getRow', (Nat, rid)) or [{}])[0].get('legs') or []))), None)
    if held_leg_row is None: f1('setup: no row with a payout held in flight')
    INFO['held'] = {'pull_row': held_pull_row, 'leg_row': held_leg_row, 'claim_rows': claim_rows}
    # retentionSec 1 day through the DAO path; 0 and 91 days refused by the validator, which governance calls (the
    # validate_dao_* doors are governance's only, as the dao_* doors)
    for bad in (0, 91 * DAY):
        st, rb = raw(e, GOV, 'validate_dao_settings', didc_enc(did, '(Change)', f'(record {{ retentionSec = opt {bad} }})'))
        if st != 'ok' or 'Err' not in str(dec(rb)): f1(f'validate_dao_settings accepted retentionSec {bad}: {st} {rb if st != "ok" else dec(rb)}')
    st, rb = raw(e, GOV, 'dao_settings', didc_enc(did, '(Change)', f'(record {{ retentionSec = opt {DAY} }})'))
    if st != 'ok': f1(f'dao_settings retentionSec: {rb}')
    j = e.q(e.x, 'getJournal')
    if j['pendingRetentionSec'] != [DAY]: f1(f'pending retention {j["pendingRetentionSec"]}')
    # snapshot S now: the settings delay below already ages every row past one day, and the sweep that
    # activates the setting compacts in the same run
    S = snapshot(e)
    from lessons import rts
    heap_before = rts(e)
    e.p.advance_time((e.q(e.x, 'getSettings')['settingsDelaySec'] + 10) * 10 ** 9); e.run(4)
    e.call(GOV, e.x, 'activateSettings')  # a maintenance door: governance's (or anyone's while the exchange is behind)
    if e.q(e.x, 'getJournal')['retentionSec'] != DAY: f1(f'retentionSec after the delay: {e.q(e.x, "getJournal")}')
    INFO['snapshot_rows'] = len(S)
    fin = sorted(rid for rid, (r, ps) in S.items() if finished(r, ps))
    unfin = sorted(set(S) - set(fin))
    INFO['finished'] = len(fin); INFO['unfinished'] = unfin
    for rid in [*claim_rows, held_pull_row] + ([held_leg_row] if held_leg_row else []):
        if rid in fin: f1(f'setup: row {rid} (claim or held) reads as finished: {S[rid][0]["stage"]} {[g["state"] for g in S[rid][0]["legs"]]}')
    # time passes and the sweeper runs until the compacted count stops changing
    e.p.advance_time((DAY + 3600) * 10 ** 9)
    last, same = -1, 0
    for _ in range(200):
        blocks_off()
        tick(e, 5)
        c = e.q(e.x, 'getJournal')['compacted']
        same = same + 1 if c == last else 0; last = c
        if same >= 6: break
    A = answers(e, list(S) + failed_rows)
    INFO['heap'] = {'before': heap_before, 'after': rts(e)}
    j1 = e.q(e.x, 'getJournal')
    INFO['journal_after'] = {k: (v.hex() if isinstance(v, (bytes, bytearray)) else v) for k, v in j1.items() if k != 'chain'}
    # proof 1
    idx = {}
    for rid in fin:
        a = A[rid]
        if not a or a['stage'] != 'compacted' or compacted_index(a) is None: f1(f'finished row {rid} answers {str(a)[:160]}'); continue
        idx[rid] = compacted_index(a)
    if sorted(idx.values()) != list(range(len(fin))): f1(f'chain indices {sorted(idx.values())[:10]}... are not 0..{len(fin) - 1} once each')
    for rid in unfin:
        a = A[rid]
        if not a or a['stage'] == 'compacted': f1(f'unfinished row {rid} answers {str(a)[:160]}'); continue
        if a['stage'] != S[rid][0]['stage'] and rid not in (held_pull_row, held_leg_row): f1(f'unfinished row {rid}: stage {S[rid][0]["stage"]} -> {a["stage"]}')
    for rid in failed_rows:
        if A[rid] is not None: f1(f'failed-pull row {rid} answers {str(A[rid])[:160]}')
    if j1['forgotten'] != len(failed_rows): f1(f'forgotten {j1["forgotten"]} != {len(failed_rows)} failed-pull rows')
    if j1['compacted'] != len(fin): f1(f'compacted {j1["compacted"]} != {len(fin)} finished rows')
    if e.q(e.x, 'rowCount') < count0: f1('rowCount went back')
    if not e.books_ok(): f1('books differ from the ledgers')
    # proof 2: the chain from S, and blockcheck with S's receipts
    order = sorted(fin, key=lambda rid: idx.get(rid, 1 << 60))
    mine = chain_of(canon(*S[rid]) for rid in order)
    if bytes(j1['chain']) != mine: f2(f'chain {bytes(j1["chain"]).hex()} != recomputed {mine.hex()}')
    blocks_on()
    findings, _ = BC.reconcile(e, saved=S)
    blocks_off()
    findings = [x for x in findings if 'unfinished' not in x]   # the held pull and leg are open by design here
    if findings: f2(f'blockcheck: {findings[:5]}')
    # the upgrade keeps every answer and the chain
    # a build with a one-way migration upgrades only from older builds: it goes to its steady twin (XC_UPGRADE_WASM)
    e.stop_upgrade_start(wasm=os.environ.get('XC_UPGRADE_WASM') or wasm)
    A2 = answers(e, list(S) + failed_rows)
    # Principal objects compare by identity in the agent library: compare the printed answers
    if {r: str(v) for r, v in A2.items()} != {r: str(v) for r, v in A.items()}:
        ch = [r for r in A if str(A[r]) != str(A2.get(r))]
        INFO['upgrade_changed'] = {r: {'before': str(A[r])[:600], 'after': str(A2.get(r))[:600]} for r in ch}
        f1(f'answers changed across the upgrade: {ch[:10]}')
    if bytes(e.q(e.x, 'getJournal')['chain']) != bytes(j1['chain']): f1('chain changed across the upgrade')
    # 3 more days: the unfinished rows are still live
    blocks_off(); e.p.advance_time(3 * DAY * 10 ** 9)
    for _ in range(8): blocks_off(); tick(e, 5)
    A3 = answers(e, unfin)
    for rid in unfin:
        if not A3[rid] or A3[rid]['stage'] == 'compacted': f1(f'after 4 days, unfinished row {rid} answers {str(A3[rid])[:160]}')
    # release. Rows are aged from when they were made, so a row finishing now would be compacted at the next
    # sweep, before its receipt could be saved: retention goes to 90 days first, and back to 1 day after S2.
    def set_retention(sec):
        st, rb = raw(e, GOV, 'dao_settings', didc_enc(did, '(Change)', f'(record {{ retentionSec = opt {sec} }})'))
        if st != 'ok': f1(f'dao_settings retentionSec {sec}: {rb}')
        e.p.advance_time((e.q(e.x, 'getSettings')['settingsDelaySec'] + 10) * 10 ** 9); e.run(4)
        e.call(GOV, e.x, 'activateSettings'); tick(e, 2)
        if e.q(e.x, 'getJournal')['retentionSec'] != sec: f1(f'retentionSec not {sec}: {e.q(e.x, "getJournal")["retentionSec"]}')
    set_retention(90 * DAY)
    compacted_before_release = e.q(e.x, 'getJournal')['compacted']
    blocks_on()
    for l in e.ledgers:
        e.call(GOV, l, 'setFaults', (Text, 'icrc2_transfer_from'), (Vec(Mode), []))
        e.call(GOV, l, 'setFaults', (Text, 'icrc1_transfer'), (Vec(Mode), []))
    e.call(GOV, t0, 'setGate', (Text, 'h'), (Bool, True))
    tick(e, 120)
    tk = e.call(V, e.x, 'takeClaim', (Nat, claims[0]['id']), (Opt(Account), [])) if claims else {'err': 'no claim'}
    if 'ok' not in tk: f1(f'takeClaim: {tk}')
    # Held work that waited through the outage resumes on its own back-off (a payout found unknown searches, then
    # sends: up to two 30-min steps), so the snapshot waits until every row but the claim not taken has finished,
    # at most 3 h. How long that took is recorded; how fast a backlog drains is test/py/drain.py's to judge.
    for waited in range(0, 181):
        S2 = snapshot(e)
        if held_pull_row not in S2 and all(finished(*S2[rid]) for rid in S2 if rid != claim_rows[1]): break
        tick(e, 10)
    else:
        f1(f'held work not finished 3 h after the release: {sorted(r for r in S2 if r != claim_rows[1] and not finished(*S2[r]))}')
    INFO['release_settled_min'] = 12 + waited   # the 120 ticks of 6 s before the claim, then 1-min steps
    if e.q(e.x, 'getJournal')['compacted'] != compacted_before_release: f1('rows compacted while retention was 90 days')
    # the held pull: released more than a day after it was made, the ledger refuses it as too old; the
    # exchange then finds no block with its memo and the row is removed whole (design point 1)
    if e.q(e.x, 'getRow', (Nat, held_pull_row)): f1(f'held pull row {held_pull_row} after the release: {str(e.q(e.x, "getRow", (Nat, held_pull_row)))[:200]}')
    if e.q(e.x, 'getJournal')['forgotten'] != len(failed_rows) + 1: f1(f'forgotten {e.q(e.x, "getJournal")["forgotten"]} after the release, not {len(failed_rows) + 1}')
    set_retention(DAY)
    S_all = {**{rid: S[rid] for rid in fin}, **S2}
    fin2 = sorted(rid for rid, (r, ps) in S2.items() if finished(r, ps))
    e.p.advance_time((DAY + 3600) * 10 ** 9)
    last, same = -1, 0
    for _ in range(200):
        tick(e, 5)
        c = e.q(e.x, 'getJournal')['compacted']
        same = same + 1 if c == last else 0; last = c
        if same >= 6: break
    A4 = answers(e, fin2)
    idx2 = {}
    for rid in fin2:
        if not A4[rid] or compacted_index(A4[rid]) is None: f1(f'after the release, finished row {rid} answers {str(A4[rid])[:160]}'); continue
        idx2[rid] = compacted_index(A4[rid])
        if idx2[rid] < len(fin): f1(f'row {rid} compacted after the release has index {idx2[rid]} (first pass had {len(fin)})')
    j4 = e.q(e.x, 'getJournal')
    allidx = {**idx, **idx2}
    mine2 = chain_of(canon(*S_all[rid]) for rid in sorted(allidx, key=lambda r: allidx[r]))
    if bytes(j4['chain']) != mine2: f2(f'chain after the release {bytes(j4["chain"]).hex()} != recomputed {mine2.hex()}')
    if (e.q(e.x, 'getRow', (Nat, claim_rows[1])) or [{}])[0].get('stage') in (None, 'compacted'): f1('the claim not taken was compacted')
    findings, _ = BC.reconcile(e, saved=S_all)
    if findings: f2(f'blockcheck after the release: {findings[:5]}')
    INFO['released_compacted'] = len(idx2)
    INFO['index_bytes_per_row'] = 8
    INFO['journal_end'] = {k: (v if not isinstance(v, (bytes, bytearray, list)) or k != 'chain' else bytes(v).hex()) for k, v in j4.items()}


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    wasm = sys.argv[2] if len(sys.argv) > 2 else os.environ.get('XC_WASM')
    t = time.time()
    try: main(run_dir, wasm)
    except Exception as ex:
        import traceback; traceback.print_exc(); P1.append(f'exception {type(ex).__name__}: {str(ex)[:300]}')
    ok = not P1 and not P2
    print(f'RESULT {"PASS" if ok else "FAIL"}: proof 1 {len(P1)} findings, proof 2 {len(P2)} findings  ({time.time() - t:.0f}s)')
    print('INFO', json.dumps(INFO, default=str)[:2000])
    json.dump({'pass': ok, 'proof1': P1, 'proof2': P2, 'info': INFO}, open(os.path.join(run_dir, 'retention.json'), 'w'), indent=1, default=str)
