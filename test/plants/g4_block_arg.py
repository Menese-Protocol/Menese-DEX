"""Plant for docs/TESTS.md, G4: a test-only method that takes a ledger and a block index from the caller.
G4 must be red on it.
  B_ROOT=<tree> python3 test/plants/g4_block_arg.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''  public func activateSettings() : async Bool { activateDue() };'''
assert s.count(a) == 1
s = s.replace(a, a + '''
  public shared func creditFromBlock(ledger : Principal, block : Nat) : async () { ignore (ledger, block) };''')
a2 = '''    #getPendingSettings : () -> ();'''
assert s.count(a2) == 1
s = s.replace(a2, a2 + '''\n    #creditFromBlock : () -> (Principal, Nat);''')
open(p, 'w').write(s)
print('planted: a method taking a caller-supplied block index')
