"""Plant for docs/TESTS.md, cancel exits: a cancel waits for the clear even when the round cannot clear (a
stopped pool, a round past dueAt + roundSec). cancel_at_clear's C4 and C5 must be red.
  B_ROOT=<tree> python3 test/plants/cancel_never_at_once.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "    if (not paused and clearable) {"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, "    if (not paused and (clearable or true)) {"))
print('planted: a cancel waits for the clear even when the round cannot clear')
