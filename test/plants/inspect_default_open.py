"""Mutation test (D2): inspect's last arm back to `isGov(caller) or arg.size() <= 4_096`.
test/py/inspect_lint.py must be red.
  B_ROOT=<tree> python3 test/plants/inspect_default_open.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '      case _ false;\n    };\n  };\n};'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '      case _ { isGov(caller) or arg.size() <= 4_096 };\n    };\n  };\n};'))
print('planted: inspect_default_open')
