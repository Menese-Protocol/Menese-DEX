"""Mutation test for the exit rule: collectFees refuses when either token's breaker is on.
test/py/a43_exits.py must be red on every token-breaker state.
  B_ROOT=<tree> python3 test/plants/exit_breaker_check.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '    if (pr.locked) return #err(RC.coded("locked position: its fees are collected with collectLaunchFees"));\n'
assert s.count(a) == 1
b = a + ('    switch (Map.get(pools, Nat.compare, pr.pool)) {\n'
         '      case (?x) { for (tk in [x.token0, x.token1].values()) { switch (Map.get(tokens, Principal.compare, tk)) { case (?t) { if (t.breaker) return #err("token breaker on") }; case null {} } } };\n'
         '      case null {};\n'
         '    };\n')
open(p, 'w').write(s.replace(a, b))
print('planted: exit_breaker_check')
