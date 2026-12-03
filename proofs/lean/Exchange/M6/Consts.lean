/-
M6, S3 and S4's constants: bounds on log 2 and on L = log √1.0001 (from Mathlib), and every MAGS constant within a
relative 2^-60 of its ideal value 2^128 · √1.0001^(-2^i), checked by the kernel on integers (`decide +kernel`: GMP
arithmetic in the kernel, no axiom beyond the three standard ones).
-/
import Exchange.M6.TickMath
import Mathlib.Analysis.Complex.ExponentialBounds
import Mathlib.Analysis.SpecialFunctions.Log.Deriv

open Real

namespace M6

/-- the log of one tick step, log √1.0001 -/
noncomputable def L : ℝ := Real.log (10001 / 10000) / 2

def D60 : ℕ := 2 ^ 60

/-- MAGS[i]'s ideal value as a fraction num/den of 1 (MAGS[0]: its square): the integers to compare -/
def magNum (i : ℕ) : ℕ := if i = 0 then mag 0 * mag 0 * 10001 else mag i * 10001 ^ (2 ^ (i - 1))
def magDen (i : ℕ) : ℕ := if i = 0 then 2 ^ 256 * 10000 else 2 ^ 128 * 10000 ^ (2 ^ (i - 1))

def magOK (i : ℕ) : Bool :=
  decide (magNum i * D60 ≤ magDen i * (D60 + 1)) && decide (magDen i * (D60 - 1) ≤ magNum i * D60)

theorem magsOK : (List.range 20).all magOK = true := by decide +kernel

theorem magOK_of {i : ℕ} (hi : i < 20) :
    magNum i * D60 ≤ magDen i * (D60 + 1) ∧ magDen i * (D60 - 1) ≤ magNum i * D60 := by
  have := List.all_eq_true.1 magsOK i (List.mem_range.2 hi)
  simpa [magOK] using this

theorem log2_lo : (6931471803 / 10 ^ 10 : ℝ) < Real.log 2 := by
  have := Real.log_two_gt_d9; norm_num at this ⊢; linarith
theorem log2_hi : Real.log 2 < (6931471808 / 10 ^ 10 : ℝ) := by
  have := Real.log_two_lt_d9; norm_num at this ⊢; linarith

theorem log10001_bounds :
    (9999500033 / 10 ^ 14 : ℝ) ≤ Real.log (10001 / 10000) ∧ Real.log (10001 / 10000) ≤ (9999500034 / 10 ^ 14 : ℝ) := by
  have h := Real.abs_log_sub_add_sum_range_le (x := -(1 / 10000)) (by norm_num [abs_of_neg]) 3
  have e : (1 : ℝ) - -(1 / 10000) = 10001 / 10000 := by norm_num
  rw [e] at h
  simp only [Finset.sum_range_succ, Finset.sum_range_zero] at h
  rw [abs_le] at h
  norm_num [abs_of_neg] at h
  constructor <;> linarith [h.1, h.2]

theorem L_lo : (4999750016 / 10 ^ 14 : ℝ) ≤ L := by
  unfold L; linarith [log10001_bounds.1]
theorem L_hi : L ≤ (4999750017 / 10 ^ 14 : ℝ) := by
  unfold L; linarith [log10001_bounds.2]

/-- `log (1 + x) ≤ x` and `log (1 - x) ≥ -2x` for small x, in the form used below -/
theorem log_le_of_le_mul {q : ℝ} (hq : 0 < q) (θ : ℝ) (h : q ≤ 1 + θ) : Real.log q ≤ θ := by
  have := Real.log_le_sub_one_of_pos hq; linarith

theorem log_ge_of_mul_le {q θ : ℝ} (hθ : 0 ≤ θ) (hθ1 : θ ≤ 1 / 2) (h : 1 - θ ≤ q) : -(2 * θ) ≤ Real.log q := by
  have hq : 0 < q := by linarith
  have h1 := Real.one_sub_inv_le_log_of_pos hq
  have h2 : 1 ≤ q * (1 + 2 * θ) := by nlinarith
  have h3 : q⁻¹ ≤ 1 + 2 * θ := by
    have := mul_le_mul_of_nonneg_left h2 (inv_nonneg.2 hq.le)
    rwa [mul_one, ← mul_assoc, inv_mul_cancel₀ hq.ne', one_mul] at this
  linarith

/-- MAGS[i] is the nearest integer to its ideal value 2^128 · √1.0001^(−2^i) (rounding half up): for i ≥ 1,
ideal = 2^128 · 10000^e / 10001^e with e = 2^(i−1), and 2·m·10001^e − 10001^e ≤ 2·2^128·10000^e < 2·m·10001^e + 10001^e;
for i = 0, ideal = √(2^256 · 10000 / 10001), and (2m − 1)²·10001 ≤ 4·2^256·10000 < (2m + 1)²·10001. -/
def magNearest (i : ℕ) : Bool :=
  if i = 0 then
    decide ((2 * mag 0 - 1) ^ 2 * 10001 ≤ 4 * 2 ^ 256 * 10000) &&
      decide (4 * 2 ^ 256 * 10000 < (2 * mag 0 + 1) ^ 2 * 10001)
  else
    decide (2 * mag i * 10001 ^ (2 ^ (i - 1)) ≤ 2 * 2 ^ 128 * 10000 ^ (2 ^ (i - 1)) + 10001 ^ (2 ^ (i - 1))) &&
      decide (2 * 2 ^ 128 * 10000 ^ (2 ^ (i - 1)) < 2 * mag i * 10001 ^ (2 ^ (i - 1)) + 10001 ^ (2 ^ (i - 1)))

/-- every MAGS constant (TickMath.mo 18-29) is the nearest integer to 2^128 · √1.0001^(−2^i), checked by the
kernel on integers; this fixes each constant uniquely -/
theorem mags_nearest : (List.range 20).all magNearest = true := by decide +kernel

theorem mag_nearest {i : ℕ} (hi : 1 ≤ i) (hi2 : i < 20) :
    2 * mag i * 10001 ^ (2 ^ (i - 1)) ≤ 2 * 2 ^ 128 * 10000 ^ (2 ^ (i - 1)) + 10001 ^ (2 ^ (i - 1)) ∧
    2 * 2 ^ 128 * 10000 ^ (2 ^ (i - 1)) < 2 * mag i * 10001 ^ (2 ^ (i - 1)) + 10001 ^ (2 ^ (i - 1)) := by
  have := List.all_eq_true.1 mags_nearest i (List.mem_range.2 hi2)
  simpa [magNearest, show i ≠ 0 by omega] using this

theorem mag0_nearest :
    (2 * mag 0 - 1) ^ 2 * 10001 ≤ 4 * 2 ^ 256 * 10000 ∧ 4 * 2 ^ 256 * 10000 < (2 * mag 0 + 1) ^ 2 * 10001 := by
  have := List.all_eq_true.1 mags_nearest 0 (List.mem_range.2 (by norm_num))
  simpa [magNearest] using this

end M6
