/-
Lemmas about the journal's blocks and its item-updating helpers, used by the safety proof.
-/
import Exchange.Journal.Model
import Mathlib.Data.List.Basic

set_option linter.unusedSectionVars false

namespace Journal

variable {ι τ : Type} [DecidableEq ι] [DecidableEq τ] [Fintype ι] [Fintype τ]
variable (U : Universe ι τ) (P : Params)

/-- the blocks with memo `i` on `i`'s ledger, for a blocks map -/
def appliedB (bl : τ → List (Block ι)) (i : ι) : List (Block ι) :=
  (bl (U.ledger i)).filter (fun b => decide (b.memo = i))

theorem applied_eq (s : State ι τ) (i : ι) : applied U s i = appliedB U s.blocks i := rfl

theorem readFound_iff (s : State ι τ) (i : ι) : readFound U s i = true ↔ appliedB U s.blocks i ≠ [] := by
  simp [readFound, appliedB, List.filter_eq_nil_iff]

theorem readFound_false (s : State ι τ) (i : ι) : readFound U s i = false ↔ appliedB U s.blocks i = [] := by
  rw [← Bool.not_eq_true, readFound_iff]; simp

theorem mem_appliedB {bl : τ → List (Block ι)} {i : ι} {b : Block ι} :
    b ∈ appliedB U bl i ↔ b ∈ bl (U.ledger i) ∧ b.memo = i := by
  simp [appliedB]

theorem appliedB_addBlock (s : State ι τ) (j : ι) (c : ℕ) (d : Bool) (i : ι) :
    appliedB U (addBlock U s j c d) i =
      if d = true ∧ i = j then appliedB U s.blocks i ++ [⟨j, c⟩] else appliedB U s.blocks i := by
  unfold addBlock appliedB
  by_cases hd : d = true
  · simp only [hd, ite_true, true_and]
    by_cases hl : U.ledger i = U.ledger j
    · rw [hl, Function.update_self, List.filter_append]
      by_cases hij : i = j
      · subst hij; simp
      · simp [hij, Ne.symm hij]
    · have hij : i ≠ j := fun h => hl (h ▸ rfl)
      simp [Function.update_of_ne hl, hij]
  · simp [hd]

theorem appliedB_shift (mt : ℕ) (s : State ι τ) (i : ι) :
    appliedB U (shift P mt s).blocks i =
      (appliedB U s.blocks i).map (fun b => ⟨b.memo, back P mt b.created⟩) := by
  simp only [appliedB, shift, List.filter_map]
  rfl

/-- every branch of `replySet` is one `setI`, and what it sets is backed by the blocks -/
theorem replySet_spec (s : State ι τ) (i : ι) (ok : Bool) (hNP : P.noProofRule = false) :
    ∃ v rec d db, replySet U P s i ok = setI s i v rec d db ∧
      ((v = .credited ∨ v = .paid) → readFound U s i = true) ∧
      ((v = .failed ∨ v = .claim ∨ v = .queued) → readFound U s i = false) ∧
      (rec = true → readFound U s i = false) ∧
      v ≠ .sending := by
  unfold replySet
  generalize hr : s.reply i = r
  cases r <;> simp only []
  all_goals (try split_ifs) <;> refine ⟨_, _, _, _, rfl, ?_, ?_, ?_, ?_⟩
  all_goals ((try simp only [credit, absent] at *); (try split_ifs at *) <;> simp_all)

end Journal
