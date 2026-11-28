"""Probe build for docs/TESTS.md, D-2 (proof of the byte budget): PAGE_BYTES of 2,000 bytes, so the
pages of the test state are cut by bytes before the item cap. A probe is expected green, unlike a plant.
  B_ROOT=<tree> python3 test/probes/page_bytes_small.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''  let PAGE_BYTES = 1_000_000;'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''  let PAGE_BYTES = 2_000;'''))
print('probe: PAGE_BYTES 2,000')
