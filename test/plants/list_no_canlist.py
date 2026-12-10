"""Mutation test for listing by a launcher: the canList check is dropped, so any caller lists a token.
test/py/a58_listing.py line 2 ((a) a launcher without canList, (b) a caller that is no launcher) must be red.
  B_ROOT=<tree> python3 test/plants/list_no_canlist.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    if (not Set.contains(launcherCanList, Principal.compare, caller)) return ?NOT_LISTER_MSG;\n'
assert s.count(a) == 1
s = s.replace(a, '')
open(p, 'w').write(s)
print('planted: list_no_canlist')
