"""Plant for SJ-5 (docs/TESTS.md): every page after a section's first leaves out its first
item (the item at the page boundary). Applied to the reference build (SJ + the whole-state read), so statepages.py's
byte comparison (SJ-1) must be red on it.
  B_ROOT=<tree> python3 test/plants/state_page_drop_boundary.py [tree]"""
import os, sys

ROOT = os.environ.get('B_ROOT') or (sys.argv[1] if len(sys.argv) > 1 else None) or sys.exit('B_ROOT is the tree')
p = os.path.join(ROOT, 'src/Exchange.mo')
s = open(p).read()
a = '''      seen += 1;
      if (seen <= skip) return false;
      got += 1;
      true'''
b = '''      seen += 1;
      if (seen <= skip) return false;
      got += 1;
      not (skip > 0 and seen == skip + 1)'''
if s.count(a) != 1: sys.exit(f'plant: expected 1 of want(), found {s.count(a)}')
open(p, 'w').write(s.replace(a, b))
print('planted: the first item of every page after the first is left out')
