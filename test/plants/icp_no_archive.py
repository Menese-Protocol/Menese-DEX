"""Plant for docs/TESTS.md, A2-3: the ICP reader does not follow the archive ranges query_blocks names.
  B_ROOT=<tree> python3 test/plants/icp_no_archive.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '''      for (a in r.archived_blocks.values()) {
        switch (await (with timeout = timeoutSec()) a.callback({ start = a.start; length = a.length })) {'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''      for (a in ([] : [I.ArchivedRange]).values()) {
        switch (await (with timeout = timeoutSec()) a.callback({ start = a.start; length = a.length })) {'''))
print('planted: the ICP reader skips archived blocks')
