"""Plant for docs/TESTS.md, line 3-7: a stale activity bucket is added to instead of reset.
  B_ROOT=<tree> python3 test/plants/bucket_no_reset.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''      if (b.start != start) { b.start := start; b.in0 := 0; b.in1 := 0; b.lpFee0 := 0; b.lpFee1 := 0 };'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''      if (b.start != start) { b.start := start };'''))
print('planted: stale buckets are not reset')
