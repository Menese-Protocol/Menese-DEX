"""Refusal codes (src/Refuse.mo): every literal refusal text of src/Exchange.mo's update methods, with the code
Refuse.classify gives it, computed by the module itself (moc's interpreter on a generated test). Lines:
  1 every text gets a code, and the texts below get the code they name (one per rule);
  2 a text already carrying a code keeps it, and RC.coded adds a code once.
Writes the full table (text -> code) to <run_dir>/refuse_codes.json, the list points to.
  python3 test/py/refuse_codes.py <run_dir>"""
import json, os, re, subprocess, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '../..'))
MOC = os.environ.get('MOC', '.tmp-items/stackbin/moc')
CORE = os.path.expanduser('~/.cache/mops/packages/core@2.5.0/src')
EXPECT = {
    'trading paused': 'E_PAUSED', 'deposits paused': 'E_PAUSED',
    'not listed': 'E_NOT_LISTED', 'no pool': 'E_NOT_FOUND', 'no position': 'E_NOT_FOUND',
    'not your position': 'E_NOT_OWNER', 'only the share\'s account moves it': 'E_NOT_OWNER',
    'locked position: liquidity cannot be removed by anyone': 'E_LOCKED',
    'token busy, try again': 'E_BUSY', 'deadline passed': 'E_DEADLINE',
    'output below your minimum': 'E_SLIPPAGE', 'too many positions': 'E_LIMIT',
    'an amount at or below the ledger fee cannot be returned': 'E_BELOW_FEE',
    'payment did not arrive: x': 'E_PAYMENT', 'a subaccount is 32 bytes': 'E_INVALID',
}


def texts():
    s = open(os.path.join(ROOT, 'src/Exchange.mo')).read()
    lits = set(re.findall(r'RC\.coded\("((?:[^"\\]|\\.)*)"', s))
    for name in re.findall(r'RC\.coded\(([A-Z_]+_MSG)\)', s):
        m = re.search(r'let ' + name + r'\s*=\s*"((?:[^"\\]|\\.)*)"', s)
        if m: lits.add(m.group(1))
    return sorted(lits | set(EXPECT))


def main(run_dir):
    ts = texts()
    mo = ['import RC "../../src/Refuse";', 'import Debug "mo:core/Debug";', '']
    for t in ts: mo.append(f'Debug.print(RC.text(RC.classify("{t}")) # "\\t" # RC.coded(RC.coded("{t}")));')
    p = os.path.join(ROOT, 'test/mo/refuse_gen.mo'); open(p, 'w').write('\n'.join(mo) + '\n')
    r = subprocess.run([MOC, '--package', 'core', CORE, '-r', p], capture_output=True, text=True, cwd=os.path.dirname(p))
    if r.returncode != 0: print(r.stderr[:2000]); sys.exit(1)
    rows = [x.split('\t', 1) for x in r.stdout.strip().split('\n')]
    assert len(rows) == len(ts), (len(rows), len(ts))
    table = {t: c for t, (c, _) in zip(ts, rows)}
    l1 = all(table[t] == c for t, c in EXPECT.items()) and all(c.startswith('E_') for c in table.values())
    l2 = all(cd == f'{c}: {t}' for t, (c, cd) in zip(ts, rows))
    bad = {t: (table[t], c) for t, c in EXPECT.items() if table[t] != c}
    os.makedirs(run_dir, exist_ok=True)
    json.dump({'lines': {'1': l1, '2': l2}, 'wrong': bad, 'table': table}, open(os.path.join(run_dir, 'refuse_codes.json'), 'w'), indent=1)
    from collections import Counter
    print(Counter(table.values()).most_common())
    print(f'RESULT {"PASS" if l1 and l2 else "FAIL"}: {len(ts)} texts; line 1 {l1} {bad}; line 2 {l2}')


if __name__ == '__main__':
    main(sys.argv[1])
