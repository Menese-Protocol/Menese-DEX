"""Mutation test for launcher shares: the share is taken from the LPs' fees (at collectFees) instead of the DAO's
part. Books stay whole; test/py/a43_share.py line 2 (LP fees equal with and without a share) must be red.
  B_ROOT=<tree> python3 test/plants/share_from_lp.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''        addLeg(r, rec.token0, caller, dest, c0, "fees");
        addLeg(r, rec.token1, caller, dest, c1, "fees");
        paid(position, 0, 0, c0, c1);'''
b = '''        let (s0, s1) = switch (Map.get(poolShare, Nat.compare, pr.pool)) {
          case (?sh) { creditShare(sh.to, rec.token0, c0 * sh.bps / 10_000); creditShare(sh.to, rec.token1, c1 * sh.bps / 10_000); (c0 * sh.bps / 10_000, c1 * sh.bps / 10_000) };
          case null (0, 0);
        };
        addLeg(r, rec.token0, caller, dest, c0 - s0 : Nat, "fees");
        addLeg(r, rec.token1, caller, dest, c1 - s1 : Nat, "fees");
        paid(position, 0, 0, c0, c1);'''
assert s.count(a) == 1
s = s.replace(a, b)
c = '    let sh = shareOf(pid, amt);\n'
assert s.count(c) == 1
s = s.replace(c, '    let sh = 0 * shareOf(pid, amt);\n')
open(p, 'w').write(s)
print('planted: share_from_lp')
