"""Plant for docs/TESTS.md, R2: every compaction pass clears the range index at its end, so a
compacted row's chain index is lost. R1, and retention's receipt check, must be red.
  B_ROOT=<tree> python3 test/plants/index_cleared.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "    addCompactedIds(arr, compactedCount - arr.size() : Nat);\n"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, a + "    Map.clear(compactedRanges);\n"))
print('planted: index_cleared')
