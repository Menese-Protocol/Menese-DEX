"""Mutation test for the history archive: after the archive acknowledges a move, the exchange
releases one page more than it sent, so 256 rows are in neither canister. test/py/a43_history.py line 4 (the reads
across the archive boundary) must be red.
  B_ROOT=<tree> python3 test/plants/archive_drop_page.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '        H.release(swapLog, n, func(pool : Nat, seq : Nat) {\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '        H.release(swapLog, if (swapLog.top >= swapLog.base + n + 2 * H.PER_PAGE) n + H.PER_PAGE else n, func(pool : Nat, seq : Nat) {\n'))
print('planted: archive_drop_page')
