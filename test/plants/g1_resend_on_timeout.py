"""Plant for docs/TESTS.md, G1: an attempt in doubt is sent again at once, with the identical arguments, and
the ledger's blocks are not read first (the resend-on-timeout path as built before G1). G1-1 and G1-2 must be red,
with two blocks for one memo.
  B_ROOT=<tree> python3 test/plants/g1_resend_on_timeout.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
for v in ('p', 'g'):
    # the gate before F-2 (doubt only) or after it (doubt or an outcome not proven, docs/TESTS.md): either way
    # the whole gate is turned off, so a repeat goes out at once
    old = f'''    if ({v}.doubt) {{
      // '''
    new = f'''    if ({v}.doubt or {v}.state == #unknown) {{
      // '''
    assert s.count(old) + s.count(new) == 1, v
    if s.count(new): s = s.replace(new, f'''    if (({v}.doubt or {v}.state == #unknown) and false) {{
      // ''')
    else: s = s.replace(old, f'''    if ({v}.doubt and false) {{
      // ''')
open(p, 'w').write(s)
print('planted: doubt leads straight to a resend')
