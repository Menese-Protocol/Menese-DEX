"""Mutation test for ledgerModules and the modules tokens' ledgers run: the removal rule leaves tokens' ledgers out of the modules in use. test/py/a58_modules.py line 2 (leaving out a module a token's ledger was last read as is refused) must be red.
  B_ROOT=<tree> python3 test/plants/modules_ignore_tokens.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    for (t in Map.values(tokens)) {
      switch (Map.get(tokenModule, Principal.compare, t.ledger)) {'''
b = '''    for (t in Iter.empty<TokenInfo>()) {
      switch (Map.get(tokenModule, Principal.compare, t.ledger)) {'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: modules_ignore_tokens')
