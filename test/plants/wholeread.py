"""Reference build for SJ-1 (docs/TESTS.md): SJ with the whole-state read put back beside
the pages, so one canister answers both and statepages.py compares them byte for byte. Test only; not a candidate.
  B_ROOT=<tree> python3 test/plants/wholeread.py [tree]"""
import os, sys

ROOT = os.environ.get('B_ROOT') or (sys.argv[1] if len(sys.argv) > 1 else None) or sys.exit('B_ROOT is the tree')
HERE = os.path.dirname(os.path.abspath(__file__))
WHOLE = open(os.path.join(HERE, '..', '..', 'stage', 'a14', 'statetext_whole.mo')).read()
p = os.path.join(ROOT, 'src/Exchange.mo')
s = open(p).read()
anchor = '  public query func stateTextPage('
i = s.find(anchor)
if i < 0 or s.count(anchor) != 1: sys.exit('reference: stateTextPage not found once')
j = s.rfind('\n\n', 0, i) + 2   # before its doc comment
s = s[:j] + WHOLE + '\n' + s[j:]
for a, b in [('    #stateTextPage : () -> (Nat, ?Nat, Nat);', '    #stateTextPage : () -> (Nat, ?Nat, Nat);\n    #stateText : () -> ();'),
             ('#stateTextPage _ or ', '#stateTextPage _ or #stateText _ or ')]:
    if s.count(a) != 1: sys.exit(f'reference: expected 1 of {a!r}')
    s = s.replace(a, b)
open(p, 'w').write(s)
print('reference: the whole-state read put back beside the pages')
