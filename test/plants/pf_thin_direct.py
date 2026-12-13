"""Mutation test for the route floor: a pool under routeMinUsd is left out of direct trades too, not only of routes
through other pools. test/py/pool_open_fee.py line 14 must be red.
  B_ROOT=<tree> python3 test/plants/pf_thin_direct.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    for (p in poolsBetween(tin, tout).values()) List.add(out, [p]);\n    let hubs'
b = '    for (p in hops(tin, tout).values()) List.add(out, [p]);\n    let hubs'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: pf_thin_direct')
