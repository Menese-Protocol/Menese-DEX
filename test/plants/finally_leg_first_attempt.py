"""Plant for the trapped continuation (docs/TESTS.md, 5-2): every payout leg's continuation traps
after the ledger's reply, on the leg's first attempt only. Never applied to src.
Usage: python3 test/plants/finally_leg_first_attempt.py <tree>  (patches <tree>/src/Exchange.mo)"""
import os, re, sys
p = os.path.join(sys.argv[1], 'src/Exchange.mo'); s = open(p).read()
i = s.index('func payOnce(g : Leg)')
m = re.compile(r'\n( *)switch reply \{\n').search(s, i)
s = s[:m.start()] + '\n' + m.group(1) + 'if (g.attempts == 1) Runtime.trap("planted: leg, first attempt");' + s[m.start():]
open(p, 'w').write(s); print('plant: every leg traps after the reply on its first attempt:', p)
