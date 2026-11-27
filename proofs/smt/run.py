"""Runs every SMT script and vectors.py; prints each one's exit code. A nonzero code means a FAIL line
(a statement not proved, including 'unknown', or a plant not broken)."""
import os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
scripts = ['m1_muldiv.py', 'm2_amount_delta.py', 'm34_swap_step.py', 'm34_plants.py', 'm4_lemmas.py', 'm3m4_output.py', 'm6_tick.py', 'm6_boundaries.py', 'm7_curve.py', 'm8_round.py', 'm9_band.py', 'vectors.py']
codes = {}
for s in scripts:
    print(f'== {s}', flush=True)
    codes[s] = subprocess.call([sys.executable, os.path.join(here, s)], cwd=here)
print({s: c for s, c in codes.items()})
sys.exit(0 if all(c == 0 for c in codes.values()) else 1)
