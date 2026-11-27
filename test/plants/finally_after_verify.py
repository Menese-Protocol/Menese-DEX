"""Plant for the trapped continuation (docs/TESTS.md, 5-3): a 777-unit pull traps after
verifyBlock's await has answered "match", on its first attempt only. Never applied to src.
Usage: python3 test/plants/finally_after_verify.py <tree>  (patches <tree>/src/Exchange.mo)"""
import os, sys
p = os.path.join(sys.argv[1], 'src/Exchange.mo'); s = open(p).read()
i = s.index('func pullOnce(p : Pull)')
old = 'case (#match) creditPull(p, b);'
j = s.index(old, i)
s = s[:j] + 'case (#match) { if (p.amount == 777 and p.attempts == 1) Runtime.trap("planted: after verifyBlock"); creditPull(p, b) };' + s[j + len(old):]
open(p, 'w').write(s); print('plant: a 777-unit pull traps after verifyBlock on its first attempt:', p)
