/-
M6, S2: the truncated log2's error bound. With ℓ = log2Of sp / 2^64 (TickMath.mo 66-76: msb, the normalisation
into [2^127, 2^128), and 14 squaring steps for bits 63 … 50):
  ℓ·log 2 ≤ log (sp / 2^96) ≤ ℓ·log 2 + log 2 / 2^14 + 2^-100,
for every sp in [MIN_SQRT_RATIO, MAX_SQRT_RATIO). Every truncation only lowers r, so ℓ never exceeds the true value.
-/
import Exchange.M6.Ratio
open Real
set_option maxRecDepth 8000

namespace M6

/-- one step of msb's cascade -/
theorem msb_step (x m r sh : ℕ) (hr : r = x / 2 ^ m) (h1 : 1 ≤ r) (hb : r < 2 ^ (2 * sh)) :
    let mr := if r ≥ 2 ^ sh then (m + sh, r / 2 ^ sh) else (m, r)
    mr.2 = x / 2 ^ mr.1 ∧ 1 ≤ mr.2 ∧ mr.2 < 2 ^ sh := by
  simp only
  split_ifs with h
  · refine ⟨?_, ?_, ?_⟩
    · rw [hr, Nat.div_div_eq_div_mul, ← pow_add]
    · exact (Nat.le_div_iff_mul_le (by positivity)).2 (by simpa using h)
    · rw [Nat.div_lt_iff_lt_mul (by positivity), ← pow_add, ← two_mul]; exact hb
  · exact ⟨hr, h1, by omega⟩

/-- msb x is floor(log2 x) for 1 ≤ x < 2^256 -/
theorem msb_spec (x : ℕ) (h1 : 1 ≤ x) (h2 : x < 2 ^ 256) : 2 ^ msb x ≤ x ∧ x < 2 ^ (msb x + 1) := by
  have s0 := msb_step x 0 x 128 (by simp) h1 (by simpa using h2)
  set p1 := (if x ≥ 2 ^ 128 then (0 + 128, x / 2 ^ 128) else (0, x)) with hp1
  have s1 := msb_step x p1.1 p1.2 64 s0.1 s0.2.1 (by simpa using s0.2.2)
  set p2 := (if p1.2 ≥ 2 ^ 64 then (p1.1 + 64, p1.2 / 2 ^ 64) else p1) with hp2
  have s2 := msb_step x p2.1 p2.2 32 s1.1 s1.2.1 (by simpa using s1.2.2)
  set p3 := (if p2.2 ≥ 2 ^ 32 then (p2.1 + 32, p2.2 / 2 ^ 32) else p2) with hp3
  have s3 := msb_step x p3.1 p3.2 16 s2.1 s2.2.1 (by simpa using s2.2.2)
  set p4 := (if p3.2 ≥ 2 ^ 16 then (p3.1 + 16, p3.2 / 2 ^ 16) else p3) with hp4
  have s4 := msb_step x p4.1 p4.2 8 s3.1 s3.2.1 (by simpa using s3.2.2)
  set p5 := (if p4.2 ≥ 2 ^ 8 then (p4.1 + 8, p4.2 / 2 ^ 8) else p4) with hp5
  have s5 := msb_step x p5.1 p5.2 4 s4.1 s4.2.1 (by simpa using s4.2.2)
  set p6 := (if p5.2 ≥ 2 ^ 4 then (p5.1 + 4, p5.2 / 2 ^ 4) else p5) with hp6
  have s6 := msb_step x p6.1 p6.2 2 s5.1 s5.2.1 (by simpa using s5.2.2)
  set p7 := (if p6.2 ≥ 2 ^ 2 then (p6.1 + 2, p6.2 / 2 ^ 2) else p6) with hp7
  have hm : msb x = if p7.2 > 1 then p7.1 + 1 else p7.1 := by
    rfl
  have hq := s6.1
  have hlo : p7.2 * 2 ^ p7.1 ≤ x := by rw [hq]; exact Nat.div_mul_le_self _ _
  have hhi : x < (p7.2 + 1) * 2 ^ p7.1 := by
    rw [hq]; have := Nat.lt_div_mul_add (a := x) (b := 2 ^ p7.1) (by positivity); rw [Nat.add_mul, one_mul]; exact this
  by_cases hg : p7.2 > 1
  · rw [if_pos hg] at hm
    rw [hm]
    have h2 : p7.2 = 2 ∨ p7.2 = 3 := by have := s6.2.2; omega
    have e1 : (2:ℕ) ^ (p7.1 + 1) = 2 ^ p7.1 * 2 := pow_succ _ _
    have e2 : (2:ℕ) ^ (p7.1 + 1 + 1) = 2 ^ p7.1 * 2 * 2 := by rw [pow_succ, pow_succ]
    rw [e1, e2]
    clear_value p1 p2 p3 p4 p5 p6 p7
    clear s0 s1 s2 s3 s4 s5 hp1 hp2 hp3 hp4 hp5 hp6 hp7 hm hq
    generalize (2 : ℕ) ^ p7.1 = P at hlo hhi ⊢
    rcases h2 with h2 | h2 <;> rw [h2] at hlo hhi <;> constructor <;> omega
  · rw [if_neg hg] at hm
    rw [hm]
    have h2 : p7.2 = 1 := by have := s6.2.1; omega
    rw [h2] at hlo hhi
    have e1 : (2:ℕ) ^ (p7.1 + 1) = 2 ^ p7.1 * 2 := pow_succ _ _
    rw [e1]
    clear_value p1 p2 p3 p4 p5 p6 p7
    clear s0 s1 s2 s3 s4 s5 hp1 hp2 hp3 hp4 hp5 hp6 hp7 hm hq
    generalize (2 : ℕ) ^ p7.1 = P at hlo hhi ⊢
    constructor <;> omega

def InR (r : ℕ) : Prop := 2 ^ 127 ≤ r ∧ r < 2 ^ 128

/-- Λ(r) = log r − 127 log 2, in [0, log 2) on the range -/
noncomputable def Lam (r : ℕ) : ℝ := Real.log r - 127 * Real.log 2

theorem log_two_pow (k : ℕ) : Real.log ((2 : ℝ) ^ k) = k * Real.log 2 := by rw [Real.log_pow]

theorem lam_range {r : ℕ} (h : InR r) : 0 ≤ Lam r ∧ Lam r < Real.log 2 := by
  obtain ⟨h1, h2⟩ := h
  have h1' : ((2 ^ 127 : ℕ) : ℝ) ≤ r := by exact_mod_cast h1
  have h2' : (r : ℝ) < ((2 ^ 128 : ℕ) : ℝ) := by exact_mod_cast h2
  simp only [Nat.cast_pow, Nat.cast_ofNat] at h1' h2'
  have hr0 : (0 : ℝ) < r := by exact_mod_cast (show 0 < r by omega)
  have a1 := Real.log_le_log (by positivity) h1'
  have a2 := Real.log_lt_log hr0 h2'
  rw [log_two_pow] at a1 a2
  unfold Lam; push_cast at a1 a2; constructor <;> linarith

/-- a floored quotient by a power of two, when at least 2^127, loses at most 2^-126 of its log -/
theorem log_floor_pow2 (p k : ℕ) (h : 2 ^ 127 * 2 ^ k ≤ p) :
    Real.log p - k * Real.log 2 - 1 / 2 ^ 126 ≤ Real.log (p / 2 ^ k : ℕ) ∧
      Real.log (p / 2 ^ k : ℕ) ≤ Real.log p - k * Real.log 2 := by
  have hq : (0 : ℝ) < ((2 ^ k : ℕ) : ℝ) := by positivity
  have hpr : ((2 ^ 127 * 2 ^ k : ℕ) : ℝ) ≤ p := by exact_mod_cast h
  push_cast at hpr
  have hp : (0 : ℝ) < p := lt_of_lt_of_le (by positivity) hpr
  set x : ℝ := (p : ℝ) / ((2 ^ k : ℕ) : ℝ) with hx
  have hk : ((2 ^ k : ℕ) : ℝ) = (2 : ℝ) ^ k := by push_cast; rfl
  have hx127 : (2 : ℝ) ^ 127 ≤ x := by rw [hx, le_div_iff₀ hq, hk]; linarith
  have hfl : ((p / 2 ^ k : ℕ) : ℝ) ≤ x := Nat.cast_div_le
  have hfl2 : x - 1 < ((p / 2 ^ k : ℕ) : ℝ) := by
    have h1 : p < 2 ^ k * (p / 2 ^ k + 1) := Nat.lt_mul_div_succ p (by positivity)
    have h1' : (p : ℝ) < ((2 ^ k : ℕ) : ℝ) * ((p / 2 ^ k : ℕ) + 1) := by exact_mod_cast h1
    rw [hx, div_sub_one hq.ne', div_lt_iff₀ hq]; linarith
  have hxpos : (0 : ℝ) < x := lt_of_lt_of_le (by positivity) hx127
  have hf0 : (0 : ℝ) < (p / 2 ^ k : ℕ) := by
    have : (2 : ℝ) ≤ 2 ^ 127 := by norm_num
    linarith
  have hlx : Real.log x = Real.log p - k * Real.log 2 := by
    rw [hx, Real.log_div hp.ne' hq.ne', hk, log_two_pow]
  constructor
  · have hr : 1 - 1 / 2 ^ 127 ≤ ((p / 2 ^ k : ℕ) : ℝ) / x := by
      rw [le_div_iff₀ hxpos]
      have e : (1 - 1 / 2 ^ 127) * x = x - x / 2 ^ 127 := by ring
      have : 1 ≤ x / 2 ^ 127 := by rw [le_div_iff₀ (by positivity)]; linarith
      rw [e]; linarith
    have := log_ge_of_mul_le (θ := 1 / 2 ^ 127) (by positivity) (by norm_num) hr
    rw [Real.log_div hf0.ne' hxpos.ne', hlx] at this
    have e : (2 : ℝ) * (1 / 2 ^ 127) = 1 / 2 ^ 126 := by norm_num
    linarith
  · rw [← hlx]; exact Real.log_le_log hf0 hfl

/-- one squaring step stays in range and doubles Λ, less the bit, within 2^-124 -/
theorem sqStep_spec {r : ℕ} (h : InR r) :
    InR (sqStep r).1 ∧
      2 * Lam r - (if (sqStep r).2 then Real.log 2 else 0) - 1 / 2 ^ 124 ≤ Lam (sqStep r).1 ∧
      Lam (sqStep r).1 ≤ 2 * Lam r - (if (sqStep r).2 then Real.log 2 else 0) := by
  obtain ⟨h1, h2⟩ := h
  have hrr : (0 : ℝ) < r := by exact_mod_cast (lt_of_lt_of_le (by positivity) h1)
  -- r1 = r*r / 2^127 is in [2^127, 2^129)
  have hsq1 : 2 ^ 127 * 2 ^ 127 ≤ r * r := Nat.mul_le_mul h1 h1
  have hsq2 : r * r < 2 ^ 129 * 2 ^ 127 := by
    calc r * r < 2 ^ 128 * 2 ^ 128 := Nat.mul_lt_mul'' h2 h2
      _ = 2 ^ 129 * 2 ^ 127 := by norm_num
  set r1 := r * r / 2 ^ 127 with hr1
  have r1lo : 2 ^ 127 ≤ r1 := (Nat.le_div_iff_mul_le (by positivity)).2 hsq1
  have r1hi : r1 < 2 ^ 129 := (Nat.div_lt_iff_lt_mul (by positivity)).2 hsq2
  obtain ⟨a1, a2⟩ := log_floor_pow2 (r * r) 127 hsq1
  rw [← hr1] at a1 a2
  simp only [Nat.cast_ofNat] at a1 a2
  have hlrr : Real.log ((r * r : ℕ) : ℝ) = 2 * Real.log r := by
    push_cast; rw [Real.log_mul hrr.ne' hrr.ne']; ring
  rw [hlrr] at a1 a2
  -- the step as TickMath.mo 72-74 computes it: r1 = r·r / 2^127 (rounded down), halved when bit b is set
  have hstep : sqStep r = if r1 / Q128 = 1 then (r1 / 2, true) else (r1, false) := by
    simp only [sqStep, hr1]
  rw [hstep]
  by_cases hf : r1 / Q128 = 1
  · rw [if_pos hf]
    have hge : 2 ^ 128 ≤ r1 := by
      have := Nat.div_mul_le_self r1 Q128; rw [hf, one_mul] at this; simpa [Q128] using this
    have hq : 2 ^ 127 * 2 ^ 1 ≤ r1 := by simpa using hge
    obtain ⟨b1, b2⟩ := log_floor_pow2 r1 1 hq
    simp only [pow_one, Nat.cast_one, one_mul] at b1 b2
    refine ⟨⟨?_, ?_⟩, ?_, ?_⟩
    · exact (Nat.le_div_iff_mul_le (by norm_num)).2 (by simpa using hge)
    · exact (Nat.div_lt_iff_lt_mul (by norm_num)).2 (by simpa using r1hi)
    · simp only [if_true, Lam]
      have e : (1 : ℝ) / 2 ^ 126 + 1 / 2 ^ 126 ≤ 1 / 2 ^ 124 := by norm_num
      linarith
    · simp only [if_true, Lam]; linarith
  · rw [if_neg hf]
    have hlt : r1 < 2 ^ 128 := by
      have hQ : Q128 = 2 ^ 128 := rfl
      rw [hQ] at hf
      clear_value r1
      omega
    refine ⟨⟨r1lo, hlt⟩, ?_, ?_⟩
    · simp only [Bool.false_eq_true, if_false, Lam, sub_zero]
      have e : (1 : ℝ) / 2 ^ 126 ≤ 1 / 2 ^ 124 := by norm_num
      linarith
    · simp only [Bool.false_eq_true, if_false, Lam, sub_zero]; linarith

/-- the loop's bits b, b − 1, … (n of them) -/
def bitsFrom : ℕ → ℕ → List ℕ
  | _, 0 => []
  | b, n + 1 => b :: bitsFrom (b - 1) n

theorem BITS_eq : BITS = bitsFrom 63 14 := rfl

/-- the loop over n bits from b: the bits taken, times log 2, account for 2^(b+1)·Λ(r) less what is left,
within n·2^b·2^-124 -/
theorem loop_spec (n : ℕ) : ∀ (b r : ℕ) (l : ℤ), n ≤ b → InR r →
    InR (log2Loop (bitsFrom b n) r l).1 ∧
    0 ≤ 2 ^ (b + 1) * Lam r - (((log2Loop (bitsFrom b n) r l).2 - l : ℤ) : ℝ) * Real.log 2
        - 2 ^ (b + 1) / 2 ^ n * Lam (log2Loop (bitsFrom b n) r l).1 ∧
    2 ^ (b + 1) * Lam r - (((log2Loop (bitsFrom b n) r l).2 - l : ℤ) : ℝ) * Real.log 2
        - 2 ^ (b + 1) / 2 ^ n * Lam (log2Loop (bitsFrom b n) r l).1 ≤ n * 2 ^ b / 2 ^ 124 := by
  induction n with
  | zero =>
    intro b r l _ hr
    simp only [bitsFrom, log2Loop, sub_self, Int.cast_zero, zero_mul, sub_zero, pow_zero, div_one,
      Nat.cast_zero, zero_mul, zero_div]
    exact ⟨hr, by simp, by simp⟩
  | succ n ih =>
    intro b r l hnb hr
    obtain ⟨c, rfl⟩ : ∃ c, b = c + 1 := ⟨b - 1, by omega⟩
    obtain ⟨hr1, s1, s2⟩ := sqStep_spec hr
    set r1 := (sqStep r).1
    set f := (sqStep r).2 with hf
    have hcons : log2Loop (bitsFrom (c + 1) (n + 1)) r l =
        log2Loop (bitsFrom c n) r1 (if f then l + 2 ^ (c + 1) else l) := by
      simp only [bitsFrom, log2Loop, Nat.add_sub_cancel]; rfl
    rw [hcons]
    set l1 : ℤ := if f then l + 2 ^ (c + 1) else l with hl1
    obtain ⟨i1, i2, i3⟩ := ih c r1 l1 (by omega) hr1
    set res := log2Loop (bitsFrom c n) r1 l1
    refine ⟨i1, ?_, ?_⟩
    all_goals
      have e1 : (2 : ℝ) ^ (c + 1 + 1) = 2 * 2 ^ (c + 1) := by ring
      have e2 : (2 : ℝ) ^ (c + 1 + 1) / 2 ^ (n + 1) = 2 ^ (c + 1) / 2 ^ n := by
        rw [pow_succ (2 : ℝ) (c + 1), pow_succ (2 : ℝ) n, mul_div_mul_right _ _ (by norm_num : (2 : ℝ) ≠ 0)]
      have e3 : ((res.2 - l : ℤ) : ℝ) = ((res.2 - l1 : ℤ) : ℝ) + (if f then (2 : ℝ) ^ (c + 1) else 0) := by
        rw [hl1]; split_ifs <;> push_cast <;> ring
      rw [e2, e1, e3]
      have hp : (0 : ℝ) ≤ 2 ^ (c + 1) := by positivity
    · cases hfv : f <;> simp only [hfv, Bool.false_eq_true, if_false, if_true, add_zero] at s1 s2 e3 ⊢ <;>
        nlinarith [mul_le_mul_of_nonneg_left s2 hp]
    · have e4 : ((n + 1 : ℕ) : ℝ) * 2 ^ (c + 1) / 2 ^ 124 =
          (n : ℝ) * 2 ^ c / 2 ^ 124 * 2 + 2 ^ (c + 1) / 2 ^ 124 := by push_cast; ring
      have e5 : (n : ℝ) * 2 ^ c / 2 ^ 124 ≤ (n : ℝ) * 2 ^ c / 2 ^ 124 * 2 := by
        have : (0 : ℝ) ≤ (n : ℝ) * 2 ^ c / 2 ^ 124 := by positivity
        linarith
      rw [e4]
      cases hfv : f <;> simp only [hfv, Bool.false_eq_true, if_false, if_true, add_zero] at s1 s2 e3 ⊢ <;>
        nlinarith [mul_le_mul_of_nonneg_left s1 hp]

/-- the normalisation (TickMath.mo 68): into range, and Λ(r0) = log ratio − m·log 2, less at most 2^-126 -/
theorem norm_spec (x : ℕ) (m : ℕ) (h1 : 2 ^ m ≤ x) (h2 : x < 2 ^ (m + 1)) :
    InR (norm x m) ∧ Real.log x - m * Real.log 2 - 1 / 2 ^ 126 ≤ Lam (norm x m) ∧
      Lam (norm x m) ≤ Real.log x - m * Real.log 2 := by
  have hx0 : 0 < x := lt_of_lt_of_le (by positivity) h1
  have hxr : (0 : ℝ) < x := by exact_mod_cast hx0
  unfold norm
  by_cases hm : m ≥ 128
  · rw [if_pos hm]
    obtain ⟨k, rfl⟩ : ∃ k, m = k + 127 := ⟨m - 127, by omega⟩
    simp only [Nat.add_sub_cancel]
    have hq : 2 ^ 127 * 2 ^ k ≤ x := by rw [← pow_add, Nat.add_comm]; exact h1
    obtain ⟨a1, a2⟩ := log_floor_pow2 x k hq
    refine ⟨⟨?_, ?_⟩, ?_, ?_⟩
    · exact (Nat.le_div_iff_mul_le (by positivity)).2 (by rw [← pow_add, Nat.add_comm]; exact h1)
    · exact (Nat.div_lt_iff_lt_mul (by positivity)).2 (by rw [← pow_add, Nat.add_comm]; simpa [Nat.add_assoc] using h2)
    · unfold Lam; push_cast; linarith
    · unfold Lam; push_cast; linarith
  · rw [if_neg hm]
    obtain ⟨k, hk⟩ : ∃ k, 127 = m + k := ⟨127 - m, by omega⟩
    have hk' : 127 - m = k := by omega
    rw [hk']
    have hpk : (0 : ℝ) < 2 ^ k := by positivity
    have hlog : Real.log ((x * 2 ^ k : ℕ) : ℝ) = Real.log x + k * Real.log 2 := by
      push_cast; rw [Real.log_mul hxr.ne' hpk.ne', log_two_pow]
    refine ⟨⟨?_, ?_⟩, ?_, ?_⟩
    · rw [hk, pow_add]; exact Nat.mul_le_mul_right _ h1
    · have : 128 = (m + 1) + k := by omega
      rw [this, pow_add]; exact Nat.mul_lt_mul_of_pos_right h2 (by positivity)
    · unfold Lam; rw [hlog]
      have : (127 : ℝ) = m + k := by exact_mod_cast hk
      rw [this]; have : (0 : ℝ) ≤ 1 / 2 ^ 126 := by positivity
      linarith
    · unfold Lam; rw [hlog]
      have : (127 : ℝ) = m + k := by exact_mod_cast hk
      rw [this]; linarith

/-- **S2.** The truncated log2: with ℓ = log2Of sp / 2^64, ℓ·log 2 ≤ log (sp / 2^96) ≤ ℓ·log 2 + log 2 / 2^14 + 2^-100. -/
theorem log2_bound (sp : ℕ) (h1 : MIN_SQRT_RATIO ≤ sp) (h2 : sp < MAX_SQRT_RATIO) :
    ((log2Of sp : ℝ) / 2 ^ 64) * Real.log 2 ≤ Real.log sp - 96 * Real.log 2 ∧
    Real.log sp - 96 * Real.log 2 ≤ ((log2Of sp : ℝ) / 2 ^ 64) * Real.log 2 + Real.log 2 / 2 ^ 14 + 1 / 2 ^ 100 := by
  rw [log2Of_eq, BITS_eq, log2OfWith_eq]
  set ratio := sp * TWO_32 with hratio
  have hlo : 2 ^ 64 ≤ ratio := by
    rw [hratio]; unfold TWO_32; unfold MIN_SQRT_RATIO at h1
    calc 2 ^ 64 = 2 ^ 32 * 2 ^ 32 := by norm_num
      _ ≤ sp * 2 ^ 32 := Nat.mul_le_mul_right _ (le_trans (by norm_num) h1)
  have hhi : ratio < 2 ^ 256 := by
    rw [hratio]; unfold TWO_32; unfold MAX_SQRT_RATIO at h2
    calc sp * 2 ^ 32 < 2 ^ 224 * 2 ^ 32 := Nat.mul_lt_mul_of_pos_right (lt_trans h2 (by norm_num)) (by positivity)
      _ = 2 ^ 256 := by norm_num
  obtain ⟨m1, m2⟩ := msb_spec ratio (le_trans (by norm_num) hlo) hhi
  set m := msb ratio
  obtain ⟨hr0, n1, n2⟩ := norm_spec ratio m m1 m2
  set r0 := norm ratio m
  obtain ⟨_, e1, e2⟩ := loop_spec 14 63 r0 (l0Of m) (by norm_num) hr0
  have hl0 : ((l0Of m : ℤ) : ℝ) = ((m : ℝ) - 128) * 2 ^ 64 := by unfold l0Of; push_cast; ring
  set res := log2Loop (bitsFrom 63 14) r0 (l0Of m)
  obtain ⟨q1, q2⟩ := lam_range ‹InR res.1›
  have hspr : (0 : ℝ) < sp := by exact_mod_cast (lt_of_lt_of_le (by norm_num [MIN_SQRT_RATIO]) h1)
  have hlr : Real.log ratio = Real.log sp + 32 * Real.log 2 := by
    rw [hratio]; push_cast; rw [Real.log_mul hspr.ne' (by norm_num [TWO_32]), show ((TWO_32 : ℕ) : ℝ) = 2 ^ 32 by norm_num [TWO_32], log_two_pow]; norm_num
  have hsub : (((res.2 - l0Of m) : ℤ) : ℝ) = (res.2 : ℝ) - ((m : ℝ) - 128) * 2 ^ 64 := by push_cast; rw [hl0]
  rw [hsub] at e1 e2
  have h64 : (2 : ℝ) ^ (63 + 1) = 2 ^ 64 := by norm_num
  have h50 : (2 : ℝ) ^ (63 + 1) / 2 ^ 14 = 2 ^ 50 := by norm_num
  rw [h50, h64] at e1 e2
  have hE : ((14 : ℕ) : ℝ) * 2 ^ 63 / 2 ^ 124 ≤ 1 / 2 ^ 57 := by norm_num
  have hl2 := log2_lo
  have hX : (res.2 : ℝ) / 2 ^ 64 * Real.log 2 = ((res.2 : ℝ) * Real.log 2) / 2 ^ 64 := by ring
  rw [hX]
  constructor
  · rw [div_le_iff₀ (by positivity)]
    linarith
  · have : Real.log 2 / 2 ^ 14 = 2 ^ 50 * Real.log 2 / 2 ^ 64 := by ring
    rw [this]
    have h3 : (Real.log sp - 96 * Real.log 2) * 2 ^ 64 ≤ (res.2 : ℝ) * Real.log 2 + 2 ^ 50 * Real.log 2 + 2 ^ 64 / 2 ^ 100 := by
      have : (2 : ℝ) ^ 64 / 2 ^ 100 = 1 / 2 ^ 36 := by norm_num
      have : (2 : ℝ) ^ 64 * (1 / 2 ^ 126) ≤ 1 / 2 ^ 60 := by norm_num
      linarith
    have : ((res.2 : ℝ) * Real.log 2) / 2 ^ 64 + 2 ^ 50 * Real.log 2 / 2 ^ 64 + 1 / 2 ^ 100 =
        ((res.2 : ℝ) * Real.log 2 + 2 ^ 50 * Real.log 2 + 2 ^ 64 / 2 ^ 100) / 2 ^ 64 := by ring
    rw [this, le_div_iff₀ (by positivity)]
    exact h3

end M6
