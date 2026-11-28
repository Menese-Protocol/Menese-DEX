"""Plant for docs/TESTS.md, A1-3: clearOne clears whatever round its pool holds, without checking that it is
still due (both checks, before and after its first await).
  B_ROOT=<tree> python3 test/plants/clear_no_recheck.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
for a in ('''    let still = switch (Map.get(rounds, Nat.compare, pid)) { case (?rd) rd.dueAt <= now() and poolStopped(pid) == null and not paused; case null false };
    if (not still) { meterClearSkips += 1; return };
''', '''    let again = switch (Map.get(rounds, Nat.compare, pid)) { case (?rd) rd.dueAt <= now() and poolStopped(pid) == null and not paused; case null false };
    if (not again) { clearStarted := null; meterClearSkips += 1; return };
'''):
    assert s.count(a) == 1, a[:60]
    s = s.replace(a, '')
open(p, 'w').write(s)
print('planted: no still-due re-check')
