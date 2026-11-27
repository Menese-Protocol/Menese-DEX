"""TV-2 (docs/TESTS.md, trace validation): gate 4's R7 alone, traced, then the traces checked.
usage: python3 test/py/tv2.py <exchange wasm> <out dir>"""
import os, subprocess, sys
wasm, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
os.environ['XC_WASM'] = wasm
os.environ['XC_TRACE'] = os.path.join(out, 'traces')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import regress
regress.r7()
print('R7', regress.results, flush=True)
r = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tracecheck.py'),
                    os.environ['XC_TRACE'], os.path.join(out, 'check')])
print('tracecheck exit', r.returncode)
