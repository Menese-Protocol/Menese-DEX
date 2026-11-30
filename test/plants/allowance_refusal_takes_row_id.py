"""Plant for docs/TESTS.md, line ML-37w (refused_windows, refused_pull_windows, with
ML37W_ENTRY=1): swap's allowance refusal at entry advances the row id. ML-37w (b) under 3b, state and rowCount
unchanged across the windows, must be red.
  B_ROOT=<tree> python3 test/plants/allowance_refusal_takes_row_id.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/Exchange.mo', '    switch (await* payable([(a.tokenIn, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn)])) { case (?e) return #err(e); case null {} };', '    switch (await* payable([(a.tokenIn, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn)])) { case (?e) { nextId += 1; return #err(e) }; case null {} };')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: allowance_refusal_takes_row_id')
