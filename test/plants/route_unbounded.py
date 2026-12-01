"""Plant for the bounded route search: both bounds removed (every candidate planned, no budget check), which is the
search before its bounds. route_worst at tickCap 200 must be red (a trap at the message limit).
  B_ROOT=<tree> python3 test/plants/route_unbounded.py"""
import os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
for plant in ('route_no_budget.py', 'route_no_shortlist.py'):
    subprocess.run([sys.executable, os.path.join(here, plant)], check=True)
print('planted: route_unbounded')
