"""Mutation test for the low-cycles refusal: swap checks the cycles after its pull and swap instead of before. test/py/a61_lowcycles.py line 1 (nothing moves under the line) must be red.
  B_ROOT=<tree> python3 test/plants/lowcycles_pulls_first.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    if (paused) return #err(RC.coded("trading paused"));\n    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));\n    if (a.amountIn == 0) return #err(RC.coded("amount is zero"));\n    if (a.amountIn <= ledgerFee(a.tokenIn)) return #err(RC.coded(BELOW_IN_MSG));\n    switch (tokenOpen(a.tokenIn)) {'
b = '    if (paused) return #err(RC.coded("trading paused"));\n    if (a.amountIn == 0) return #err(RC.coded("amount is zero"));\n    if (a.amountIn <= ledgerFee(a.tokenIn)) return #err(RC.coded(BELOW_IN_MSG));\n    switch (tokenOpen(a.tokenIn)) {'
assert s.count(a) == 1
s = s.replace(a, b)
a = '    ignore newPull(r, a.tokenIn, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn);\n    await* advance(r);\n    entryReply(r);\n  };'
b = '    ignore newPull(r, a.tokenIn, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn);\n    await* advance(r);\n    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));\n    entryReply(r);\n  };'
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: lowcycles_pulls_first')
