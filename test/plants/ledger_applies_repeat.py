"""A planted ledger module for tools/ledger_releases.py: the test ledger (test/ledger/FaultLedger.mo) built so that it
applies a repeated transfer as a new one (deduplication compiled off, not switched off at run time). The release
check (test/py/ledger_release_check.py) must be red on lines 1 and 2, and the tool must draft no proposal for it.
  B_ROOT=<tree> python3 test/plants/ledger_applies_repeat.py; then ./build.sh test/ledger/FaultLedger.mo <out.wasm>"""
import os
p = os.path.join(os.environ['B_ROOT'], 'test/ledger/FaultLedger.mo'); s = open(p).read()
a = '  var dedupOn = true;'
b = '  var dedupOn = false;'
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: ledger_applies_repeat')
