"""Mutation test for exactly-once calls: the opId lookup is gone (keys are still bound, never read).
test/py/a43_opid.py lines 1, 2 and 4 must be red.
  B_ROOT=<tree> python3 test/plants/opid_no_lookup.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''  func opFind(caller : Principal, op : ?Blob) : ?OpRef {
    let ?b = op else return null;
    Map.get(opIds, Text.compare, opKey(caller, b));
  };'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''  func opFind(_caller : Principal, _op : ?Blob) : ?OpRef { null };'''))
print('planted: opid_no_lookup')
