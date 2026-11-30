"""Plant for docs/TESTS.md, line ML-40 (fmt_id): any id passes the entry bound, and the "no pool" refusal formats the id. ML-40 must be red (quote traps, or the swap's cost).
  B_ROOT=<tree> python3 test/plants/fmt_id_unbounded.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/engine/Bounds.mo', '  public func ids(v : [Nat]) : Bool { for (x in v.vals()) { if (x >= ID_LIMIT) return false }; true };', '  public func ids(v : [Nat]) : Bool { ignore v; true };'), ('src/Exchange.mo', '#err(if (pid < nextId) "no pool " # Nat.toText(pid) else "no pool with that id")', '#err("no pool " # Nat.toText(pid))')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: fmt_id_unbounded')
