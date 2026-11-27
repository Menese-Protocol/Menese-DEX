"""Plant for the entry bounds (docs/TESTS.md, 8-3): removes swap's first-line bounds check. On this build entry_bounds.py
must be red on swap and on no other method.  python3 test/plants/bounds_skip_swap.py <tree>/src/Exchange.mo"""
import re, sys
p = sys.argv[1]; s = open(p).read()
sig = 'public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {\n'
i = s.index(sig) + len(sig)
m = re.compile(r'    switch \(B\.first\(\[[^\n]*\]\)\) \{ case \(\?e\) return #err\(e\); case null \{\} \};\n').match(s, i)
assert m, 'swap first line not found'
s = s[:i] + s[m.end():]
open(p, 'w').write(s)
print('planted: swap without its bounds check')
