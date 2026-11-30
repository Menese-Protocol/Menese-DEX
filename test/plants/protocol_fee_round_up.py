"""Plant for docs/TESTS.md, line ML-C3, C5, C10 (april_lp): the DAO share of a swap fee rounds up (v3 feeProtocol rounds down). Proof 2, the fee growth and DAO parts against the v3 replay, must be red.
  B_ROOT=<tree> python3 test/plants/protocol_fee_round_up.py"""
import os
R = os.environ['B_ROOT']
PAIRS = [('src/engine/Pool.mo', '        let d = feeAmount / p.daoDen;', '        let d = (feeAmount + p.daoDen - 1 : Nat) / p.daoDen;')]
for f, a, b in PAIRS:
    p = os.path.join(R, f); s = open(p).read()
    assert s.count(a) == 1, (f, a[:70])
    open(p, 'w').write(s.replace(a, b))
print('planted: protocol_fee_round_up')
