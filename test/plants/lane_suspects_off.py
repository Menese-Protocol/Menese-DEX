"""Mutation test for a trap in a lane: the pass does not mark the items of a lane that trapped, so they are not worked
alone at their next try. test/py/fewer_messages.py line trap (on the probe build test/probes/lane_trap.py, applied
after this plant) must be red.
  B_ROOT=<tree> python3 test/plants/lane_suspects_off.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '          else if (trapped) { for (w in ws.values()) suspectAdd(w); laneTraps += 1 }'
b = '          else if (trapped) { laneTraps += 1 }'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: lane_suspects_off')
