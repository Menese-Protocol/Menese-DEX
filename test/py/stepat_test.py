"""The test of PoolStep.stepAt (docs/TESTS.md): a chunk sent again after a lost reply is
answered with the saved rows and does not run twice; an out-of-order base traps.

  python3 test/py/stepat_test.py <run_dir> <ops.bin> <chunk c>       the harness is V3STEP_WASM
  STEPAT_OLD=1: the plant, the harness before stepAt, driven with stepOps: the same double send must change the next
  chunk's rows (the chunk ran twice)

Checks (engine only, PocketIC): chunks 0..c-1 sent once; chunk c sent twice: both replies equal, repeats() == 1;
chunk c+1 then equals a reference run of chunks 0..c+1 sent once each on a second canister; base c*K sent again
after c+1 traps, and so does a base ahead of the applied count."""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
import v3step as V
from pic import Pic, leb, ret_blob

run_dir, path, c = sys.argv[1], sys.argv[2], int(sys.argv[3]); os.makedirs(run_dir, exist_ok=True)
OLD = os.environ.get('STEPAT_OLD') == '1'
ops = V.read_ops(path); blob = b''.join(V.w(v) for op in ops for v in op)
K = V.K
ch = lambda k: blob[k * K * 224:(k + 1) * K * 224]
pic = Pic(); a = pic.install(V.WASM); ref = pic.install(V.WASM)
send = (lambda cid, k: ret_blob(pic.p.update_call(cid, 'stepOps', b'DIDL\x01\x6d\x7b\x01\x00' + leb(len(ch(k))) + ch(k)))) if OLD else \
       (lambda cid, k: ret_blob(pic.p.update_call(cid, 'stepAt', V.step_at_arg(k * K, ch(k)))))
facts, fails = {}, []
for k in range(c): send(a, k)
for k in range(c + 2): rr = send(ref, k)
first = send(a, c); again = send(a, c)
after = send(a, c + 1)
facts['repeat_equal'] = first == again
facts['next_chunk_equals_reference'] = after == rr
if OLD:
    if facts['next_chunk_equals_reference'] and facts['repeat_equal']: fails.append('the double send changed nothing: the plant shows no effect on this chunk')
else:
    facts['repeats'] = V.repeats(pic, a)
    if not facts['repeat_equal']: fails.append('the repeated send was answered with different rows')
    if facts['repeats'] != 1: fails.append(f'repeats() is {facts["repeats"]}, not 1')
    if not facts['next_chunk_equals_reference']: fails.append('the chunk after the repeat differs from a run with no repeat')
    for name, base in (('the repeated chunk, sent after the next one', c * K), ('a base ahead of the applied count', (c + 5) * K)):
        try:
            pic.p.update_call(a, 'stepAt', V.step_at_arg(base, ch(c)))
            fails.append(f'{name}: accepted'); facts[name] = 'accepted'
        except Exception as x:
            facts[name] = 'trapped' if 'out of order' in str(x) else f'rejected: {str(x)[:120]}'
            if 'out of order' not in str(x): fails.append(f'{name}: not the out-of-order trap: {str(x)[:120]}')
json.dump({'old': OLD, 'chunk': c, 'facts': facts, 'fails': fails}, open(os.path.join(run_dir, 'stepat.json'), 'w'), indent=1)
if OLD:
    print(f'RESULT {"FAIL" if not fails else "PASS"}: stepAt plant (old harness, stepOps): {facts}; {"the double send changed the result" if not fails else fails}', flush=True)
else:
    print(f'RESULT {"PASS" if not fails else "FAIL"}: stepAt: {facts}; fails {fails}', flush=True)
