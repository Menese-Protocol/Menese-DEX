"""Plant for the journal retention test: rowFinished treats a claim leg as final, so rows with claims are
compacted. The retention test must go red on this build:
  B_ROOT=<tree> python3 test/plants/retention_compact_claims.py"""
import os, sys
p = os.path.join(os.environ.get('B_ROOT', '.'), 'src/Exchange.mo'); s = open(p).read()
old = 'case (#paid _ or #returned or #merged _) {}; case _ return false } }; case null {} };\n    };\n    true'
if s.count(old) != 1: sys.exit('plant: rowFinished not found once')
s = s.replace(old, 'case (#paid _ or #returned or #merged _ or #claim _) {}; case _ return false } }; case null {} };\n    };\n    true')
open(p, 'w').write(s); print('plant: claims count as final in rowFinished')
