"""Mutation test for the share owner index: setShareAccount moves the share without moving the pool in
sharePoolsByOwner. a43_share.py line 4 (the owner index after the move) must be red.
  B_ROOT=<tree> python3 test/plants/share_index_stale.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    unindexSharePool(sh.to.owner, pool);\n    indexSharePool(next.to.owner, pool);\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, ''))
print('planted: share_index_stale')
