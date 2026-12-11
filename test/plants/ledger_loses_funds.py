"""A test ledger module that can lose funds: the test ledger (test/ledger/FaultLedger.mo) built with one more method,
loseFunds(account, n), which debits an account and writes no block, as a ledger with a fault in its books would. Never
listed. test/py/a43_settle.py line 5 upgrades a token's ledger to it and makes the exchange's account lose funds, so
that the ledger audit finds a shortfall (auditStop) while the token is in noRepeat.
  B_ROOT=<tree> python3 test/plants/ledger_loses_funds.py; then ./build.sh test/ledger/FaultLedger.mo <out.wasm>"""
import os
p = os.path.join(os.environ['B_ROOT'], 'test/ledger/FaultLedger.mo'); s = open(p).read()
a = '  public func setDedup(on : Bool) : async () { dedupOn := on };\n'
b = a + ('  /// Test variant only: the account loses n with no block written.\n'
         '  public func loseFunds(a : Account, n : Nat) : async () { setBal(a, if (bal(a) >= n) (bal(a) - n : Nat) else 0) };\n')
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: ledger_loses_funds')
