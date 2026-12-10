"""Mutation test for the position transfer: acceptPosition leaves the position in the old owner's index. test/py/a58_transfer.py line 1 (the owner indexes move) must be red.
  B_ROOT=<tree> python3 test/plants/transfer_keeps_old_index.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''        Set.remove(s, Nat.compare, position);
        if (Set.size(s) == 0) Map.remove(ownerPositions, Principal.compare, from);'''
b = '''        ignore s;'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: transfer_keeps_old_index')
