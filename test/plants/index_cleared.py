"""Plant for the compacted-row index (R2): every compaction pass clears the
index at its end, so a compacted row's chain index is lost. R1, and retention's receipt check, must be red.
  B_ROOT=<tree> python3 test/plants/index_cleared.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "      addCompacted(id, first + k);\n      k += 1;\n    };\n"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, a + "    Map.clear(compactedSegments);\n    Map.clear(compactedLate);\n"))
print('planted: index_cleared')
