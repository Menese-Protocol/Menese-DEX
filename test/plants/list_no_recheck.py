"""Mutation test for listing by a launcher: the refusal checks are not asked again after the ledger calls, so two
listings of one ledger started in the same round both write. test/py/a58_listing.py line 3 (one record, one listing
row, one reply "already listed") must be red.
  B_ROOT=<tree> python3 test/plants/list_no_recheck.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    // The awaits let other messages run: the token may be listed by now, the launcher removed, or its cap reached.
    switch (launchListRefusal(caller, a)) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
'''
assert s.count(a) == 1
s = s.replace(a, '')
open(p, 'w').write(s)
print('planted: list_no_recheck')
