"""Plant for the trapped continuation (docs/TESTS.md, 5-1): the pull continuation traps after the
ledger's reply, on a 777-unit pull's first attempt only. Never applied to src.
Usage: python3 test/plants/finally_pull_first_attempt.py <tree>  (patches <tree>/src/Exchange.mo)"""
import os, re, sys
p = os.path.join(sys.argv[1], 'src/Exchange.mo'); s = open(p).read()
i = s.index('func pullOnce(p : Pull)')
m = re.compile(r'\n( *)switch reply \{\n').search(s, i)
s = s[:m.start()] + '\n' + m.group(1) + 'if (p.amount == 777 and p.attempts == 1) Runtime.trap("planted: pull, first attempt");' + s[m.start():]
open(p, 'w').write(s); print('plant: a 777-unit pull traps after the reply on its first attempt:', p)
