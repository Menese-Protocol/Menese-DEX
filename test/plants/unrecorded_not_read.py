"""Mutation test for ledgerModules and the modules tokens' ledgers run: the modules of tokens listed by an earlier build are not read before a ledgerModules change is judged. test/py/a58_modules.py line 4 (the first change judged after the upgrade from the previous release fills them) must be red.
  B_ROOT=<tree> python3 test/plants/unrecorded_not_read.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''      if (not Map.containsKey(tokenModule, Principal.compare, t.ledger)) List.add(unreadTokens, t.ledger);'''
b = '''      ignore t;'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: unrecorded_not_read')
