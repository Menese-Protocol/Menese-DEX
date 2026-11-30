"""Plant for docs/TESTS.md, DCA slice times: a draw is not removed when its time is set, so the order is drawn and
re-timed again on every pass. draw_once.py must be red ("drawn once").
  B_ROOT=<tree> python3 test/plants/draw_kept.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = """          case (?dr) {
            Map.remove(dcaDraws, Nat.compare, id);"""
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, """          case (?dr) {"""))
print('planted: a draw is kept after its time is set')
