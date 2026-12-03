/-
The plants and dropped assumptions, proved as theorems: in each, a reachable state breaks Safety.
* `noDedup_breaks`: a ledger that does not deduplicate, with the search rule of model 4.1 (`searchUnknown = false`)
  or no search at all (`searchFirst = false`): a leg paid twice, with no ledger fault
  (TLC: plant-unknown-resend-nodedup.cfg, plant-resend-nodedup.cfg).
* `noProof_breaks`: the doubt rule without its block search (`noProofRule = true`): a failed pull that moved money
  (TLC: plant-noproof.cfg).
* `noIC1_breaks`: IC-1 dropped (`lateApply = true`): a failed pull that moved money (TLC: no-ic1.cfg).
-/
import Exchange.Journal.Safety

set_option linter.unusedSectionVars false

namespace Journal

variable {ι τ : Type} [DecidableEq ι] [DecidableEq τ] [Fintype ι] [Fintype τ]
variable (U : Universe ι τ) (P : Params)

/-- run a list of actions, each of which must be enabled -/
def runActs : List (Act ι) → State ι τ → Option (State ι τ)
  | [], s => some s
  | a :: as, s => (next U P a s).bind (runActs as)

theorem reachable_run {as : List (Act ι)} {s s' : State ι τ} (hs : Reachable U P s)
    (h : runActs U P as s = some s') : Reachable U P s' := by
  induction as generalizing s with
  | nil => simp [runActs] at h; exact h ▸ hs
  | cons a as ih =>
    simp only [runActs, Option.bind_eq_some_iff] at h
    obtain ⟨s1, h1, h2⟩ := h
    exact ih (Reachable.step a hs h1) h2

theorem noDedup_breaks (hd : P.dedup = false) (hs : P.searchFirst = false ∨ P.searchUnknown = false)
    (hMW : P.M ≤ P.W) (i : ι) (hi : U.isPull i = false) :
    ∃ s, Reachable U P s ∧ ¬ NoDouble U s := by
  rcases hs with h | h <;>
  · obtain ⟨s', hr⟩ : ∃ s', runActs U P [.send i, .ledgerNormal i, .reply i false, .send i, .ledgerNormal i]
        (init U (fun _ => true)) = some s' := by
      simp [runActs, next, init, inWin, needSearch, normal, addBlock, replySet, setI, Norm.reply, hd, hi, h, hMW,
        Nat.not_lt.2 hMW]
    refine ⟨s', reachable_run U P (Reachable.init _) hr, ?_⟩
    intro hD
    have := hD i
    simp [runActs, next, init, inWin, needSearch, normal, addBlock, replySet, setI, Norm.reply, hd, hi, h, hMW,
      Nat.not_lt.2 hMW] at hr
    subst hr
    simp [applied, Function.update_self] at this

theorem noProof_breaks (hNP : P.noProofRule = true) (hF0 : under 0 P.maxFaults = true)
    (hF1 : under 1 P.maxFaults = true) (hMW : P.M ≤ P.W) (i : ι) (hi : U.isPull i = true) :
    ∃ s, Reachable U P s ∧ ¬ FailedMovedNothing U s := by
  by_cases hss : P.searchFirst = true ∧ P.searchUnknown = true
  · obtain ⟨h1, h2⟩ := hss
    obtain ⟨s', hr⟩ : ∃ s', runActs U P [.send i, .ledgerNormal i, .reply i true, .search i true, .send i, .funds i,
        .ledgerFault i .applyThenFalseInsuf, .reply i true] (init U (fun _ => false)) = some s' := by
      simp [runActs, next, init, inWin, needSearch, normal, addBlock, replySet, setI, Norm.reply, hi, h1, h2, hMW,
        Nat.not_lt.2 hMW, readFound, hF0, hF1, Fault.applies, Fault.reply, absent, hNP]
    refine ⟨s', reachable_run U P (Reachable.init _) hr, fun hD => ?_⟩
    have := hD i hi
    simp [runActs, next, init, inWin, needSearch, normal, addBlock, replySet, setI, Norm.reply, hi, h1, h2, hMW,
        Nat.not_lt.2 hMW, readFound, hF0, hF1, Fault.applies, Fault.reply, absent, hNP] at hr
    subst hr
    simp [readFound] at this
  · have hor : P.searchFirst = false ∨ P.searchUnknown = false := by
      cases h1 : P.searchFirst <;> cases h2 : P.searchUnknown <;> simp_all
    rcases hor with hns | hns <;>
    · obtain ⟨s', hr⟩ : ∃ s', runActs U P [.send i, .ledgerNormal i, .reply i true, .send i, .funds i,
          .ledgerFault i .applyThenFalseInsuf, .reply i true] (init U (fun _ => false)) = some s' := by
        simp [runActs, next, init, inWin, needSearch, normal, addBlock, replySet, setI, Norm.reply, hi, hns, hMW,
          Nat.not_lt.2 hMW, readFound, hF0, hF1, Fault.applies, Fault.reply, absent, hNP]
      refine ⟨s', reachable_run U P (Reachable.init _) hr, fun hD => ?_⟩
      have := hD i hi
      simp [runActs, next, init, inWin, needSearch, normal, addBlock, replySet, setI, Norm.reply, hi, hns, hMW,
          Nat.not_lt.2 hMW, readFound, hF0, hF1, Fault.applies, Fault.reply, absent, hNP] at hr
      subst hr
      simp [readFound] at this

theorem runActs_append (as bs : List (Act ι)) (s : State ι τ) :
    runActs U P (as ++ bs) s = (runActs U P as s).bind (runActs U P bs) := by
  induction as generalizing s with
  | nil => simp [runActs]
  | cons a as ih =>
    simp only [List.cons_append, runActs]
    cases next U P a s <;> simp [ih]

/-- `n` clock steps that stay inside the window only move `now` -/
theorem run_ticks (n : ℕ) (s : State ι τ)
    (hc : P.clock = none ∨ ∃ mt, P.clock = some mt ∧ s.now + n ≤ mt) :
    runActs U P (List.replicate n .tick) s = some { s with now := s.now + n } := by
  induction n generalizing s with
  | zero => simp [runActs]
  | succ n ih =>
    rw [List.replicate_succ, runActs]
    have h1 : next U P .tick s = some { s with now := s.now + 1 } := by
      rcases hc with h | ⟨mt, h, hle⟩
      · simp [next, h]
      · simp [next, h]; omega
    rw [h1, Option.bind_some, ih]
    · simp; omega
    · rcases hc with h | ⟨mt, h, hle⟩
      · exact Or.inl h
      · exact Or.inr ⟨mt, h, by simp; omega⟩

theorem noIC1_breaks (hLA : P.lateApply = true) (hTM : P.T < P.M) (hMW : P.M < P.W)
    (hclk : P.clock = none ∨ ∃ mt, P.clock = some mt ∧ P.W + 1 ≤ mt) (i : ι) (hi : U.isPull i = true) :
    ∃ s, Reachable U P s ∧ ¬ FailedMovedNothing U s := by
  let s0 : State ι τ := init U (fun _ => true)
  -- Send at 0; T ticks; the call times out; its continuation sees the timeout (doubt set, the call kept as late)
  have hlt : ¬ (P.W < P.M) := by omega
  have hc1 : ∀ n, n ≤ P.W → (P.clock = none ∨ ∃ mt, P.clock = some mt ∧ 0 + n ≤ mt) := by
    intro n hn; rcases hclk with h | ⟨mt, h, hle⟩
    · exact Or.inl h
    · exact Or.inr ⟨mt, h, by omega⟩
  set k := P.T + (P.W - P.M + 1 - P.T) with hk
  have hkW : k ≤ P.W := by omega
  have hkT : P.T ≤ k := by omega
  have hkM : P.W < k + P.M := by omega
  have hsend : runActs U P [.send i] s0 = some { s0 with
      st := Function.update s0.st i .sending, msg := Function.update s0.msg i .inflight,
      searched := Function.update s0.searched i false, sentAt := Function.update s0.sentAt i 0,
      sentCreated := Function.update s0.sentCreated i 0 } := by
    simp [s0, runActs, next, init, inWin, needSearch, hlt]
  obtain ⟨s2, h2⟩ : ∃ s2, runActs U P ([.send i] ++ List.replicate k .tick ++ [.timeout i, .reply i true,
      .window i true, .lateExec i 0]) s0 = some s2 := by
    rw [runActs_append, runActs_append, hsend, Option.bind_some, run_ticks U P k _ (hc1 k hkW)]
    simp [s0, init, runActs, next, inWin, readFound, setI, replySet, normal, addBlock, hi, hLA, hkT, hkM, hkW,
      Nat.not_lt.2 hkW]
  refine ⟨s2, reachable_run U P (Reachable.init _) h2, fun hD => ?_⟩
  have := hD i hi
  rw [runActs_append, runActs_append, hsend, Option.bind_some, run_ticks U P k _ (hc1 k hkW)] at h2
  simp [s0, init, runActs, next, inWin, readFound, setI, replySet, normal, addBlock, hi, hLA, hkT, hkM, hkW,
      Nat.not_lt.2 hkW] at h2
  subst h2
  simp [readFound] at this

end Journal
