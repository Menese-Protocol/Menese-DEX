"""Runs proofs/smt/run.py and checks its output against the statuses docs/TESTS.md ("SMT") states.

  tools/fv-venv/bin/python tools/check_smt.py [<log file>]

run.py exits 1 by design: three statements are "unknown" as one formula within the 600 s limit and are proved as
a lemma chain in m4_lemmas.py instead. This check passes (exit 0) when
  - the only FAIL lines are exactly those three, each "unknown (expected unsat)", and
  - every script other than m2_amount_delta.py and m34_swap_step.py (the two that hold them) exits 0, m4_lemmas.py
    and vectors.py included.
Anything else fails (exit 1): another FAIL line, a missing one of the three (a changed status is a change to
review), or a script exiting nonzero."""
import ast, os, re, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED_FAIL = {
    'FAIL M2 amount0 monotone in the interval width (round up): unknown (expected unsat)',
    'FAIL M4 exact input: amountIn + feeAmount <= amountRemaining: unknown (expected unsat)',
    'FAIL M4 exact input: the next price lies between the current price and the target: unknown (expected unsat)',
}
EXPECTED_NONZERO = {'m2_amount_delta.py', 'm34_swap_step.py'}

p = subprocess.run([sys.executable, os.path.join(ROOT, 'proofs', 'smt', 'run.py')], capture_output=True, text=True)
out = p.stdout + p.stderr
if len(sys.argv) > 1:
    with open(sys.argv[1], 'w') as f:
        f.write(out)
fails = {l.strip() for l in out.splitlines() if l.startswith('FAIL')}
codes_line = next((l for l in reversed(out.splitlines()) if l.startswith('{') and l.endswith('}')), None)
codes = ast.literal_eval(codes_line) if codes_line else {}
passes = sum(1 for l in out.splitlines() if l.startswith('PASS'))

problems = []
for f in sorted(fails - EXPECTED_FAIL):
    problems.append(f'unexpected: {f}')
for f in sorted(EXPECTED_FAIL - fails):
    problems.append(f'stated "unknown" but not reported so: {f}')
if not codes:
    problems.append('run.py printed no exit codes')
for s, c in codes.items():
    if s in EXPECTED_NONZERO and c != 1:
        problems.append(f'{s} exit {c}, expected 1 (its stated unknown)')
    if s not in EXPECTED_NONZERO and c != 0:
        problems.append(f'{s} exit {c}, expected 0')
print(f'PASS lines {passes}; FAIL lines {len(fails)} ({len(fails & EXPECTED_FAIL)} of the 3 stated unknowns); scripts {len(codes)}')
for x in problems:
    print('  ' + x)
print('RESULT ' + ('PASS' if not problems else 'FAIL') + ': SMT statuses as docs/TESTS.md states')
sys.exit(0 if not problems else 1)
