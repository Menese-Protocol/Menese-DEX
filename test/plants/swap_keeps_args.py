"""Plant for docs/TESTS.md, line ML-37 (refused, refused_pull): swap keeps every request's arguments before its checks. ML-37 (at most 64 bytes of live heap per refused request) must be red.
  B_ROOT=<tree> python3 test/plants/swap_keeps_args.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/Exchange.mo', '  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {\n', '  let plantArgs = List.empty<SwapArgs>();\n  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {\n    List.add(plantArgs, a);\n')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: swap_keeps_args')
