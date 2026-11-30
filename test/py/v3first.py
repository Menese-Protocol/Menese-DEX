"""Part B step 5 (docs/TESTS.md): the first op at which two engine harness builds give
different rows on one book, found without v3-core (PocketIC only), in the step format of v3step.py.
  python3 test/py/v3first.py <run_dir> <clean wasm> <planted wasm> <ops.bin>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
from pic import Pic, leb, ret_blob
import v3step as V

run_dir, wa, wb, path = sys.argv[1:5]; os.makedirs(run_dir, exist_ok=True)
ops = V.read_ops(path); blob = b''.join(V.w(v) for op in ops for v in op)
pic = Pic(); ca, cb = pic.install(wa), pic.install(wb)
first = None
for c in range(0, len(ops), V.K):
    chunk = blob[c * 224:(c + V.K) * 224]
    arg = V.step_at_arg(c, chunk)
    ra = V.split_rows(ret_blob(pic.update(ca, 'stepAt', arg))); rb = V.split_rows(ret_blob(pic.update(cb, 'stepAt', arg)))
    for j, (a, b) in enumerate(zip(ra, rb)):
        d = V.first_diff(a, b)
        if d: first = {'op_index': c + j, 'op': list(ops[c + j]), 'word': d[0], 'clean': str(d[1]), 'planted': str(d[2])}; break
    if first: break
json.dump({'ops': len(ops), 'first': first, 'repeats': [V.repeats(pic, ca), V.repeats(pic, cb)]}, open(os.path.join(run_dir, 'v3first.json'), 'w'), indent=1)
print(f'RESULT {"FOUND" if first else "NONE"}: first op where the builds differ: {first}')
