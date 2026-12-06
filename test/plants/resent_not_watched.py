"""Mutation test for the duplicate watch: a payout sent again with a new key after doubt is not watched once paid.
test/py/a43_settle.py line 10 must be red.
  B_ROOT=<tree> python3 test/plants/resent_not_watched.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    let watch = (g.doubt and g.attempts >= 2) or Set.contains(resentAfterDoubt, Nat.compare, g.id);\n'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '    let watch = g.doubt and g.attempts >= 2;\n'))
print('planted: resent_not_watched')
