"""Plant for the drain's cursor, L-4 (docs/TESTS.md, 4-6): the sweeper's walk starts from the first open item on every sweep,
instead of its saved cursor. drain.py fair must be red on it (items past the first quota are never attempted).
  python3 test/plants/drain_cursor_reset.py <tree>/src/Exchange.mo"""
import sys
p = sys.argv[1]; s = open(p).read()
old = '      let (pullScan, pullNext) = scan(openPulls, pullCursor);\n'
assert s.count(old) == 1, 'walk start not found'
s = s.replace(old, '      pullCursor := 0; legCursor := 0;\n' + old)
open(p, 'w').write(s)
print('planted: the walk starts from the first item every sweep')
