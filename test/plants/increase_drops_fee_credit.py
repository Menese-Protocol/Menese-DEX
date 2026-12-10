"""Mutation test for increaseLiquidity: the fees the position earned before the add are dropped instead of credited to
it (its fees owed are put back to what they were before the add). test/py/a58_increase.py line 1 (the position's fees
owed equal v3-core's after each increase) must be red.
  B_ROOT=<tree> python3 test/plants/increase_drops_fee_credit.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''    switch (P.mint(p, pos, q.lower, q.upper, liq)) {
      case (#err e) return refundAll("mint: " # e);
      case (#ok((a0, a1))) {
        switch (Map.get(positionBasis, Nat.compare, pos)) {'''
b = '''    let prevPos = Map.get(p.positions, Nat.compare, pos);
    switch (P.mint(p, pos, q.lower, q.upper, liq)) {
      case (#err e) return refundAll("mint: " # e);
      case (#ok((a0, a1))) {
        switch (prevPos, Map.get(p.positions, Nat.compare, pos)) {
          case (?b, ?n) Map.add(p.positions, Nat.compare, pos, { n with owed0 = b.owed0; owed1 = b.owed1 });
          case _ {};
        };
        switch (Map.get(positionBasis, Nat.compare, pos)) {'''
assert s.count(a) == 1
s = s.replace(a, b)
open(p, 'w').write(s)
print('planted: increase_drops_fee_credit')
