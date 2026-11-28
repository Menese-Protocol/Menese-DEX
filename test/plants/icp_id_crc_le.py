"""Plant for docs/TESTS.md, A2-1: the account identifier's CRC32 is written little-endian.
  B_ROOT=<tree> python3 test/plants/icp_id_crc_le.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/IcpBlocks.mo'); s = open(p).read()
a = '''      Nat8.fromNat(Nat32.toNat((c >> 24) & 0xFF)), Nat8.fromNat(Nat32.toNat((c >> 16) & 0xFF)),
      Nat8.fromNat(Nat32.toNat((c >> 8) & 0xFF)), Nat8.fromNat(Nat32.toNat(c & 0xFF)),'''
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, '''      Nat8.fromNat(Nat32.toNat(c & 0xFF)), Nat8.fromNat(Nat32.toNat((c >> 8) & 0xFF)),
      Nat8.fromNat(Nat32.toNat((c >> 16) & 0xFF)), Nat8.fromNat(Nat32.toNat((c >> 24) & 0xFF)),'''))
print('planted: the CRC32 of an account identifier is little-endian')
