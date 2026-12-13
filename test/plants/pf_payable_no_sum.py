"""Mutation test for the entry's payment check: two pulls of one token (a pool fee in a token of the pool) are checked
one by one, so a balance that covers each but not both passes the entry. test/py/pool_open_fee.py line 7 must be red.
  B_ROOT=<tree> python3 test/plants/pf_payable_no_sum.py"""
import os
p = os.path.join(os.environ['B_ROOT'], 'src/Exchange.mo'); s = open(p).read()
a = '        case (?i) { let n = List.at(needs, i); List.put(needs, i, (tok, from, n.2 + amount, n.3 + t.fee)) };'
b = '        case (?_) List.add(needs, (tok, from, amount, t.fee));'
assert s.count(a) == 1
open(p, 'w').write(s.replace(a, b))
print('planted: pf_payable_no_sum')
