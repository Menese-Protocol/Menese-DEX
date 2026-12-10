"""Mutation test for listing: the ledger's module is not judged against ledgerModules, so a ledger of unknown origin
is listed. test/py/a58_listing.py line 2 ((c) a module not on the list) must be red.
  B_ROOT=<tree> python3 test/plants/list_no_module_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    switch (await* moduleKnown(ledger)) {
      case (#ok _) {};
      case (#err e or #unknown e) return #err(e);
    };
    let icp = '''
assert s.count(a) == 1
s = s.replace(a, '''    switch (await* moduleKnown(ledger)) {
      case (#ok _) {};
      case (#err _ or #unknown _) {};
    };
    let icp = ''')
open(p, 'w').write(s)
print('planted: list_no_module_check')
