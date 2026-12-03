/-
`lake exe m6check < vectors`: the M6 transcription (Exchange/M6/TickMath.lean) against reference values, read from
stdin as lines `R <tick> <getSqrtRatioAtTick(tick)>` and `Q <price> <getTickAtSqrtRatio(price) or ->`.
A test of the transcription, not a proof. Prints counts and the first difference; exit 0 when nothing differs.
-/
import Exchange.M6.TickMath

open M6

def main : IO UInt32 := do
  let stdin ← IO.getStdin
  let mut nr := 0
  let mut nq := 0
  let mut bad := 0
  let mut first := ""
  repeat
    let line ← stdin.getLine
    if line.isEmpty then break
    match (line.trimAscii.toString.splitOn " ") with
    | ["R", t, v] =>
      nr := nr + 1
      let tick : Int := t.toInt!
      if getSqrtRatioAtTick tick != some v.toNat! then
        bad := bad + 1
        if first.isEmpty then first := s!"R {t}: lean {getSqrtRatioAtTick tick} ref {v}"
    | ["Q", p, v] =>
      nq := nq + 1
      let ref : Option Int := if v == "-" then none else some v.toInt!
      if getTickAtSqrtRatio p.toNat! != ref then
        bad := bad + 1
        if first.isEmpty then first := s!"Q {p}: lean {getTickAtSqrtRatio p.toNat!} ref {v}"
    | _ => pure ()
  IO.println s!"M6CHECK ratio lookups {nr}, tick lookups {nq}, differ {bad}{if first.isEmpty then "" else "; first " ++ first}"
  return (if bad == 0 then 0 else 1)
