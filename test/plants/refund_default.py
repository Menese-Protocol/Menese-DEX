"""Plant for docs/TESTS.md, B5-1 and B5-2: returned money goes to the caller's default account.
  B_ROOT=<tree> python3 test/plants/refund_default.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''  func backTo(r : Row, token : Principal) : Account {
'''
assert s.count(a) == 1
s = s.replace(a, a + '''    if (r.id >= 0) return { owner = r.caller; subaccount = null };
''')
open(p, 'w').write(s)
print('planted: returns to the default account')
