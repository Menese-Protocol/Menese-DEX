"""Plant for docs/TESTS.md "Memory soak": a real leak. swap, addLiquidity and
placeStanding each add their arguments to a hidden stable list that nothing reads or frees. The soak must be red on G1
(live data) or G2 (memory) over the second half.
  B_ROOT=<tree> python3 test/plants/soak_keeps_ops.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
PAIRS = [
    ("  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {\n",
     "  let plantSwaps = List.empty<SwapArgs>();\n  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {\n    List.add(plantSwaps, a);\n"),
    ("  public shared ({ caller }) func addLiquidity(a : AddArgs) : async { #ok : Receipt; #err : Text } {\n",
     "  let plantAdds = List.empty<AddArgs>();\n  public shared ({ caller }) func addLiquidity(a : AddArgs) : async { #ok : Receipt; #err : Text } {\n    List.add(plantAdds, a);\n"),
    ("  public shared ({ caller }) func placeStanding(a : PlaceArgs) : async { #ok : StandingView; #err : Text } {\n",
     "  let plantPlaces = List.empty<PlaceArgs>();\n  public shared ({ caller }) func placeStanding(a : PlaceArgs) : async { #ok : StandingView; #err : Text } {\n    List.add(plantPlaces, a);\n"),
]
for a, b in PAIRS:
    assert s.count(a) == 1, a[:60]
    s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: soak_keeps_ops')
