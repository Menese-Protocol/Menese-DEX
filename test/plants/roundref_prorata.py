"""Plant for docs/TESTS.md, cancel exits: the second implementation (test/py/roundref.py) left pro rata
while the engine fills in arrival order. Gate 6's proof 2 must be red. Test only (the SL wasm is used as is).
  B_ROOT=<tree> python3 test/plants/roundref_prorata.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'test/py/roundref.py'); s = open(p).read()
a = "        if z == zin and scaled: u = min(n, room); room -= u"
assert s.count(a) == 1
s = s.replace(a, "        if z == zin and scaled: u = (n * na_use) // na")
open(p, 'w').write(s)
print('planted: roundref pro rata')
