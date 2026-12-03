/-
M6: getTickAtSqrtRatio for every price, by the analytic route S1-S6.

  m6:            for every r in [MIN_SQRT_RATIO, MAX_SQRT_RATIO), the returned t has
                 getSqrtRatioAtTick t ≤ r < getSqrtRatioAtTick (t + 1), with MIN_TICK ≤ t < MAX_TICK;
  m6_none:       outside that range it returns none;
  m5_strictMono: getSqrtRatioAtTick is strictly increasing on [MIN_TICK, MAX_TICK], so t is unique.

S1 the width: 0 ≤ tickHi − tickLow ≤ 1, from A + B < 2^128 alone. S2 (Log2.lean) and S3 (Ratio.lean) the two error
bounds. S4 the multiplier C against log 2 / L, from Mathlib's bounds on log 2 and the series for log 1.0001.
S5 the bracket: getSqrtRatioAtTick(tickLow) ≤ r and r < getSqrtRatioAtTick(tickHi + 1), each with a margin of
about 4.9·10^-7 in logs against the 2^-30 of S3. S6 the final choice. No step enumerates ticks.
-/
import Exchange.M6.Log2

open Real

set_option maxRecDepth 8000

namespace M6

/-- U256.floorDiv by 2^128 is the floor -/
theorem floorDiv_spec (x : ℤ) :
    (Q128 : ℤ) * floorDiv x Q128 ≤ x ∧ x < (Q128 : ℤ) * (floorDiv x Q128 + 1) := by
  unfold floorDiv Q128
  split_ifs with h <;> push_cast <;> omega

theorem floorDiv_real (x : ℤ) :
    (floorDiv x Q128 : ℝ) ≤ (x : ℝ) / 2 ^ 128 ∧ (x : ℝ) / 2 ^ 128 < (floorDiv x Q128 : ℝ) + 1 := by
  obtain ⟨h1, h2⟩ := floorDiv_spec x
  have hQ : ((Q128 : ℤ) : ℝ) = 2 ^ 128 := by norm_num [Q128]
  have h1' : ((Q128 : ℤ) : ℝ) * (floorDiv x Q128 : ℝ) ≤ (x : ℝ) := by exact_mod_cast h1
  have h2' : (x : ℝ) < ((Q128 : ℤ) : ℝ) * ((floorDiv x Q128 : ℝ) + 1) := by exact_mod_cast h2
  rw [hQ] at h1' h2'
  constructor
  · rw [le_div_iff₀ (by positivity)]; linarith
  · rw [div_lt_iff₀ (by positivity)]; linarith

/-- **S1.** tickHi − tickLow is 0 or 1, for any value of the log2 -/
theorem width (sp : ℕ) : tickLow sp ≤ tickHi sp ∧ tickHi sp ≤ tickLow sp + 1 := by
  unfold tickLow tickHi
  obtain ⟨a1, a2⟩ := floorDiv_spec (log2Of sp * C - A)
  obtain ⟨b1, b2⟩ := floorDiv_spec (log2Of sp * C + B)
  unfold A B Q128 at *
  constructor <;> omega

/-- the ends of the range, by evaluation -/
theorem ratio_min : getSqrtRatioAtTick MIN_TICK = some MIN_SQRT_RATIO := by decide +kernel
theorem ratio_max : getSqrtRatioAtTick MAX_TICK = some MAX_SQRT_RATIO := by decide +kernel

theorem m6_none (r : ℕ) (h : r < MIN_SQRT_RATIO ∨ MAX_SQRT_RATIO ≤ r) : getTickAtSqrtRatio r = none := by
  unfold getTickAtSqrtRatio
  rw [if_pos (by omega)]

/-- **S4.** The multiplier C (TickMath.mo 77) times L is log 2, to within 2·10^-10 -/
theorem C_L : |((C : ℝ) / 2 ^ 64) * L - Real.log 2| ≤ 2 / 10 ^ 10 := by
  have h2 := Real.log_two_near_10
  have hl1 := L_lo; have hl2 := L_hi
  rw [abs_le] at h2 ⊢
  have hc : ((C : ℤ) : ℝ) / 2 ^ 64 = 255738958999603826347141 / 18446744073709551616 := by norm_num [C]
  rw [hc]
  constructor <;> nlinarith [h2.1, h2.2]

/-- a value getSqrtRatioAtTick returns in range is positive -/
theorem ratio_pos {t : ℤ} {v : ℕ} (ht : t.natAbs ≤ 887272) (hv : getSqrtRatioAtTick t = some v) : 0 < v := by
  obtain ⟨w, hw, hb⟩ := ratio_log t ht
  rw [hv] at hw; cases hw
  by_contra h0
  have : v = 0 := by omega
  subst this
  simp only [Nat.cast_zero, Real.log_zero, zero_sub, abs_neg] at hb
  have htR : |(t : ℝ)| ≤ 887272 := by
    have : |t| ≤ 887272 := by rw [Int.abs_eq_natAbs]; exact_mod_cast ht
    rw [← Int.cast_abs]; exact_mod_cast this
  have h2 := log2_lo; have hL := L_hi; have hL0 := L_pos
  have : |(t : ℝ) * L| ≤ 887272 * L := by rw [abs_mul, abs_of_pos hL0]; exact mul_le_mul_of_nonneg_right htR hL0.le
  rw [abs_le] at hb this
  linarith [hb.2, this.1]

theorem natAbs_le_of {t : ℤ} (h1 : MIN_TICK ≤ t) (h2 : t ≤ MAX_TICK) : t.natAbs ≤ 887272 := by
  unfold MIN_TICK at h1; unfold MAX_TICK at h2; omega

/-- **M6.** For every price r in the domain, getTickAtSqrtRatio returns the tick t with
getSqrtRatioAtTick t ≤ r < getSqrtRatioAtTick (t + 1). -/
theorem m6 (r : ℕ) (h1 : MIN_SQRT_RATIO ≤ r) (h2 : r < MAX_SQRT_RATIO) :
    ∃ t a b, getTickAtSqrtRatio r = some t ∧ MIN_TICK ≤ t ∧ t < MAX_TICK ∧
      getSqrtRatioAtTick t = some a ∧ getSqrtRatioAtTick (t + 1) = some b ∧ a ≤ r ∧ r < b := by
  -- the constants and the price's log
  have hL0 := L_pos; have hLlo := L_lo; have hLhi := L_hi; have h2lo := log2_lo; have h2hi := log2_hi
  have hr0 : 0 < r := lt_of_lt_of_le (by norm_num [MIN_SQRT_RATIO]) h1
  have hrR : (0 : ℝ) < r := by exact_mod_cast hr0
  set X := Real.log r - 96 * Real.log 2 with hX
  obtain ⟨g1, g2⟩ := log2_bound r h1 h2
  set ℓ : ℝ := (log2Of r : ℝ) / 2 ^ 64 with hℓ
  -- the range of X, from the two ends (S3 at MIN_TICK and MAX_TICK)
  obtain ⟨vmin, hvmin, bmin⟩ := ratio_log MIN_TICK (by decide)
  obtain ⟨vmax, hvmax, bmax⟩ := ratio_log MAX_TICK (by decide)
  rw [ratio_min] at hvmin; rw [ratio_max] at hvmax; cases hvmin; cases hvmax
  have hmn : (MIN_TICK : ℝ) = -887272 := by norm_num [MIN_TICK]
  have hmx : (MAX_TICK : ℝ) = 887272 := by norm_num [MAX_TICK]
  rw [hmn, abs_le] at bmin; rw [hmx, abs_le] at bmax
  have hXlo : -887272 * L - 1 / 2 ^ 30 ≤ X := by
    have : Real.log (MIN_SQRT_RATIO : ℕ) ≤ Real.log r :=
      Real.log_le_log (by norm_num [MIN_SQRT_RATIO]) (by exact_mod_cast h1)
    linarith [bmin.1]
  have hXhi : X < 887272 * L + 1 / 2 ^ 30 := by
    have : Real.log r < Real.log (MAX_SQRT_RATIO : ℕ) := Real.log_lt_log hrR (by exact_mod_cast h2)
    linarith [bmax.2]
  -- |ℓ| ≤ 65, and the multiplier's error times ℓ
  have hℓ1 : ℓ < 65 := by
    have : ℓ * Real.log 2 < 65 * Real.log 2 := by linarith
    exact lt_of_mul_lt_mul_right this (by linarith)
  have hℓ2 : -65 < ℓ := by
    have : -65 * Real.log 2 < ℓ * Real.log 2 := by
      have : (0 : ℝ) ≤ Real.log 2 / 2 ^ 14 := by positivity
      have : Real.log 2 / 2 ^ 14 ≤ 1 := by rw [div_le_one (by positivity)]; linarith
      linarith
    exact lt_of_mul_lt_mul_right this (by linarith)
  have hcl := C_L
  have hprod : |ℓ * (((C : ℝ) / 2 ^ 64) * L - Real.log 2)| ≤ 65 * (2 / 10 ^ 10) := by
    rw [abs_mul]
    exact mul_le_mul (by rw [abs_le]; constructor <;> linarith) hcl (abs_nonneg _) (by norm_num)
  rw [abs_le] at hprod
  -- S5: the bracket, from the floor of each estimate
  obtain ⟨w1, w2⟩ := width r
  set lo := tickLow r with hlo
  set hi := tickHi r with hhi
  clear_value lo hi
  obtain ⟨lo1, _⟩ := floorDiv_real (log2Of r * C - A)
  obtain ⟨_, hi2⟩ := floorDiv_real (log2Of r * C + B)
  have ea : ((log2Of r * C - A : ℤ) : ℝ) / 2 ^ 128 = ℓ * ((C : ℝ) / 2 ^ 64) - (A : ℝ) / 2 ^ 128 := by
    rw [hℓ]; push_cast; ring
  have eb : ((log2Of r * C + B : ℤ) : ℝ) / 2 ^ 128 = ℓ * ((C : ℝ) / 2 ^ 64) + (B : ℝ) / 2 ^ 128 := by
    rw [hℓ]; push_cast; ring
  rw [ea] at lo1; rw [eb] at hi2
  have hloR : (lo : ℝ) = (floorDiv (log2Of r * C - A) Q128 : ℝ) := by rw [hlo]; rfl
  have hhiR : (hi : ℝ) = (floorDiv (log2Of r * C + B) Q128 : ℝ) := by rw [hhi]; rfl
  rw [← hloR] at lo1; rw [← hhiR] at hi2
  have hA : (A : ℝ) / 2 ^ 128 = 3402992956809132418596140100660247210 / 2 ^ 128 := by norm_num [A]
  have hB : (B : ℝ) / 2 ^ 128 = 291339464771989622907027621153398088495 / 2 ^ 128 := by norm_num [B]
  rw [hA] at lo1; rw [hB] at hi2
  have K1 : (lo : ℝ) * L < X - 1 / 2 ^ 29 := by
    have := mul_le_mul_of_nonneg_right lo1 hL0.le
    nlinarith [hprod.2]
  have K2 : X + 1 / 2 ^ 29 < ((hi : ℝ) + 1) * L := by
    have := mul_lt_mul_of_pos_right hi2 hL0
    nlinarith [hprod.1]
  -- the range of hi
  have hhiMin : MIN_TICK ≤ hi := by
    have : (-887272 : ℝ) * L < ((hi : ℝ) + 1) * L := by linarith
    have := lt_of_mul_lt_mul_right this hL0.le
    have : (-887272 : ℤ) < hi + 1 := by exact_mod_cast this
    unfold MIN_TICK; omega
  have hhiMax : hi ≤ MAX_TICK := by
    have hfl : (hi : ℝ) ≤ ℓ * ((C : ℝ) / 2 ^ 64) + 291339464771989622907027621153398088495 / 2 ^ 128 := by
      have := (floorDiv_real (log2Of r * C + B)).1; rw [eb, hB, ← hhiR] at this; exact this
    have : (hi : ℝ) * L < (887272 + 1) * L := by
      have := mul_le_mul_of_nonneg_right hfl hL0.le
      nlinarith [hprod.2]
    have := lt_of_mul_lt_mul_right this hL0.le
    have : hi < (887272 + 1 : ℤ) := by exact_mod_cast this
    unfold MAX_TICK; omega
  -- getSqrtRatioAtTick at lo (when in range) is below r, at hi + 1 (when in range) above r
  have below : MIN_TICK ≤ lo → ∃ a, getSqrtRatioAtTick lo = some a ∧ a < r := by
    intro hl
    obtain ⟨a, ha, hb⟩ := ratio_log lo (natAbs_le_of hl (by omega))
    refine ⟨a, ha, ?_⟩
    have hapos : (0 : ℝ) < a := by exact_mod_cast ratio_pos (natAbs_le_of hl (by omega)) ha
    rw [abs_le] at hb
    exact_mod_cast (Real.log_lt_log_iff hapos hrR).1 (by linarith [hb.2])
  have above : hi + 1 ≤ MAX_TICK → ∃ b, getSqrtRatioAtTick (hi + 1) = some b ∧ r < b := by
    intro hh
    obtain ⟨b, hb', hb⟩ := ratio_log (hi + 1) (natAbs_le_of (by omega) hh)
    refine ⟨b, hb', ?_⟩
    have hbpos : (0 : ℝ) < b := by exact_mod_cast ratio_pos (natAbs_le_of (by omega) hh) hb'
    rw [abs_le] at hb
    push_cast at hb
    exact_mod_cast (Real.log_lt_log_iff hrR hbpos).1 (by linarith [hb.1])
  -- S6: the final choice
  have hdom : ¬ (r < MIN_SQRT_RATIO ∨ r ≥ MAX_SQRT_RATIO) := by omega
  have hmaxv : getSqrtRatioAtTick MAX_TICK = some MAX_SQRT_RATIO := ratio_max
  have hminv : getSqrtRatioAtTick MIN_TICK = some MIN_SQRT_RATIO := ratio_min
  have hMM : MIN_TICK < MAX_TICK := by decide
  by_cases heq : lo = hi
  · -- one candidate
    have hloMin : MIN_TICK ≤ lo := heq ▸ hhiMin
    obtain ⟨a, ha, har⟩ := below hloMin
    have hltMax : lo < MAX_TICK := by
      rcases lt_or_eq_of_le (heq ▸ hhiMax : lo ≤ MAX_TICK) with h | h
      · exact h
      · rw [h, hmaxv] at ha; cases ha; omega
    obtain ⟨b, hb, hrb⟩ := above (by rw [← heq]; omega)
    refine ⟨lo, a, b, ?_, hloMin, hltMax, ha, by rw [heq]; exact hb, har.le, hrb⟩
    unfold getTickAtSqrtRatio
    rw [if_neg hdom, ← hlo, ← hhi, if_pos heq]
  · -- two candidates: hi = lo + 1, and the code compares getSqrtRatioAtTick hi with r
    have hsucc : hi = lo + 1 := by omega
    obtain ⟨p, hp, hpb⟩ := ratio_log hi (natAbs_le_of hhiMin hhiMax)
    have hres : getTickAtSqrtRatio r = if p ≤ r then some hi else some lo := by
      unfold getTickAtSqrtRatio
      rw [if_neg hdom, ← hlo, ← hhi, if_neg heq, hp]
    rw [hres]
    by_cases hpr : p ≤ r
    · rw [if_pos hpr]
      have hltMax : hi < MAX_TICK := by
        rcases lt_or_eq_of_le hhiMax with h | h
        · exact h
        · rw [h, hmaxv] at hp; cases hp; omega
      obtain ⟨b, hb, hrb⟩ := above (by omega)
      exact ⟨hi, p, b, rfl, hhiMin, hltMax, hp, hb, hpr, hrb⟩
    · rw [if_neg hpr]
      have hloMin : MIN_TICK ≤ lo := by
        by_contra hc
        have : hi = MIN_TICK := by unfold MIN_TICK at *; omega
        rw [this, hminv] at hp; cases hp; exact hpr h1
      obtain ⟨a, ha, har⟩ := below hloMin
      refine ⟨lo, a, p, rfl, hloMin, by omega, ha, by rw [← hsucc]; exact hp, har.le, by omega⟩

/-- **M5**, from S3: getSqrtRatioAtTick is strictly increasing on [MIN_TICK, MAX_TICK], so the t of `m6` is the
only tick with ratio(t) ≤ r < ratio(t + 1). -/
theorem m5_strictMono : StrictMonoOn (fun t => (getSqrtRatioAtTick t).getD 0) (Set.Icc MIN_TICK MAX_TICK) := by
  intro x hx y hy hxy
  obtain ⟨a, ha, hab⟩ := ratio_log x (natAbs_le_of hx.1 hx.2)
  obtain ⟨b, hb, hbb⟩ := ratio_log y (natAbs_le_of hy.1 hy.2)
  simp only [ha, hb, Option.getD_some]
  have hapos : (0 : ℝ) < a := by exact_mod_cast ratio_pos (natAbs_le_of hx.1 hx.2) ha
  have hbpos : (0 : ℝ) < b := by exact_mod_cast ratio_pos (natAbs_le_of hy.1 hy.2) hb
  have hxy' : (x : ℝ) + 1 ≤ y := by exact_mod_cast hxy
  have hL0 := L_pos; have hLlo := L_lo
  have : (x : ℝ) * L + L ≤ (y : ℝ) * L := by nlinarith
  rw [abs_le] at hab hbb
  exact_mod_cast (Real.log_lt_log_iff hapos hbpos).1 (by linarith [hab.2, hbb.1])

end M6
