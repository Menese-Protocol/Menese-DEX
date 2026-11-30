"""Plant for docs/TESTS.md, line ML-04 (blobs): inspect admits any argument size, and swap keeps the caller's fromSubaccount before its checks. Proof 1 (live heap at most 1 MiB) must be red.
  B_ROOT=<tree> python3 test/plants/keep_caller_blob.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/Exchange.mo', '      case _ { isGov(caller) or arg.size() <= 4_096 };', '      case _ { ignore arg; true };'), ('src/Exchange.mo', '  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {\n', '  let plantFrom = Map.empty<Principal, ?Blob>();\n  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {\n    Map.add(plantFrom, Principal.compare, caller, a.fromSubaccount);\n')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: keep_caller_blob')
