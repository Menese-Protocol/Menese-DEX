"""Plant for the launch module pieces: the completion check of the joined module's size and SHA-256 is removed,
so a list of pieces that does not make the approved module still puts the joined bytes in use. upload_whole_hash
(lessons.py) must go red on this build:
  B_ROOT=<tree> python3 test/plants/pieces_skip_whole_hash.py"""
import os, sys
p = os.path.join(os.environ.get('B_ROOT', '.'), 'src/Exchange.mo'); s = open(p).read()
old = '    if (all.size() != a.size or Sha256.fromBlob(#sha256, all) != a.sha256) {\n'
if s.count(old) != 1: sys.exit('plant: the completion check not found once')
s = s.replace(old, '    if (false) {\n')
open(p, 'w').write(s); print('plant: the joined module is not checked at completion')
