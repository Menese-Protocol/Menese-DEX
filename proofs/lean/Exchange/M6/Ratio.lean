/-
M6, S3: getSqrtRatioAtTick's own error bound. For every tick t with |t| ≤ 887272 it returns some v with
|log v − (96 log 2 + t·L)| ≤ 2^-30, where L = log √1.0001: v is 2^96 · √1.0001^t to a relative 2^-30.
The terms: the 20 floored products (each within 2^-61, the running value staying above 2^62), the MAGS constants
(each within 2^-59, from the kernel's integer check `magsOK`), the inversion for t > 0, and the final rounding up
by 2^32 (within 2^-31).
-/
import Exchange.M6.Consts
open Real
namespace M6

theorem mag_pos {i : ℕ} (hi : i < 20) : 0 < mag i := by
  have : (List.range 20).all (fun i => decide (0 < mag i)) = true := by decide +kernel
  simpa using List.all_eq_true.1 this i (List.mem_range.2 hi)

/-- num/den within 2^-60 of 1, from the kernel's integer check -/
theorem q_bounds {i : ℕ} (hi : i < 20) :
    (1 - 1 / 2 ^ 60 : ℝ) ≤ (magNum i : ℝ) / magDen i ∧ (magNum i : ℝ) / magDen i ≤ 1 + 1 / 2 ^ 60 := by
  obtain ⟨h1, h2⟩ := magOK_of hi
  have hd0 : 0 < magDen i := by unfold magDen; split_ifs <;> positivity
  have hden : (0 : ℝ) < magDen i := by exact_mod_cast hd0
  have c1 : (magNum i : ℝ) * 2 ^ 60 ≤ magDen i * (2 ^ 60 + 1) := by
    have := (Nat.cast_le (α := ℝ)).2 h1; push_cast [D60] at this; linarith
  have c2 : (magDen i : ℝ) * (2 ^ 60 - 1) ≤ magNum i * 2 ^ 60 := by
    have := (Nat.cast_le (α := ℝ)).2 h2
    rw [Nat.cast_mul, Nat.cast_mul, Nat.cast_sub (by norm_num [D60])] at this
    push_cast [D60] at this; linarith
  constructor
  · rw [le_div_iff₀ hden]
    have e : (1 - 1 / 2 ^ 60 : ℝ) * magDen i = magDen i * (2 ^ 60 - 1) / 2 ^ 60 := by field_simp
    rw [e, div_le_iff₀ (by positivity)]; linarith
  · rw [div_le_iff₀ hden]
    have e : (1 + 1 / 2 ^ 60 : ℝ) * magDen i = magDen i * (2 ^ 60 + 1) / 2 ^ 60 := by field_simp
    rw [e, le_div_iff₀ (by positivity)]; linarith

theorem L_eq : L = (Real.log 10001 - Real.log 10000) / 2 := by
  unfold L; rw [Real.log_div (by norm_num) (by norm_num)]

theorem logq_eq {i : ℕ} (hi : i < 20) :
    Real.log ((magNum i : ℝ) / magDen i) =
      (if i = 0 then 2 else 1) * (Real.log (mag i) - (128 * Real.log 2 - 2 ^ i * L)) := by
  have hm : (0 : ℝ) < mag i := by exact_mod_cast mag_pos hi
  rw [L_eq]
  by_cases h0 : i = 0
  · subst h0
    have en : (magNum 0 : ℝ) = (mag 0 : ℝ) ^ 2 * 10001 := by simp [magNum]; ring
    have ed : (magDen 0 : ℝ) = (2 : ℝ) ^ 256 * 10000 := by norm_num [magDen]
    rw [en, ed, Real.log_div (by positivity) (by positivity), Real.log_mul (by positivity) (by norm_num),
      Real.log_mul (by positivity) (by norm_num), Real.log_pow, Real.log_pow]
    simp; ring
  · obtain ⟨k, rfl⟩ : ∃ k, i = k + 1 := ⟨i - 1, by omega⟩
    have en : (magNum (k + 1) : ℝ) = (mag (k + 1) : ℝ) * (10001 : ℝ) ^ (2 ^ k) := by simp [magNum]
    have ed : (magDen (k + 1) : ℝ) = (2 : ℝ) ^ 128 * (10000 : ℝ) ^ (2 ^ k) := by norm_num [magDen]
    rw [en, ed, Real.log_div (by positivity) (by positivity), Real.log_mul (by positivity) (by positivity),
      Real.log_mul (by positivity) (by positivity), Real.log_pow, Real.log_pow, Real.log_pow]
    simp only [Nat.add_eq_zero_iff, one_ne_zero, and_false, if_false, one_mul]
    push_cast; rw [pow_succ]; ring

theorem log_mag {i : ℕ} (hi : i < 20) :
    |Real.log (mag i) - (128 * Real.log 2 - 2 ^ i * L)| ≤ 1 / 2 ^ 59 := by
  obtain ⟨ql, qu⟩ := q_bounds hi
  have hq0 : (0 : ℝ) < (magNum i : ℝ) / magDen i := lt_of_lt_of_le (by norm_num) ql
  have lu := log_le_of_le_mul hq0 _ qu
  have ll := log_ge_of_mul_le (θ := 1 / 2 ^ 60) (by positivity) (by norm_num) ql
  rw [logq_eq hi] at lu ll
  rw [abs_le]
  have e : (2 : ℝ) * (1 / 2 ^ 60) = 1 / 2 ^ 59 := by norm_num
  set X := Real.log (mag i) - (128 * Real.log 2 - 2 ^ i * L)
  split_ifs at lu ll
  · constructor <;> linarith
  · constructor <;> linarith [show (1 : ℝ) / 2 ^ 60 ≤ 1 / 2 ^ 59 by norm_num]

/-- a floored quotient, when large, loses at most 2^-61 of its log -/
theorem log_floor_div (p q : ℕ) (hq : 0 < q) (h : 2 ^ 62 * q ≤ p) :
    Real.log p - Real.log q - 1 / 2 ^ 61 ≤ Real.log (p / q : ℕ) ∧ Real.log (p / q : ℕ) ≤ Real.log p - Real.log q := by
  have hqr : (0 : ℝ) < q := by exact_mod_cast hq
  have hpr : (2 : ℝ) ^ 62 * q ≤ p := by exact_mod_cast h
  have hp : (0 : ℝ) < p := lt_of_lt_of_le (by positivity) hpr
  have hfl : ((p / q : ℕ) : ℝ) ≤ (p : ℝ) / q := Nat.cast_div_le
  have hfl2 : (p : ℝ) / q - 1 < ((p / q : ℕ) : ℝ) := by
    have h1 : p < q * (p / q + 1) := Nat.lt_mul_div_succ p hq
    have h1' : (p : ℝ) < q * ((p / q : ℕ) + 1) := by exact_mod_cast h1
    rw [div_sub_one hqr.ne', div_lt_iff₀ hqr]; linarith
  have hx62 : (2 : ℝ) ^ 62 ≤ (p : ℝ) / q := by rw [le_div_iff₀ hqr]; linarith
  have hf0 : (0 : ℝ) < (p / q : ℕ) := by
    have : (1 : ℝ) ≤ (p : ℝ) / q - 1 := by
      have : (2 : ℝ) ≤ 2 ^ 62 := by norm_num
      linarith
    linarith
  have hlx : Real.log ((p : ℝ) / q) = Real.log p - Real.log q := Real.log_div hp.ne' hqr.ne'
  constructor
  · have hr : 1 - 1 / 2 ^ 62 ≤ ((p / q : ℕ) : ℝ) / ((p : ℝ) / q) := by
      have hxpos : (0 : ℝ) < (p : ℝ) / q := lt_of_lt_of_le (by positivity) hx62
      rw [le_div_iff₀ hxpos]
      have : (1 - 1 / 2 ^ 62) * ((p : ℝ) / q) = (p : ℝ) / q - ((p : ℝ) / q) / 2 ^ 62 := by ring
      rw [this]
      have : 1 ≤ ((p : ℝ) / q) / 2 ^ 62 := by rw [le_div_iff₀ (by positivity)]; linarith
      linarith
    have := log_ge_of_mul_le (θ := 1 / 2 ^ 62) (by positivity) (by norm_num) hr
    rw [Real.log_div hf0.ne' (by positivity), hlx] at this
    have e : (2 : ℝ) * (1 / 2 ^ 62) = 1 / 2 ^ 61 := by norm_num
    linarith
  · rw [← hlx]; exact Real.log_le_log hf0 hfl

/-- the error allowed per step of the product loop -/
noncomputable def eps : ℝ := 1 / 2 ^ 58

theorem eps_pos : 0 < eps := by unfold eps; positivity

/-- the invariant of the product loop after the bits below `j` -/
def LoopInv (a j r : ℕ) : Prop :=
  0 < r ∧ |Real.log r - (128 * Real.log 2 - ((a % 2 ^ j : ℕ) : ℝ) * L)| ≤ j * eps

theorem log_Q128 : Real.log ((Q128 : ℕ) : ℝ) = 128 * Real.log 2 := by
  rw [show ((Q128 : ℕ) : ℝ) = (2 : ℝ) ^ 128 by norm_num [Q128], Real.log_pow]; norm_num

theorem L_pos : 0 < L := lt_of_lt_of_le (by norm_num) L_lo

theorem loop_step (a : ℕ) (ha : a ≤ 887272) {i r : ℕ} (hi : i < 20) (h : LoopInv a i r) :
    LoopInv a (i + 1) (if a.testBit i then r * mag i / Q128 else r) := by
  obtain ⟨hr, hb⟩ := h
  have hmod : a % 2 ^ (i + 1) = a % 2 ^ i + 2 ^ i * ((a / 2 ^ i) % 2) := Nat.mod_pow_succ
  have hbit : a.testBit i = decide (a / 2 ^ i % 2 = 1) := Nat.testBit_eq_decide_div_mod_eq
  have hj : ((i + 1 : ℕ) : ℝ) * eps = i * eps + eps := by push_cast; ring
  by_cases hb1 : a / 2 ^ i % 2 = 1
  · rw [hbit, if_pos (by simp [hb1])]
    rw [hb1, mul_one] at hmod
    have hm := mag_pos hi
    have hlm := log_mag hi
    have hcast : ((a % 2 ^ (i + 1) : ℕ) : ℝ) = ((a % 2 ^ i : ℕ) : ℝ) + 2 ^ i := by rw [hmod]; push_cast; ring
    have hale : ((a % 2 ^ (i + 1) : ℕ) : ℝ) ≤ 887272 := by exact_mod_cast (Nat.mod_le _ _).trans ha
    have haL : ((a % 2 ^ (i + 1) : ℕ) : ℝ) * L ≤ 887272 * L := mul_le_mul_of_nonneg_right hale L_pos.le
    have hieps : (i : ℝ) * eps ≤ 20 * eps :=
      mul_le_mul_of_nonneg_right (by exact_mod_cast hi.le) eps_pos.le
    have hrr : (0 : ℝ) < r := by exact_mod_cast hr
    have hmr : (0 : ℝ) < mag i := by exact_mod_cast hm
    have hlogprod : Real.log ((r * mag i : ℕ) : ℝ) = Real.log r + Real.log (mag i) := by
      push_cast; exact Real.log_mul hrr.ne' hmr.ne'
    rw [abs_le] at hb hlm
    have h2lo := log2_lo; have hLhi := L_hi
    have heps : eps = 1 / 2 ^ 58 := rfl
    have hbig : 2 ^ 62 * Q128 ≤ r * mag i := by
      have e : Real.log ((2 ^ 62 * Q128 : ℕ) : ℝ) = 190 * Real.log 2 := by
        rw [show ((2 ^ 62 * Q128 : ℕ) : ℝ) = (2 : ℝ) ^ 190 by norm_num [Q128], Real.log_pow]; norm_num
      have hl : Real.log ((2 ^ 62 * Q128 : ℕ) : ℝ) < Real.log ((r * mag i : ℕ) : ℝ) := by
        rw [hlogprod, e]
        rw [hcast] at haL
        have : (20 : ℝ) * eps ≤ 1 / 2 ^ 50 := by rw [heps]; norm_num
        linarith [hb.1, hlm.1]
      have hpos : (0 : ℝ) < ((r * mag i : ℕ) : ℝ) := by push_cast; positivity
      have := (Real.log_lt_log_iff (by norm_num [Q128]) hpos).1 hl
      exact_mod_cast this.le
    obtain ⟨f1, f2⟩ := log_floor_div (r * mag i) Q128 (by norm_num [Q128]) hbig
    have hfl0 : 0 < r * mag i / Q128 := Nat.div_pos (le_trans (by norm_num [Q128]) hbig) (by norm_num [Q128])
    refine ⟨hfl0, ?_⟩
    rw [hcast, hj, abs_le]
    rw [hlogprod, log_Q128] at f1 f2
    have : (1 : ℝ) / 2 ^ 59 + 1 / 2 ^ 61 ≤ eps := by rw [heps]; norm_num
    constructor <;> linarith [hb.1, hb.2, hlm.1, hlm.2]
  · have hb0 : a / 2 ^ i % 2 = 0 := by omega
    rw [hbit, if_neg (by simp [hb1])]
    rw [hb0, mul_zero, add_zero] at hmod
    refine ⟨hr, ?_⟩
    rw [hmod, hj]
    linarith [eps_pos]

theorem loop_inv (a : ℕ) (ha : a ≤ 887272) :
    ∀ n s r, s + n = 20 → LoopInv a s r →
      LoopInv a 20 ((List.range' s n).foldl (fun r i => if a.testBit i then r * mag i / Q128 else r) r) := by
  intro n
  induction n with
  | zero => intro s r h hr; simp only [Nat.add_zero] at h; subst h; simpa using hr
  | succ n ih =>
    intro s r h hr
    rw [List.range'_succ, List.foldl_cons]
    exact ih (s + 1) _ (by omega) (loop_step a ha (by omega) hr)

theorem loop_init (a : ℕ) : LoopInv a 1 (if a % 2 = 1 then mag 0 else Q128) := by
  have heps : eps = 1 / 2 ^ 58 := rfl
  split_ifs with h
  · refine ⟨mag_pos (by norm_num), ?_⟩
    have := log_mag (i := 0) (by norm_num)
    simp only [pow_zero, one_mul] at this
    simp only [pow_one, h, Nat.cast_one, one_mul]
    rw [heps]; exact le_trans this (by norm_num)
  · refine ⟨by norm_num [Q128], ?_⟩
    have h0 : a % 2 = 0 := by omega
    simp only [pow_one, h0, Nat.cast_zero, zero_mul, sub_zero, log_Q128, sub_self, abs_zero, Nat.cast_one,
      one_mul]
    exact eps_pos.le

/-- the product loop: log ratioLoop a = 128·log 2 − a·L, to within 20·2^-58 -/
theorem ratioLoop_log (a : ℕ) (ha : a ≤ 887272) :
    0 < ratioLoop a ∧ |Real.log (ratioLoop a) - (128 * Real.log 2 - a * L)| ≤ 20 * eps := by
  have h := loop_inv a ha 19 1 _ rfl (loop_init a)
  have hmod : a % 2 ^ 20 = a := Nat.mod_eq_of_lt (by omega)
  unfold LoopInv at h
  rw [hmod] at h
  simpa [ratioLoop] using h

/-- rounding up by 2^32 (TickMath.mo 45) keeps the log within 2^-31, for a value above 2^63 -/
theorem log_ceil32 (r : ℕ) (hr : 2 ^ 63 ≤ r) :
    Real.log r - 32 * Real.log 2 ≤ Real.log ((r / TWO_32 + (if r % TWO_32 = 0 then 0 else 1) : ℕ) : ℝ) ∧
    Real.log ((r / TWO_32 + (if r % TWO_32 = 0 then 0 else 1) : ℕ) : ℝ) ≤ Real.log r - 32 * Real.log 2 + 1 / 2 ^ 31 := by
  set v : ℕ := r / TWO_32 + (if r % TWO_32 = 0 then 0 else 1) with hv
  have hT : (TWO_32 : ℝ) = 2 ^ 32 := by norm_num [TWO_32]
  have hrr : (2 : ℝ) ^ 63 ≤ r := by exact_mod_cast hr
  have hr0 : (0 : ℝ) < r := lt_of_lt_of_le (by positivity) hrr
  -- r / 2^32 ≤ v ≤ r / 2^32 + 1
  have hv1 : (r : ℝ) / 2 ^ 32 ≤ v := by
    have h := Nat.div_add_mod r TWO_32
    have hm : r % TWO_32 < TWO_32 := Nat.mod_lt _ (by norm_num [TWO_32])
    rw [hv]; push_cast
    split_ifs with h0
    · rw [h0] at h; rw [div_le_iff₀ (by positivity)]
      have : (r : ℝ) = TWO_32 * (r / TWO_32 : ℕ) := by exact_mod_cast (by omega : r = TWO_32 * (r / TWO_32))
      rw [this, hT]; push_cast; nlinarith
    · rw [div_le_iff₀ (by positivity)]
      have : (r : ℝ) = TWO_32 * (r / TWO_32 : ℕ) + (r % TWO_32 : ℕ) := by exact_mod_cast h.symm
      have hm' : ((r % TWO_32 : ℕ) : ℝ) ≤ TWO_32 := by exact_mod_cast hm.le
      rw [this]; rw [hT] at hm' ⊢; nlinarith
  have hv2 : (v : ℝ) ≤ (r : ℝ) / 2 ^ 32 + 1 := by
    rw [hv]; push_cast
    have : ((r / TWO_32 : ℕ) : ℝ) ≤ (r : ℝ) / 2 ^ 32 := by rw [← hT]; exact Nat.cast_div_le
    split_ifs <;> linarith
  have hx : (2 : ℝ) ^ 31 ≤ (r : ℝ) / 2 ^ 32 := by rw [le_div_iff₀ (by positivity)]; linarith
  have hxpos : (0 : ℝ) < (r : ℝ) / 2 ^ 32 := lt_of_lt_of_le (by positivity) hx
  have hlx : Real.log ((r : ℝ) / 2 ^ 32) = Real.log r - 32 * Real.log 2 := by
    rw [Real.log_div hr0.ne' (by positivity), Real.log_pow]; norm_num
  have hvpos : (0 : ℝ) < v := lt_of_lt_of_le hxpos hv1
  constructor
  · rw [← hlx]; exact Real.log_le_log hxpos hv1
  · have hq : (v : ℝ) / ((r : ℝ) / 2 ^ 32) ≤ 1 + 1 / 2 ^ 31 := by
      rw [div_le_iff₀ hxpos]
      have : 1 ≤ ((r : ℝ) / 2 ^ 32) / 2 ^ 31 := by rw [le_div_iff₀ (by positivity)]; linarith
      have e : (1 + 1 / 2 ^ 31) * ((r : ℝ) / 2 ^ 32) = (r : ℝ) / 2 ^ 32 + ((r : ℝ) / 2 ^ 32) / 2 ^ 31 := by ring
      rw [e]; linarith
    have := log_le_of_le_mul (div_pos hvpos hxpos) _ hq
    rw [Real.log_div hvpos.ne' hxpos.ne', hlx] at this
    linarith

set_option maxRecDepth 8000 in
theorem log_MAX : 256 * Real.log 2 - 1 / 2 ^ 200 ≤ Real.log ((MAX_U256 : ℕ) : ℝ) ∧
    Real.log ((MAX_U256 : ℕ) : ℝ) ≤ 256 * Real.log 2 := by
  have hM : ((MAX_U256 : ℕ) : ℝ) = 2 ^ 256 - 1 := by norm_num [MAX_U256]
  have hpos : (0 : ℝ) < 2 ^ 256 - 1 := by norm_num
  have h2 : Real.log ((2 : ℝ) ^ 256) = 256 * Real.log 2 := by rw [Real.log_pow]; norm_num
  rw [hM]
  constructor
  · have hq : 1 - 1 / 2 ^ 256 ≤ ((2 : ℝ) ^ 256 - 1) / 2 ^ 256 := by rw [le_div_iff₀ (by positivity)]; ring_nf; norm_num
    have := log_ge_of_mul_le (θ := 1 / 2 ^ 256) (by positivity) (by norm_num) hq
    rw [Real.log_div hpos.ne' (by positivity), h2] at this
    have : (2 : ℝ) * (1 / 2 ^ 256) ≤ 1 / 2 ^ 200 := by norm_num
    linarith
  · rw [← h2]; exact Real.log_le_log hpos (by linarith)

set_option maxRecDepth 8000 in
/-- **S3.** getSqrtRatioAtTick t = 2^96 · √1.0001^t, to a relative 2^-30 (in logs), for every tick in range -/
theorem ratio_log (t : ℤ) (ht : t.natAbs ≤ 887272) :
    ∃ v : ℕ, getSqrtRatioAtTick t = some v ∧ |Real.log v - (96 * Real.log 2 + t * L)| ≤ 1 / 2 ^ 30 := by
  set a := t.natAbs with ha
  obtain ⟨hr0, hb⟩ := ratioLoop_log a ht
  have heps : 20 * eps ≤ 1 / 2 ^ 50 := by unfold eps; norm_num
  have h2lo := log2_lo; have h2hi := log2_hi; have hLlo := L_lo; have hLhi := L_hi
  have haR : (a : ℝ) ≤ 887272 := by exact_mod_cast ht
  have haL : (a : ℝ) * L ≤ 887272 * L := mul_le_mul_of_nonneg_right haR L_pos.le
  rw [abs_le] at hb
  -- the loop's value is above 2^63
  have hrr : (0 : ℝ) < ratioLoop a := by exact_mod_cast hr0
  have h63 : 2 ^ 63 ≤ ratioLoop a := by
    have hl : Real.log ((2 : ℝ) ^ 63) < Real.log (ratioLoop a) := by
      rw [Real.log_pow]; push_cast; linarith [hb.1]
    have h := ((Real.log_lt_log_iff (by positivity) hrr).1 hl).le
    rw [show ((2 : ℝ) ^ 63) = ((2 ^ 63 : ℕ) : ℝ) by norm_num] at h
    exact Nat.cast_le.1 h
  have hnot : ¬ (t.natAbs > 887272) := by omega
  by_cases htp : t > 0
  · -- the inversion MAX_U256 / r, then the rounding up
    have hta : (t : ℝ) = a := by
      have h1 : ((t.natAbs : ℤ) : ℝ) = (t : ℝ) := by rw [Int.natAbs_of_nonneg htp.le]
      rw [ha, ← h1]; push_cast; simp [abs_of_pos (show (0 : ℝ) < t by exact_mod_cast htp)]
    have ha1 : (1 : ℝ) ≤ a := by rw [← hta]; exact_mod_cast htp
    have haL1 : L ≤ (a : ℝ) * L := le_mul_of_one_le_left L_pos.le ha1
    have hr128 : 2 ^ 62 * ratioLoop a ≤ MAX_U256 := by
      have hl : Real.log (ratioLoop a) < Real.log ((2 : ℝ) ^ 128) := by
        rw [Real.log_pow]; push_cast; linarith [hb.2]
      have h := ((Real.log_lt_log_iff hrr (by positivity)).1 hl)
      rw [show ((2 : ℝ) ^ 128) = ((2 ^ 128 : ℕ) : ℝ) by norm_num] at h
      have : ratioLoop a < 2 ^ 128 := Nat.cast_lt.1 h
      unfold MAX_U256; omega
    obtain ⟨f1, f2⟩ := log_floor_div MAX_U256 (ratioLoop a) hr0 hr128
    obtain ⟨m1, m2⟩ := log_MAX
    set r2 := MAX_U256 / ratioLoop a
    have hr2 : (0 : ℝ) < r2 := by
      have : 0 < r2 := Nat.div_pos (le_trans (Nat.le_mul_of_pos_left _ (by norm_num)) hr128) hr0
      exact_mod_cast this
    have h63' : 2 ^ 63 ≤ r2 := by
      have hl : Real.log ((2 : ℝ) ^ 63) < Real.log (r2 : ℝ) := by
        rw [Real.log_pow]; push_cast
        have : (1 : ℝ) / 2 ^ 200 + 1 / 2 ^ 61 ≤ 1 := by norm_num
        linarith [hb.2]
      have h := ((Real.log_lt_log_iff (by positivity) hr2).1 hl).le
      rw [show ((2 : ℝ) ^ 63) = ((2 ^ 63 : ℕ) : ℝ) by norm_num] at h
      exact Nat.cast_le.1 h
    obtain ⟨c1, c2⟩ := log_ceil32 r2 h63'
    refine ⟨r2 / TWO_32 + (if r2 % TWO_32 = 0 then 0 else 1), ?_, ?_⟩
    · simp only [getSqrtRatioAtTick, htp, if_true, ← ha]; rw [if_neg (by omega)]
    · rw [hta, abs_le]
      have : (1 : ℝ) / 2 ^ 200 + 1 / 2 ^ 61 + 1 / 2 ^ 31 + 1 / 2 ^ 50 ≤ 1 / 2 ^ 30 := by norm_num
      constructor <;> linarith [hb.1, hb.2]
  · have hta : (t : ℝ) = -(a : ℝ) := by
      have hn : 0 ≤ -t := by omega
      have h1 : (((-t).natAbs : ℤ) : ℝ) = ((-t : ℤ) : ℝ) := by rw [Int.natAbs_of_nonneg hn]
      rw [Int.natAbs_neg] at h1
      rw [ha, Nat.cast_natAbs]; push_cast at h1 ⊢; linarith
    obtain ⟨c1, c2⟩ := log_ceil32 (ratioLoop a) h63
    refine ⟨ratioLoop a / TWO_32 + (if ratioLoop a % TWO_32 = 0 then 0 else 1), ?_, ?_⟩
    · simp only [getSqrtRatioAtTick, htp, if_false, ← ha]; rw [if_neg (by omega)]
    · rw [hta, abs_le]
      have : (1 : ℝ) / 2 ^ 31 + 1 / 2 ^ 50 ≤ 1 / 2 ^ 30 := by norm_num
      constructor <;> linarith [hb.1, hb.2]

end M6
