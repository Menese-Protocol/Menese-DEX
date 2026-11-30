"""Plant for docs/TESTS.md, DCA slice times: the drawn offset is always 0, so each DCA slice is due at its base
(fixed slice times). The A5 sweep must be red.
  B_ROOT=<tree> python3 test/plants/dca_fixed_time.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = "                    let dsec = v % (j + 1);"
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, "                    let dsec = 0 * (v % (j + 1));"))
print('planted: a DCA slice is due at its base')
