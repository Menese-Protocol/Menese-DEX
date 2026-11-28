"""Plant for docs/TESTS.md, S-1: the block search starts again from the tip every sweep, so a transfer more than 20,000 blocks behind the tip is never reached.
  B_ROOT=<tree> python3 test/plants/search_restart.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''        case (?s) { if (s.created == since) s else newSearch(id, since, tip) };'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''        case (?s) { ignore s; newSearch(id, since, tip) };'''))
print('planted: the block search starts again from the tip each sweep')
