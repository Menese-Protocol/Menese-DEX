"""Mutation test for the dedupe-window path: a doubtful payout of a noRepeat token is sent again with a new key once
its window closes. test/py/a43_settle.py line 9 must be red.
  B_ROOT=<tree> python3 test/plants/window_resend_norepeat.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '          if (doubtful and Map.containsKey(noRepeat, Principal.compare, g.token)) return;\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, ''))
print('planted: window_resend_norepeat')
