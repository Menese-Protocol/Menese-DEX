"""Plant for docs/TESTS.md, G3: payOnce without its entry check (the leg's state, and the per-item guard
that keeps a second attempt out). G3-1, G3-2 or G3-3 must be red.
  B_ROOT=<tree> python3 test/plants/g3_no_entry_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''  func payOnce(g : Leg) : async* () {
    switch (g.state) { case (#queued or #unknown) {}; case _ return };
    if (Map.containsKey(working, Nat.compare, g.id)) return;
'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''  func payOnce(g : Leg) : async* () {
'''))
print('planted: payOnce without its entry check')
