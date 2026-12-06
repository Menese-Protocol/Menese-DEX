"""Mutation test for candles: a step inside an open bucket no longer moves its close. The candle
line (test/py/history_check.py, in gate 1 and test/py/a43_history.py line 2) must be red.
  B_ROOT=<tree> python3 test/plants/candle_wrong_close.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/History.mo'); s = open(p).read()
a = '          c.close := px;\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, ''))
print('planted: candle_wrong_close')
