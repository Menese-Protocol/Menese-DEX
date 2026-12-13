"""Plant for the order of the last clear: an order's rest trades after the round's batch instead of before it, so the
batch's members buy at the price before the push. test/py/rounds_cap.py line 4 must be red (the joiner's round trip
wins).
  B_ROOT=<tree> python3 test/plants/rc_rest_after_batch.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
for a, b in (('    do {\n      let stay = List.empty<Live>();\n', '    let restLater = List.empty<Live>();\n    do {\n      let stay = List.empty<Live>();\n'),
             ('restSwap(o.r, o.q, o.g)\n        else List.add(stay, o);', 'List.add(restLater, o)\n        else List.add(stay, o);'),
             ('    // Carried orders join the waiting ones for the next round, in id order (Round.solve takes increasing ids).\n',
              '    for (o in List.values(restLater)) restSwap(o.r, o.q, o.g);\n    // Carried orders join the waiting ones for the next round, in id order (Round.solve takes increasing ids).\n')):
    assert s.count(a) == 1, a
    s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: rc_rest_after_batch')
