"""Plant for the launch module switch rule: switchWasm puts a checked module in use without waiting for the
launches being built, so a launch that started on module A installs module B. Stage L6 of
test/py/upgrade_launch.py must go red on this build. Run on a copy of the tree:
  B_ROOT=<tree> python3 test/plants/pieces_switch_while_building.py"""
import os, sys
p = os.path.join(os.environ.get('B_ROOT', '.'), 'src/Exchange.mo'); s = open(p).read()
old = '    let ?(w, h) = wasmReady else return false;\n    if (building()) return false;\n'
if s.count(old) != 1: sys.exit('plant: the switch rule not found once')
s = s.replace(old, '    let ?(w, h) = wasmReady else return false;\n')
open(p, 'w').write(s); print('plant: a ready module is put in use while launches are being built')
