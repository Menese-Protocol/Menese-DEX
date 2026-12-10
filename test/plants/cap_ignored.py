"""Mutation test for the DAO's position cap per owner: the cap the DAO set is not read (every owner has
maxPositionsPerOwner). test/py/a58_cap.py line 1 (an owner with a DAO cap adds past maxPositionsPerOwner) must be red.
  B_ROOT=<tree> python3 test/plants/cap_ignored.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    switch (Map.get(ownerCap, Principal.compare, owner)) {
      case (?c) c;
      case null settings.maxPositionsPerOwner;
    };'''
b = '''    settings.maxPositionsPerOwner;'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: cap_ignored')
