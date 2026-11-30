"""Plant for docs/TESTS.md, line ML-C6 (refusals): swap's zero-amount refusal advances the row id. ML-C6 (a), rowCount unchanged on an entry refusal, must be red.
  B_ROOT=<tree> python3 test/plants/refusal_takes_row_id.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/Exchange.mo', '  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {\n', '  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {\n    if (a.amountIn == 0) nextId += 1;   // the zero-amount refusal below takes a row id\n')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: refusal_takes_row_id')
