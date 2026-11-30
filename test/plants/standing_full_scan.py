"""Plant (docs/TESTS.md): SO-7: every pool check reads every order of the exchange.
  B_ROOT=<tree> python3 test/plants/standing_full_scan.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    let ?avg = a else { ps.lastAvg := null; return (0, 0, 0) };\n    ps.lastAvg := ?avg;'
assert s.count(a) == 1, s.count(a)
open(p, 'w').write(s.replace(a, '    var scanned = 0;\n    for (o in Map.values(standings)) { if (o.pool == pid and o.state == #active and o.level <= o.level) scanned += 1 };\n    if (scanned > 1_000_000_000) Runtime.trap("scan");\n    let ?avg = a else { ps.lastAvg := null; return (0, 0, 0) };\n    ps.lastAvg := ?avg;'))
print('planted: each pool check reads every order')
