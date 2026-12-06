"""Mutation test for the duplicate watch: a payout found applied twice trips the breaker but does not stop the token's
payouts (no auditStop). test/py/a43_settle.py line 8 must be red.
  B_ROOT=<tree> python3 test/plants/dup_no_stop.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
i = s.index('        Map.add(auditStop, Principal.compare, w.token, "two blocks (')
j = s.index('\n', i) + 1
open(p, 'w').write(s[:i] + s[j:])
print('planted: dup_no_stop')
