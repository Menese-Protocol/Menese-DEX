"""Mutation test for listing by a launcher: a delisted token is not refused, so a launcher lists it again (relisting
belongs to governance). test/py/a58_listing.py line 2 ((f) a delisted token) must be red.
  B_ROOT=<tree> python3 test/plants/list_relist_ok.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '      case (?t) return ?(if (t.delisted) RELIST_MSG else LISTED_MSG);\n'
assert s.count(a) == 1
s = s.replace(a, '      case (?t) { if (not t.delisted) return ?LISTED_MSG };\n')
open(p, 'w').write(s)
print('planted: list_relist_ok')
