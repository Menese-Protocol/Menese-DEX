"""Write the plant patches (AC-2). Each plant is one textual change to one file, kept as a unified diff that
scripts/plant.sh applies to a temporary copy. usage: python3 -I plants/make.py"""
import difflib, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PLANTS = {
  # L1-a: the doubt rule believes a repeated refusal without the block search (TLA+ NoProofRule)
  'P1-no-block-search': ('Exchange/Journal/Model.lean',
    "      else if readFound U s i then setI s i (credit U i) false r (s.doubt i)\n      else setI s i (absent U i r).1 (absent U i r).2 r (s.doubt i)",
    "      else setI s i (absent U i r).1 (absent U i r).2 r (s.doubt i)"),
  # L1-a: IC-1 dropped: a call that timed out is kept as one that may still execute, whatever lateApply says
  'P2-no-ic1': ('Exchange/Journal/Model.lean',
    "          late := if s.msg i = .timedout ∧ P.lateApply = true\n                  then Function.update s.late i (insert (s.sentCreated i) (s.late i)) else s.late }\n      else none\n  -- Reply(i, FALSE)",
    "          late := if s.msg i = .timedout\n                  then Function.update s.late i (insert (s.sentCreated i) (s.late i)) else s.late }\n      else none\n  -- Reply(i, FALSE)"),
  # L1-a: the window path makes new arguments without reading the blocks
  'P3-window-no-read': ('Exchange/Journal/Model.lean',
    "        if !ok then some s\n        else if readFound U s i then some (setI s i (credit U i) false (s.defin i) (s.doubt i))\n        else if U.isPull i then some (setI s i .failed false (s.defin i) (s.doubt i))",
    "        if !ok then some s\n        else if U.isPull i then some (setI s i .failed false (s.defin i) (s.doubt i))"),
  # L1-a: the dedup hypothesis dropped from the safety theorem
  'P4-no-dedup': ('Exchange/Journal/Safety.lean',
    "  dd : P.dedup = true ∨ (P.searchFirst = true ∧ P.searchUnknown = true)",
    "  dd : True"),
  # L1-a, L1-c: a reply Ok credited without verifyBlock
  'P5-ok-no-verify': ('Exchange/Journal/Model.lean',
    "      if ok then setI s i (if readFound U s i then credit U i else .unknown) false (s.defin i) (s.doubt i)",
    "      if ok then setI s i (credit U i) false (s.defin i) (s.doubt i)"),
  # L1-b: a paid leg can be taken again as a claim
  'P6-retake-paid': ('Exchange/Journal/Model.lean',
    "      if U.isPull i = false ∧ s.st i = .claim ∧ under s.retakes P.maxRetakes = true then",
    "      if U.isPull i = false ∧ (s.st i = .claim ∨ s.st i = .paid) ∧ under s.retakes P.maxRetakes = true then"),
  # M6 S2: the squaring step rounds up
  'Q1-square-rounds-up': ('Exchange/M6/TickMath.lean',
    "  let r := r * r / 2 ^ 127\n",
    "  let r := (r * r + 2 ^ 127 - 1) / 2 ^ 127\n"),
  # M6 S5: the upper offset B lowered by 2^124
  'Q2-B-lowered': ('Exchange/M6/TickMath.lean',
    "def B : Int := 291339464771989622907027621153398088495",
    "def B : Int := 291339464771989622907027621153398088495 - 2 ^ 124"),
  # M6 S3: one digit of MAGS[7] changed
  'Q3-mags7-digit': ('Exchange/M6/TickMath.lean',
    "0xfe5dee046a99a2a811c461f1969c3053",
    "0xfe5dee046a99a2a811c461f1969c3153"),
}

for name, (f, old, new) in PLANTS.items():
    src = open(os.path.join(ROOT, f)).read()
    assert src.count(old) == 1, (name, src.count(old))
    dst = src.replace(old, new)
    d = difflib.unified_diff(src.splitlines(True), dst.splitlines(True), 'a/' + f, 'b/' + f)
    open(os.path.join(ROOT, 'plants', name + '.patch'), 'w').write(''.join(d))
    print('wrote', name)
