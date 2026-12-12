"""Plant for docs/TESTS.md, A1-2: the clearing pass has no single-flight guard.
  B_ROOT=<tree> python3 test/plants/clear_no_guard.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''  func clearPassDo() : async* () {
    if (clearing) return;
'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''  func clearPassDo() : async* () {
'''))
print('planted: no clearing guard')
