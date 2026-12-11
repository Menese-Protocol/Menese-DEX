"""Mutation test for ledgerModules and the modules tokens' ledgers run: a listing does not record the module it read. test/py/a58_modules.py line 1 (a listing records its ledger's module) must be red.
  B_ROOT=<tree> python3 test/plants/list_no_module_record.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    Map.add(tokenModule, Principal.compare, ledger, got.mod);
'''
b = '''    ignore got.mod;
'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: list_no_module_record')
