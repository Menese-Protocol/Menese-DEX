"""TV-2 line 2 (pass line in docs/TESTS.md, "TV-2"): reads a tv2.py run and decides it.

  python3 test/py/tv2_line2.py <tv2 out dir> reject     # the build with the R7 gap
  python3 test/py/tv2_line2.py <tv2 out dir> accept     # a build without it

reject: at least one payout trace is rejected. For every rejected trace, the first line it rejects is the leg's
  re-queue: state "queued", applied >= 1, at least W - M seconds after the trace's first line (the window path),
  following a line that was not "queued". A subsequent line of the same trace shows applied >= 2 (the second payout the
  re-queue leads to). R7 is red.
accept: nothing rejected, at least one trace accepted, no errors; R7 is green."""
import json, os, re, sys

out, mode = sys.argv[1], sys.argv[2]
res = None
for dp, _, fs in os.walk(out):
    if 'result.json' in fs: res = json.load(open(os.path.join(dp, 'result.json')))
findings = []
if res is None: findings.append('no result.json under the run')
r7 = None                     # R7's own verdict: the 'pass' field of the record tv2.py prints after "R7 "
stdout = os.path.join(out, 'stdout.txt')
if os.path.exists(stdout):
    m = re.search(r"^R7 \{.*'pass': (True|False)", open(stdout).read(), re.M)
    if m: r7 = m.group(1) == 'True'
if res is not None:
    w, mg = res['bounds']['W'], res['bounds']['M']
    rej = res.get('rejected') or {}
    if mode == 'reject':
        if not rej: findings.append('nothing rejected')
        for key, item in rej.items():
            lines, k = item['lines'], item['matched']
            if k >= len(lines): findings.append(f'{key}: rejected past its last line'); continue
            t, st, applied = lines[k][0], lines[k][1], lines[k][2]
            prev = lines[k - 1][1] if k > 0 else None
            if st != 'queued' or applied < 1 or t - lines[0][0] < w - mg or prev == 'queued':
                findings.append(f'{key}: first rejected line {k + 1} is {lines[k]} (previous {prev}), not the re-queue with a block held')
            if not any(l[2] >= 2 for l in lines[k + 1:]): findings.append(f'{key}: no subsequent line with applied 2')
            print(f'{key}: rejected at line {k + 1} of {len(lines)}: {lines[k]}; subsequent lines {lines[k + 1:]}')
        if r7 is not False: findings.append(f'R7 not red: {r7}')
    else:
        if rej: findings.append(f'{len(rej)} rejected')
        if not res.get('accepted'): findings.append('nothing accepted')
        if res.get('errors'): findings.append(f'errors {res["errors"]}')
        if r7 is not True: findings.append(f'R7 not green: {r7}')
for f in findings: print('FINDING', f)
print(f'RESULT {"PASS" if not findings else "FAIL"}: TV-2 line 2, {mode}; findings {len(findings)}')
sys.exit(0 if not findings else 1)
