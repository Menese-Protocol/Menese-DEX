/-
The TLA+ clock window is exact (Journal.tla 29-36), in both directions, under IC-1.

`Pn P` is the world with an unbounded clock, `Pm P mt` the TLA+ window of `MaxTime = mt`; they differ only in
`clock`. A World state `s` and an offset `k` (how many times the window has slid) determine the Spec state
`abs k s`: `now - k`, and every stored time `x` mapped to `rep k x` (`x - k`, kept at `Floor = mt - W - 1`).

`step_abs`: every action commutes with `abs`: `next (Pm) a (abs k s) = (next (Pn) a s).map (abs k')`, with the same
action label, `k' = k + 1` exactly for a Tick at the window's end. So the two state graphs are the same graph up to
`abs` (a lock-step bisimulation), and Safety, which reads only states and memos, holds in one iff in the other.

Hypotheses: `T ≤ W` and `W + 1 ≤ mt` (TLA+'s ASSUME gives both), and `lateApply = false`. With `lateApply = true`
TLA+'s `late` is a set, and two timed-out requests older than the window both map to `Floor` and merge into one
entry (each such request is TooOld, so neither can add a block); the window is then exact only up to that merge.
-/
import Exchange.Journal.Safety

set_option linter.unusedSectionVars false

namespace Journal

variable {ι τ : Type} [DecidableEq ι] [DecidableEq τ] [Fintype ι] [Fintype τ]
variable (U : Universe ι τ) (P : Params)

def Pn : Params := { P with clock := none }
def Pm (mt : ℕ) : Params := { P with clock := some mt }

/-- a stored time after the window has slid `k` times -/
def rep (mt k x : ℕ) : ℕ := if k = 0 then x else max (mt - P.W - 1) (x - k)

/-- the Spec state of the World state `s` after `k` slides -/
def abs (mt k : ℕ) (s : State ι τ) : State ι τ :=
  { s with
    now := s.now - k
    created := fun i => rep P mt k (s.created i)
    sentAt := fun i => rep P mt k (s.sentAt i)
    sentCreated := fun i => rep P mt k (s.sentCreated i)
    late := fun i => (s.late i).image (rep P mt k)
    blocks := fun t => (s.blocks t).map (fun b => ⟨b.memo, rep P mt k b.created⟩) }

/-- where the World clock stands for offset `k` -/
def Phase (mt k : ℕ) (s : State ι τ) : Prop := (k = 0 ∧ s.now ≤ mt) ∨ (0 < k ∧ s.now = mt + k)

/-- the offset after action `a` -/
def kNext (mt k : ℕ) (a : Act ι) (s : State ι τ) : ℕ := if a = .tick ∧ mt ≤ s.now then k + 1 else k

theorem back_rep (mt k x : ℕ) : back P mt (rep P mt k x) = rep P mt (k + 1) x := by
  unfold back rep
  by_cases hk : k = 0
  · subst hk; simp; split_ifs <;> omega
  · simp only [hk, if_false, Nat.add_eq_zero_iff, one_ne_zero, and_false]
    split_ifs <;> omega

theorem rep_now {mt k : ℕ} {s : State ι τ} (hp : Phase mt k s) : rep P mt k s.now = s.now - k := by
  unfold rep
  rcases hp with ⟨rfl, _⟩ | ⟨hk, he⟩
  · simp
  · simp only [Nat.pos_iff_ne_zero.1 hk, if_false]; omega

/-- one comparison of `now` with a stored time, the same on both sides when `b ≤ W + a` -/
theorem cmp_rep {mt k : ℕ} {s : State ι τ} (hp : Phase mt k s) (hmt : P.W + 1 ≤ mt) (a b x : ℕ)
    (hb : b ≤ P.W + a) : (s.now - k + a ≤ rep P mt k x + b) ↔ (s.now + a ≤ x + b) := by
  unfold rep
  rcases hp with ⟨rfl, _⟩ | ⟨hk, he⟩
  · simp
  · simp only [Nat.pos_iff_ne_zero.1 hk, if_false]; omega

/-- two stored times agree after the slide exactly when they agreed before, if the second is not TooOld -/
theorem rep_eq_iff {mt k : ℕ} {s : State ι τ} (hp : Phase mt k s) (hmt : P.W + 1 ≤ mt) (b c : ℕ)
    (hc : s.now ≤ c + P.W) : rep P mt k b = rep P mt k c ↔ b = c := by
  unfold rep
  rcases hp with ⟨rfl, _⟩ | ⟨hk, he⟩
  · simp
  · simp only [Nat.pos_iff_ne_zero.1 hk, if_false]; omega

theorem appliedB_abs (mt k : ℕ) (s : State ι τ) (i : ι) :
    appliedB U (abs P mt k s).blocks i = (appliedB U s.blocks i).map (fun b => ⟨b.memo, rep P mt k b.created⟩) := by
  simp only [appliedB, abs, List.filter_map]; rfl

theorem readFound_abs (mt k : ℕ) (s : State ι τ) (i : ι) : readFound U (abs P mt k s) i = readFound U s i := by
  simp [readFound, abs, List.any_map, Function.comp_def]

theorem inWin_abs {mt k : ℕ} {s : State ι τ} (hp : Phase mt k s) (hmt : P.W + 1 ≤ mt) (i : ι) :
    inWin (Pm P mt) (abs P mt k s) i = inWin (Pn P) s i := by
  have := cmp_rep P hp hmt P.M P.W (s.created i) (by omega)
  simp only [inWin, Pm, Pn, abs, gt_iff_lt, decide_eq_decide]
  omega

theorem normal_abs {mt k : ℕ} {s : State ι τ} (hp : Phase mt k s) (hmt : P.W + 1 ≤ mt) (i : ι) (c : ℕ) :
    normal U (Pm P mt) (abs P mt k s) i (rep P mt k c) = normal U (Pn P) s i c := by
  have h1 := cmp_rep P hp hmt 0 P.W c (by omega)
  simp only [Nat.add_zero] at h1
  unfold normal
  simp only [Pm, Pn]
  by_cases ht : s.now > c + P.W
  · have : (abs P mt k s).now > rep P mt k c + P.W := by simp only [abs]; omega
    simp [ht, this]
  · have : ¬ (abs P mt k s).now > rep P mt k c + P.W := by simp only [abs]; omega
    simp only [ht, this, if_false]
    have hany : ((abs P mt k s).blocks (U.ledger i)).any (fun b => decide (b.memo = i) && decide (b.created = rep P mt k c))
        = (s.blocks (U.ledger i)).any (fun b => decide (b.memo = i) && decide (b.created = c)) := by
      simp only [abs, List.any_map, Function.comp_def]
      congr 1; funext b
      simp [rep_eq_iff P hp hmt b.created c (by omega)]
    rw [hany]; rfl

theorem abs_update {α : Type} (mt k : ℕ) (f : ι → ℕ) (i : ι) (v : ℕ) :
    (fun j => rep P mt k (Function.update f i v j)) = Function.update (fun j => rep P mt k (f j)) i (rep P mt k v) := by
  funext j; by_cases h : j = i <;> simp [h]

theorem abs_addBlock (mt k : ℕ) (s : State ι τ) (i : ι) (c : ℕ) (d : Bool) :
    (fun t => (addBlock U s i c d t).map (fun b => (⟨b.memo, rep P mt k b.created⟩ : Block ι))) =
      addBlock U (abs P mt k s) i (rep P mt k c) d := by
  funext t
  unfold addBlock
  split_ifs
  · by_cases ht : t = U.ledger i
    · subst ht; simp [abs]
    · simp [Function.update_of_ne ht, abs]
  · simp [abs]

@[simp] theorem back_Pm (mt : ℕ) : back (Pm P mt) = back P := rfl
@[simp] theorem Pm_clock (mt : ℕ) : (Pm P mt).clock = some mt := rfl
@[simp] theorem Pn_clock : (Pn P).clock = none := rfl
@[simp] theorem Pm_W (mt : ℕ) : (Pm P mt).W = P.W := rfl
@[simp] theorem Pn_W : (Pn P).W = P.W := rfl
@[simp] theorem Pm_M (mt : ℕ) : (Pm P mt).M = P.M := rfl
@[simp] theorem Pn_M : (Pn P).M = P.M := rfl
@[simp] theorem Pm_T (mt : ℕ) : (Pm P mt).T = P.T := rfl
@[simp] theorem Pn_T : (Pn P).T = P.T := rfl
@[simp] theorem Pm_maxFaults (mt : ℕ) : (Pm P mt).maxFaults = P.maxFaults := rfl
@[simp] theorem Pn_maxFaults : (Pn P).maxFaults = P.maxFaults := rfl
@[simp] theorem Pm_maxUpgrades (mt : ℕ) : (Pm P mt).maxUpgrades = P.maxUpgrades := rfl
@[simp] theorem Pn_maxUpgrades : (Pn P).maxUpgrades = P.maxUpgrades := rfl
@[simp] theorem Pm_maxRetakes (mt : ℕ) : (Pm P mt).maxRetakes = P.maxRetakes := rfl
@[simp] theorem Pn_maxRetakes : (Pn P).maxRetakes = P.maxRetakes := rfl
@[simp] theorem Pm_lateApply (mt : ℕ) : (Pm P mt).lateApply = P.lateApply := rfl
@[simp] theorem Pn_lateApply : (Pn P).lateApply = P.lateApply := rfl
@[simp] theorem Pm_traps (mt : ℕ) : (Pm P mt).traps = P.traps := rfl
@[simp] theorem Pn_traps : (Pn P).traps = P.traps := rfl
@[simp] theorem Pm_noProofRule (mt : ℕ) : (Pm P mt).noProofRule = P.noProofRule := rfl
@[simp] theorem Pn_noProofRule : (Pn P).noProofRule = P.noProofRule := rfl
@[simp] theorem Pm_trapFinally (mt : ℕ) : (Pm P mt).trapFinally = P.trapFinally := rfl
@[simp] theorem Pn_trapFinally : (Pn P).trapFinally = P.trapFinally := rfl
@[simp] theorem Pm_dedup (mt : ℕ) : (Pm P mt).dedup = P.dedup := rfl
@[simp] theorem Pn_dedup : (Pn P).dedup = P.dedup := rfl
@[simp] theorem Pm_searchFirst (mt : ℕ) : (Pm P mt).searchFirst = P.searchFirst := rfl
@[simp] theorem Pn_searchFirst : (Pn P).searchFirst = P.searchFirst := rfl
@[simp] theorem Pm_searchUnknown (mt : ℕ) : (Pm P mt).searchUnknown = P.searchUnknown := rfl
@[simp] theorem Pn_searchUnknown : (Pn P).searchUnknown = P.searchUnknown := rfl

section fields
variable (mt k : ℕ) (s : State ι τ)
@[simp] theorem abs_st : (abs P mt k s).st = s.st := rfl
@[simp] theorem abs_msg : (abs P mt k s).msg = s.msg := rfl
@[simp] theorem abs_doubt : (abs P mt k s).doubt = s.doubt := rfl
@[simp] theorem abs_defin : (abs P mt k s).defin = s.defin := rfl
@[simp] theorem abs_searched : (abs P mt k s).searched = s.searched := rfl
@[simp] theorem abs_reply : (abs P mt k s).reply = s.reply := rfl
@[simp] theorem abs_funds : (abs P mt k s).funds = s.funds := rfl
@[simp] theorem abs_faults : (abs P mt k s).faults = s.faults := rfl
@[simp] theorem abs_upgrades : (abs P mt k s).upgrades = s.upgrades := rfl
@[simp] theorem abs_retakes : (abs P mt k s).retakes = s.retakes := rfl
@[simp] theorem abs_tripped : (abs P mt k s).tripped = s.tripped := rfl
@[simp] theorem abs_created (i : ι) : (abs P mt k s).created i = rep P mt k (s.created i) := rfl
@[simp] theorem abs_sentAt (i : ι) : (abs P mt k s).sentAt i = rep P mt k (s.sentAt i) := rfl
@[simp] theorem abs_sentCreated (i : ι) : (abs P mt k s).sentCreated i = rep P mt k (s.sentCreated i) := rfl
end fields

theorem Pm_fields (mt : ℕ) : (Pm P mt).W = P.W ∧ (Pm P mt).M = P.M ∧ (Pm P mt).T = P.T ∧
    (Pm P mt).maxFaults = P.maxFaults ∧ (Pm P mt).maxUpgrades = P.maxUpgrades ∧ (Pm P mt).maxRetakes = P.maxRetakes ∧
    (Pm P mt).lateApply = P.lateApply ∧ (Pm P mt).traps = P.traps ∧ (Pm P mt).noProofRule = P.noProofRule ∧
    (Pm P mt).trapFinally = P.trapFinally ∧ (Pm P mt).dedup = P.dedup ∧ (Pm P mt).searchFirst = P.searchFirst ∧
    (Pm P mt).searchUnknown = P.searchUnknown := by simp [Pm]

/-- the item helpers commute with `abs` -/
theorem abs_setI {mt k : ℕ} {s : State ι τ} (hp : Phase mt k s) (i : ι) (v : IS) (rec : Bool) (d : Rep) (db : Bool) :
    setI (abs P mt k s) i v rec d db = abs P mt k (setI s i v rec d db) := by
  cases rec
  · ext <;> simp [setI, abs]
  · ext
    all_goals simp only [setI, abs, ite_true, if_true]
    rename_i j
    by_cases h : j = i
    · subst h; simp [rep_now P hp]
    · simp [Function.update_of_ne h]

theorem abs_replySet {mt k : ℕ} {s : State ι τ} (hp : Phase mt k s) (i : ι) (ok : Bool) :
    replySet U (Pm P mt) (abs P mt k s) i ok = abs P mt k (replySet U (Pn P) s i ok) := by
  unfold replySet
  simp only [abs_reply, abs_defin, abs_doubt, readFound_abs]
  generalize s.reply i = r
  cases r <;> simp only [] <;> (try simp only [Pm, Pn])
  all_goals simp only [abs_setI P hp, apply_ite (abs P mt k)]
  all_goals (split_ifs <;> simp_all)

theorem step_abs {mt k : ℕ} {s : State ι τ} (hp : Phase mt k s) (hmt : P.W + 1 ≤ mt) (hTW : P.T ≤ P.W)
    (hl : ∀ i, s.late i = ∅) (hLA : P.lateApply = false) (a : Act ι) :
    next U (Pm P mt) a (abs P mt k s) = (next U (Pn P) a s).map (abs P mt (kNext mt k a s)) := by
  have hle : ∀ x, (abs P mt k s).now ≤ rep P mt k x + P.T ↔ s.now ≤ x + P.T := by
    intro x; have := cmp_rep P hp hmt 0 P.T x (by omega); simpa [abs] using this
  have hge : ∀ x, (abs P mt k s).now ≥ rep P mt k x + P.T ↔ s.now ≥ x + P.T := by
    intro x; have := cmp_rep P hp hmt 1 P.T x (by omega); simp only [abs]; omega
  have hnow : rep P mt k s.now = (abs P mt k s).now := rep_now P hp
  have hW := Pm_fields P mt
  have hrl : True := trivial
  cases a with
  | tick =>
    simp only [next, Pm_clock, Pn_clock, Option.map_some, kNext, true_and]
    rcases hp with ⟨rfl, hn⟩ | ⟨hk, he⟩
    · by_cases hlt : s.now < mt
      · have : (abs P mt 0 s).now < mt := by simpa [abs] using hlt
        rw [if_pos this, if_neg (Nat.not_le.2 hlt)]
        simp only [Option.some.injEq]
        ext <;> simp [abs]
      · have heq : s.now = mt := by omega
        have h1 : ¬ (abs P mt 0 s).now < mt := by simp [abs]; omega
        have h2 : (abs P mt 0 s).now = mt := by simp [abs]; omega
        rw [if_neg h1, if_pos h2, if_pos (by omega)]
        simp only [Option.some.injEq]
        ext <;> simp [abs, shift, back_rep, Finset.image_image, Function.comp_def, heq]
    · have h1 : ¬ (abs P mt k s).now < mt := by simp [abs]; omega
      have h2 : (abs P mt k s).now = mt := by simp [abs]; omega
      rw [if_neg h1, if_pos h2, if_pos (by omega)]
      simp only [Option.some.injEq]
      ext <;> simp [abs, shift, back_rep, Finset.image_image, Function.comp_def] <;> omega
  | send i =>
    have hns : needSearch (Pm P mt) (abs P mt k s) i = needSearch (Pn P) s i := rfl
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  inWin_abs P hp hmt, abs_st, abs_msg, abs_searched, hns]
    split_ifs with hg <;> simp only [hg, ite_true, ite_false, and_self, true_and, and_true, not_false_eq_true,
      Option.map_some, Option.map_none, Option.some.injEq, if_pos, if_neg, implies_true]
    all_goals try (exfalso; simp_all; done)
    apply State.ext
    all_goals first
      | rfl
      | exact (abs_addBlock U P mt k s i _ _).symm
      | (funext j; by_cases h : j = i <;> simp [abs, h, Function.update_of_ne, hnow, hrl])
      | simp [abs, hrl]
  | ledgerNormal i =>
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_msg, abs_sentAt, abs_sentCreated, hle, Pm_T,
      normal_abs U P hp hmt]
    split_ifs with hg <;> simp only [hg, ite_true, ite_false, and_self, true_and, and_true, not_false_eq_true,
      Option.map_some, Option.map_none, Option.some.injEq, if_pos, if_neg, implies_true]
    all_goals try (exfalso; simp_all; done)
    apply State.ext
    all_goals first
      | rfl
      | exact (abs_addBlock U P mt k s i _ _).symm
      | (funext j; by_cases h : j = i <;> simp [abs, h, Function.update_of_ne, hnow, hrl])
      | simp [abs, hrl]
  | ledgerFault i f =>
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_msg, abs_sentAt, abs_sentCreated, hle, Pm_T,
      Pm_maxFaults, abs_faults, normal_abs U P hp hmt]
    split_ifs with hg <;> simp only [hg, ite_true, ite_false, and_self, true_and, and_true, not_false_eq_true,
      Option.map_some, Option.map_none, Option.some.injEq, if_pos, if_neg, implies_true]
    all_goals try (exfalso; simp_all; done)
    apply State.ext
    all_goals first
      | rfl
      | exact (abs_addBlock U P mt k s i _ _).symm
      | (funext j; by_cases h : j = i <;> simp [abs, h, Function.update_of_ne, hnow, hrl])
      | simp [abs, hrl]
  | timeout i =>
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_msg, abs_sentAt, hge, Pm_T]
    split_ifs with hg <;> simp only [hg, ite_true, ite_false, and_self, true_and, and_true, not_false_eq_true,
      Option.map_some, Option.map_none, Option.some.injEq, if_pos, if_neg, implies_true]
    all_goals try (exfalso; simp_all; done)
    apply State.ext
    all_goals first
      | rfl
      | exact (abs_addBlock U P mt k s i _ _).symm
      | (funext j; by_cases h : j = i <;> simp [abs, h, Function.update_of_ne, hnow, hrl])
      | simp [abs, hrl]
  | reply i ok =>
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_msg, Pm_lateApply, Pn_lateApply, hLA,
      Bool.false_eq_true, and_false, abs_replySet U P hp]
    split_ifs with hg <;> simp only [hg, ite_true, ite_false, and_self, true_and, and_true, not_false_eq_true,
      Option.map_some, Option.map_none, Option.some.injEq, if_pos, if_neg, implies_true]
    all_goals try (exfalso; simp_all; done)
    have hrl : (replySet U (Pn P) s i ok).late = s.late ∧ True := by
      refine ⟨?_, trivial⟩
      unfold replySet; generalize s.reply i = r; cases r <;> simp only [] <;> (try split_ifs) <;> rfl
    have hrl' := hrl.1
    apply State.ext
    all_goals first
      | rfl
      | exact (abs_addBlock U P mt k s i _ _).symm
      | (funext j; by_cases h : j = i <;> simp [abs, h, Function.update_of_ne, hnow, hrl])
      | simp [abs, hrl]
  | replyTrap i =>
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_msg, Pm_lateApply, Pn_lateApply, hLA,
      Bool.false_eq_true, and_false, Pm_traps, Pm_maxFaults, Pm_trapFinally, abs_faults]
    split_ifs with hg <;> simp only [hg, ite_true, ite_false, and_self, true_and, and_true, not_false_eq_true,
      Option.map_some, Option.map_none, Option.some.injEq, if_pos, if_neg, implies_true]
    all_goals try (exfalso; simp_all; done)
    all_goals
      apply State.ext
      all_goals first
        | rfl
        | exact (abs_addBlock U P mt k s i _ _).symm
        | (funext j; by_cases h : j = i <;> simp [abs, h, Function.update_of_ne, hnow, hrl])
        | simp [abs, hrl]
  | window i ok =>
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_msg, abs_st, inWin_abs P hp hmt,
      readFound_abs, abs_defin, abs_doubt]
    split_ifs <;> simp [abs_setI P hp]
  | search i ok =>
    have hns : needSearch (Pm P mt) (abs P mt k s) i = needSearch (Pn P) s i := rfl
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_msg, abs_st, inWin_abs P hp hmt, hns,
      readFound_abs, abs_defin, abs_doubt, abs_searched]
    split_ifs <;> simp [abs_setI P hp]
    rfl
  | watch =>
    have hw : ∀ t (j : ι), (((abs P mt k s).blocks t).filter (fun b => decide (b.memo = j))).length =
        ((s.blocks t).filter (fun b => decide (b.memo = j))).length := by
      intro t j; simp [abs, List.filter_map, Function.comp_def]
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_tripped, hw]
    split_ifs <;> rfl
  | upgrade =>
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_upgrades, abs_msg, Pm_maxUpgrades]
    split_ifs with hg <;> simp only [hg, ite_true, ite_false, and_self, true_and, and_true, not_false_eq_true,
      Option.map_some, Option.map_none, Option.some.injEq, if_pos, if_neg, implies_true]
    all_goals rfl
  | retake i =>
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_st, abs_retakes, Pm_maxRetakes]
    split_ifs with hg <;> simp only [hg, ite_true, ite_false, and_self, true_and, and_true, not_false_eq_true,
      Option.map_some, Option.map_none, Option.some.injEq, if_pos, if_neg, implies_true]
    all_goals try (exfalso; simp_all; done)
    apply State.ext
    all_goals first
      | rfl
      | exact (abs_addBlock U P mt k s i _ _).symm
      | (funext j; by_cases h : j = i <;> simp [abs, h, Function.update_of_ne, hnow, hrl])
      | simp [abs, hrl]
  | funds p =>
    simp only [next, kNext, reduceCtorEq, false_and, if_false, Pn_T, Pn_W, Pn_M, Pn_maxFaults, Pn_maxUpgrades, Pn_maxRetakes, Pn_traps, Pn_trapFinally, Pn_lateApply, Pm_W, Pm_M,  abs_faults, abs_funds, Pm_maxFaults]
    split_ifs with hg <;> simp only [hg, ite_true, ite_false, and_self, true_and, and_true, not_false_eq_true,
      Option.map_some, Option.map_none, Option.some.injEq, if_pos, if_neg, implies_true]
    all_goals rfl
  | lateExec i c =>
    simp [next, abs, hl]


theorem replySet_late (s : State ι τ) (i : ι) (ok : Bool) : (replySet U P s i ok).late = s.late := by
  unfold replySet; generalize s.reply i = r; cases r <;> simp only [] <;> (try split_ifs) <;> rfl

theorem replySet_now (s : State ι τ) (i : ι) (ok : Bool) : (replySet U P s i ok).now = s.now := by
  unfold replySet; generalize s.reply i = r; cases r <;> simp only [] <;> (try split_ifs) <;> rfl

theorem late_empty {P : Params} (hLA : P.lateApply = false) {s : State ι τ} (hs : Reachable U P s) :
    ∀ i, s.late i = ∅ := by
  induction hs with
  | init f => intro i; rfl
  | step a _ hn ih =>
    intro j
    cases a <;> simp only [next] at hn <;> (try split at hn) <;> (try split_ifs at hn) <;> cases hn
    all_goals (simp_all [shift, setI, replySet_late])

theorem now_step {s s' : State ι τ} {a : Act ι} (h : next U (Pn P) a s = some s') :
    s'.now = if a = .tick then s.now + 1 else s.now := by
  cases a <;> simp only [next] at h <;> (try split at h) <;> (try split_ifs at h) <;> cases h
  all_goals first | rfl | (exfalso; simp only [Pn_clock, reduceCtorEq] at *; done) | simp [setI, replySet_now]

theorem phase_step {mt k : ℕ} {s s' : State ι τ} {a : Act ι} (hp : Phase mt k s)
    (h : next U (Pn P) a s = some s') : Phase mt (kNext mt k a s) s' := by
  have hn := now_step U P h
  unfold kNext Phase at *
  by_cases ha : a = .tick
  · subst ha; simp only [if_true] at hn; simp only [true_and]
    rcases hp with ⟨rfl, h1⟩ | ⟨h1, h2⟩
    · by_cases hlt : s.now < mt
      · rw [if_neg (by omega)]; left; omega
      · rw [if_pos (by omega)]; right; omega
    · rw [if_pos (by omega)]; right; omega
  · simp only [ha, if_false, false_and] at hn ⊢; rw [hn]; exact hp

theorem abs_init (mt : ℕ) (f : ι → Bool) : abs P mt 0 (init U f : State ι τ) = init U f := by
  ext <;> simp [abs, init, rep]

theorem safety_abs (mt k : ℕ) (s : State ι τ) : Safety U (abs P mt k s) ↔ Safety U s := by
  simp only [Safety, NoDouble, FailedMovedNothing, ClaimPaidNothing, CreditedIsReal, applied_eq, appliedB_abs,
    List.length_map, readFound_abs, abs_st]

/-- **World → Spec.** Every World state reached under IC-1 is, through `abs`, a state the TLA+ window
reaches. -/
theorem window_fwd (mt : ℕ) (hmt : P.W + 1 ≤ mt) (hTW : P.T ≤ P.W) (hLA : P.lateApply = false) {s : State ι τ}
    (hs : Reachable U (Pn P) s) : ∃ k, Phase mt k s ∧ Reachable U (Pm P mt) (abs P mt k s) := by
  induction hs with
  | init f => exact ⟨0, Or.inl ⟨rfl, Nat.zero_le _⟩, by rw [abs_init]; exact Reachable.init f⟩
  | @step s s' a hr hn ih =>
    obtain ⟨k, hp, hr'⟩ := ih
    refine ⟨kNext mt k a s, phase_step U P hp hn, Reachable.step a hr' ?_⟩
    rw [step_abs U P hp hmt hTW (late_empty U (P := Pn P) (by simpa [Pn] using hLA) hr) hLA, hn]; rfl

/-- **Spec → World.** Every state the TLA+ window reaches under IC-1 is `abs` of a World state. -/
theorem window_bwd (mt : ℕ) (hmt : P.W + 1 ≤ mt) (hTW : P.T ≤ P.W) (hLA : P.lateApply = false) {ss : State ι τ}
    (hs : Reachable U (Pm P mt) ss) :
    ∃ k s, Phase mt k s ∧ Reachable U (Pn P) s ∧ ss = abs P mt k s := by
  induction hs with
  | init f => exact ⟨0, init U f, Or.inl ⟨rfl, Nat.zero_le _⟩, Reachable.init f, (abs_init U P mt f).symm⟩
  | @step ss ss' a _ hn ih =>
    obtain ⟨k, s, hp, hr, rfl⟩ := ih
    rw [step_abs U P hp hmt hTW (late_empty U (P := Pn P) (by simpa [Pn] using hLA) hr) hLA] at hn
    obtain ⟨s', hs', rfl⟩ := Option.map_eq_some_iff.1 hn
    exact ⟨kNext mt k a s, s', phase_step U P hp hs', Reachable.step a hr hs', rfl⟩

/-- the window decides nothing: Safety holds in every state the window reaches iff in every World state -/
theorem window_safety_iff (mt : ℕ) (hmt : P.W + 1 ≤ mt) (hTW : P.T ≤ P.W) (hLA : P.lateApply = false) :
    (∀ ss : State ι τ, Reachable U (Pm P mt) ss → Safety U ss) ↔
      (∀ s : State ι τ, Reachable U (Pn P) s → Safety U s) := by
  constructor
  · intro h s hs
    obtain ⟨k, _, hr⟩ := window_fwd U P mt hmt hTW hLA hs
    exact (safety_abs U P mt k s).1 (h _ hr)
  · intro h ss hs
    obtain ⟨k, s, _, hr, rfl⟩ := window_bwd U P mt hmt hTW hLA hs
    exact (safety_abs U P mt k s).2 (h s hr)

end Journal
