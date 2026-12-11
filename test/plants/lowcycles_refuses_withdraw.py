"""Mutation test for the low-cycles refusal: removeLiquidity, an exit, is refused under the line as an entry is. test/py/a61_lowcycles.py line 2 (every exit commits under the line) must be red.
  B_ROOT=<tree> python3 test/plants/lowcycles_refuses_withdraw.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '  public shared ({ caller }) func removeLiquidity(position : Nat, liquidity : ?Nat, to : ?Account, opId : ?Blob) : async {\n    #ok : Receipt;\n    #err : Text;\n  } {\n'
b = '  public shared ({ caller }) func removeLiquidity(position : Nat, liquidity : ?Nat, to : ?Account, opId : ?Blob) : async {\n    #ok : Receipt;\n    #err : Text;\n  } {\n    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));\n'
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: lowcycles_refuses_withdraw')
