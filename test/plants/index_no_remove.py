"""Plant for docs/TESTS.md, line 3-7: the remove that drops a position leaves it in the owner index.
  B_ROOT=<tree> python3 test/plants/index_no_remove.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''      case (?s) { Set.remove(s, Nat.compare, id); if (Set.size(s) == 0) Map.remove(ownerPositions, Principal.compare, owner) };'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''      case (?s) {};'''))
print('planted: the index keeps dropped positions')
