/-
L1-c: the books equal the ledgers, plus what is in flight, per ledger, in every reachable state.

Assumption A-8 (README.md): the exchange's balance on ledger `t` moves only by the blocks that carry
its memos. A pull's block adds `amount`; a leg's block takes `amount` (the transfer plus the fee it names). So the
balance's change since the start is `ledgerDelta s t`, the signed sum over the blocks on `t`.
* `booked`: Σ amount of the credited pulls on `t` − Σ amount of the paid legs on `t` (escrow credited, owed removed);
* `inFlight`: the same signed sum over the items on `t` that have their block but are not yet credited or paid.
-/
import Exchange.Journal.Safety
import Mathlib.Algebra.BigOperators.Group.Finset.Basic
import Mathlib.Algebra.BigOperators.Group.List.Basic

set_option linter.unusedSectionVars false

open BigOperators

namespace Journal

variable {ι τ : Type} [DecidableEq ι] [DecidableEq τ] [Fintype ι] [Fintype τ]
variable (U : Universe ι τ) (P : Params)

/-- an item's signed amount on its ledger: + for a pull (into the exchange), − for a leg (out of it) -/
def sgn (i : ι) : ℤ := if U.isPull i then (U.amount i : ℤ) else -(U.amount i : ℤ)

/-- the change in the exchange's balance on ledger `t`, from the blocks with its memos (A-8) -/
def ledgerDelta (s : State ι τ) (t : τ) : ℤ := ((s.blocks t).map (fun b => sgn U b.memo)).sum

def settled (s : State ι τ) (i : ι) : Bool := decide (s.st i = .credited) || decide (s.st i = .paid)

/-- the books: credited pulls less paid legs, on ledger `t` -/
def booked (s : State ι τ) (t : τ) : ℤ :=
  ∑ i ∈ Finset.univ.filter (fun i => U.ledger i = t ∧ settled s i = true), sgn U i

/-- in flight: items on `t` whose transfer is on the ledger but not yet in the books -/
def inFlight (s : State ι τ) (t : τ) : ℤ :=
  ∑ i ∈ Finset.univ.filter (fun i => U.ledger i = t ∧ readFound U s i = true ∧ settled s i = false), sgn U i

theorem replySet_blocks (s : State ι τ) (i : ι) (ok : Bool) : (replySet U P s i ok).blocks = s.blocks := by
  unfold replySet
  generalize s.reply i = r
  cases r <;> simp only [] <;> (try split_ifs) <;> rfl

/-- every block sits on its memo's own ledger -/
def BlocksHome (s : State ι τ) : Prop := ∀ t, ∀ b ∈ s.blocks t, U.ledger b.memo = t

theorem blocksHome_reachable {s : State ι τ} (hs : Reachable U P s) : BlocksHome U s := by
  induction hs with
  | init f => intro t b hb; simp [init] at hb
  | step a _ hn ih =>
    have hadd : ∀ (s : State ι τ) (i c d), BlocksHome U s → ∀ t, ∀ b ∈ addBlock U s i c d t, U.ledger b.memo = t := by
      intro s i c d h t b hb
      unfold addBlock at hb
      split_ifs at hb
      · by_cases ht : t = U.ledger i
        · subst ht
          simp only [Function.update_self, List.mem_append, List.mem_singleton] at hb
          rcases hb with hb | rfl
          · exact h _ b hb
          · rfl
        · rw [Function.update_of_ne ht] at hb; exact h t b hb
      · exact h t b hb
    cases a <;> simp only [next] at hn <;> (try split at hn) <;> (try split_ifs at hn) <;> cases hn
    all_goals first
      | exact ih
      | exact hadd _ _ _ _ ih
      | (intro t b hb; simp only [shift, List.mem_map] at hb; obtain ⟨b0, hb0, rfl⟩ := hb; exact ih t b0 hb0)
      | (intro t b hb; exact ih t b (by simpa [setI] using hb))
      | (intro t b hb; exact ih t b (by simpa [replySet_blocks] using hb))

/-- the number of blocks with memo `i` on `t` is 1 exactly when `t` is `i`'s ledger and the block is there -/
theorem count_memo {s : State ι τ} (hH : BlocksHome U s) (hD : NoDouble U s) (t : τ) (i : ι) :
    ((s.blocks t).map Block.memo).count i = if U.ledger i = t ∧ readFound U s i = true then 1 else 0 := by
  rw [List.count_eq_countP, List.countP_map, List.countP_eq_length_filter]
  have e : ∀ l : List (Block ι), l.filter ((fun x => x == i) ∘ Block.memo) = l.filter (fun b => decide (b.memo = i)) := by
    intro l; congr 1
  rw [e]
  by_cases ht : U.ledger i = t
  · subst ht
    have h1 := hD i
    have h2 := readFound_iff U s i
    simp only [applied, appliedB] at h1 h2
    simp only [true_and]
    split_ifs with hr
    · have hpos := List.length_pos_iff.2 (h2.1 hr)
      omega
    · have : ((s.blocks (U.ledger i)).filter (fun b => decide (b.memo = i))) = [] := by
        by_contra hne; exact hr (h2.2 hne)
      rw [this]; rfl
  · rw [ite_cond_eq_false _ _ (by simp [ht]), List.length_eq_zero_iff, List.filter_eq_nil_iff]
    intro b hb
    simp only [decide_eq_true_eq]
    intro hbi; subst hbi; exact ht (hH t b hb)

/-- **L1-c.** Per ledger, the change in the exchange's balance equals its books plus what is in flight. -/
theorem books (hG : Good P) {s : State ι τ} (hs : Reachable U P s) (t : τ) :
    ledgerDelta U s t = booked U s t + inFlight U s t := by
  have hS := safety U P hG hs
  have hH := blocksHome_reachable U P hs
  have e1 : ledgerDelta U s t = (((s.blocks t).map Block.memo).map (sgn U)).sum := by
    simp [ledgerDelta, List.map_map, Function.comp_def]
  rw [e1, Finset.sum_list_map_count]
  rw [Finset.sum_subset (Finset.subset_univ _) (fun i _ hi => by
    simp only [List.mem_toFinset] at hi
    simp [List.count_eq_zero_of_not_mem hi])]
  simp only [count_memo U hH hS.1 t, ite_smul, one_nsmul, zero_nsmul]
  rw [← Finset.sum_filter]
  unfold booked inFlight
  rw [← Finset.sum_union]
  · apply Finset.sum_congr _ (fun _ _ => rfl)
    ext i
    simp only [Finset.mem_filter, Finset.mem_univ, true_and, Finset.mem_union]
    constructor
    · rintro ⟨hl, hr⟩
      cases hset : settled s i
      · exact Or.inr ⟨hl, hr, rfl⟩
      · exact Or.inl ⟨hl, rfl⟩
    · rintro (⟨hl, hset⟩ | ⟨hl, hr, _⟩)
      · exact ⟨hl, hS.2.2.2 i (by simpa [settled] using hset)⟩
      · exact ⟨hl, hr⟩
  · rw [Finset.disjoint_filter]
    intro i _ h1 h2; rw [h1.2] at h2; exact Bool.noConfusion h2.2.2

end Journal
