/-
M6: the transcription of src/math/TickMath.mo (sha256 51ad16ea…) and U256.floorDiv
(src/math/U256.mo 71-73), line for line, on Lean's exact `Nat` and `Int` as Motoko's. Core Lean only, so the
transcription check (`lake exe m6check`) compiles without Mathlib.
-/
namespace M6

def MIN_TICK : Int := -887272
def MAX_TICK : Int := 887272
def MIN_SQRT_RATIO : Nat := 4295128739
def MAX_SQRT_RATIO : Nat := 1461446703485210103287273052203988822378723970342
def Q128 : Nat := 2 ^ 128
def TWO_32 : Nat := 2 ^ 32
def MAX_U256 : Nat := 2 ^ 256 - 1

/-- TickMath.mo 18-29 -/
def MAGS : List Nat := [
  0xfffcb933bd6fad37aa2d162d1a594001, 0xfff97272373d413259a46990580e213a,
  0xfff2e50f5f656932ef12357cf3c7fdcc, 0xffe5caca7e10e4e61c3624eaa0941cd0,
  0xffcb9843d60f6159c9db58835c926644, 0xff973b41fa98c081472e6896dfb254c0,
  0xff2ea16466c96a3843ec78b326b52861, 0xfe5dee046a99a2a811c461f1969c3053,
  0xfcbe86c7900a88aedcffc83b479aa3a4, 0xf987a7253ac413176f2b074cf7815e54,
  0xf3392b0822b70005940c7a398e4b70f3, 0xe7159475a2c29b7443b29c7fa6e889d9,
  0xd097f3bdfd2022b8845ad8f792aa5825, 0xa9f746462d870fdf8a65dc1f90e061e5,
  0x70d869a156d2a1b890bb3df62baf32f7, 0x31be135f97d08fd981231505542fcfa6,
  0x9aa508b5b7a84e1c677de54f3e99bc9, 0x5d6af8dedb81196699c329225ee604,
  0x2216e584f5fa1ea926041bedfe98, 0x48a170391f7dc42444e8fa2]

def mag (i : Nat) : Nat := MAGS.getD i 0

/-- the product loop (TickMath.mo 36-43): bit i of `a` multiplies by MAGS[i], for i = 1 … 19 -/
def ratioLoop (a : Nat) : Nat :=
  (List.range' 1 19).foldl (fun r i => if a.testBit i then r * mag i / Q128 else r)
    (if a % 2 = 1 then mag 0 else Q128)

/-- getSqrtRatioAtTick (TickMath.mo 32-46); `none` where v3-core reverts -/
def getSqrtRatioAtTick (tick : Int) : Option Nat :=
  let absTick := tick.natAbs
  if absTick > 887272 then none
  else
    let r := ratioLoop absTick
    let r := if tick > 0 then MAX_U256 / r else r
    some (r / TWO_32 + (if r % TWO_32 = 0 then 0 else 1))

/-- msb (TickMath.mo 53-61) -/
def msb (x : Nat) : Nat :=
  let steps : List (Nat × Nat) :=
    [(128, 2 ^ 128), (64, 2 ^ 64), (32, 2 ^ 32), (16, 2 ^ 16), (8, 256), (4, 16), (2, 4)]
  let mr := steps.foldl (fun (mr : Nat × Nat) (sp : Nat × Nat) =>
    if mr.2 ≥ sp.2 then (mr.1 + sp.1, mr.2 / sp.2) else mr) (0, x)
  if mr.2 > 1 then mr.1 + 1 else mr.1

/-- U256.floorDiv (U256.mo 71-73) -/
def floorDiv (x : Int) (d : Nat) : Int :=
  if x ≥ 0 then x / (d : Int) else -((-x + (d : Int) - 1) / (d : Int))

/-- one squaring step of the log2 loop (TickMath.mo 72-74): the new `r` and whether bit `b` is set -/
def sqStep (r : Nat) : Nat × Bool :=
  let r := r * r / 2 ^ 127
  if r / Q128 = 1 then (r / 2, true) else (r, false)

/-- the loop over bits 63 … 50 (TickMath.mo 70-76) -/
def log2Loop : List Nat → Nat → Int → Nat × Int
  | [], r, l => (r, l)
  | b :: bs, r, l =>
    let (r', f) := sqStep r
    log2Loop bs r' (if f then l + 2 ^ b else l)

def BITS : List Nat := [63, 62, 61, 60, 59, 58, 57, 56, 55, 54, 53, 52, 51, 50]

def C : Int := 255738958999603826347141
def A : Int := 3402992956809132418596140100660247210
def B : Int := 291339464771989622907027621153398088495

/-- the normalisation into [2^127, 2^128) (TickMath.mo 68) -/
def norm (ratio m : Nat) : Nat := if m ≥ 128 then ratio / 2 ^ (m - 127) else ratio * 2 ^ (127 - m)

/-- the log2 before the loop: the integer part, msb − 128, in Q64 (TickMath.mo 69) -/
def l0Of (m : Nat) : Int := ((m : Int) - 128) * 2 ^ 64

/-- the log2 loop's final (r, log2) for `sp`, over the bits `bits` (TickMath.mo 66-76: ratio = sp · 2^32,
m = msb ratio, the normalisation, the loop from (m − 128) · 2^64) -/
def log2PairWith (bits : List Nat) (sp : Nat) : Nat × Int :=
  log2Loop bits (norm (sp * TWO_32) (msb (sp * TWO_32))) (l0Of (msb (sp * TWO_32)))

/-- the fixed-point log2 of `sp · 2^32` as Q128.128, scaled by 2^64, over the bits `bits` -/
def log2OfWith (bits : List Nat) (sp : Nat) : Int := (log2PairWith bits sp).2

/-- the fixed-point log2 of `sp · 2^32`: the loop over bits 63 … 50 -/
def log2Of (sp : Nat) : Int := log2OfWith BITS sp

-- The equations are stated for a variable list of bits: with the concrete BITS, the kernel's check of such an
-- equation reduces the loop on a symbolic price and does not finish. `log2Of_eq` then needs one unfolding only.
theorem log2Of_eq (sp : Nat) : log2Of sp = log2OfWith BITS sp := rfl
theorem log2OfWith_eq (bits : List Nat) (sp : Nat) :
    log2OfWith bits sp = (log2Loop bits (norm (sp * TWO_32) (msb (sp * TWO_32))) (l0Of (msb (sp * TWO_32)))).2 := rfl

def tickLow (sp : Nat) : Int := floorDiv (log2Of sp * C - A) Q128
def tickHi (sp : Nat) : Int := floorDiv (log2Of sp * C + B) Q128

/-- getTickAtSqrtRatio (TickMath.mo 64-85); `none` where v3-core reverts -/
def getTickAtSqrtRatio (sp : Nat) : Option Int :=
  if sp < MIN_SQRT_RATIO ∨ sp ≥ MAX_SQRT_RATIO then none
  else
    let lo := tickLow sp
    let hi := tickHi sp
    if lo = hi then some lo
    else
      match getSqrtRatioAtTick hi with
      | none => none
      | some p => if p ≤ sp then some hi else some lo

end M6
