"""Plant for the refused-pull drain (docs/TESTS.md, 4-3): a pull fails on its first refusal that looks definitive, with no second
attempt and no block search. drain.py plant must be red on it (applyThenFalseErr: the money arrived, the pull failed).
  python3 test/plants/drain_fail_first.py <tree>/src/Exchange.mo"""
import sys
p = sys.argv[1]; s = open(p).read()
old = '            case null { p.definitive := ?why; p.state := #unknown };\n'
assert s.count(old) == 1, 'first refusal branch not found'
s = s.replace(old, '            case null { failPull(p, why) };\n')
open(p, 'w').write(s)
print('planted: a pull fails on its first refusal')
