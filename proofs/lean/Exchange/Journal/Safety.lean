/-
L1-a and L1-b: the TLA+ Safety (NoDouble, FailedMovedNothing, ClaimPaidNothing, CreditedIsReal) and "never loses a
claim", for every finite world: any finite type of items and of ledgers, any constants, either clock, any bounds
(or none) on faults, traps, allowance changes, upgrades and retakes.

Hypotheses (`Good P`): IC-1 (`lateApply = false`), the doubt rule with its block search (`noProofRule = false`), and
either a ledger that deduplicates (`dedup = true`) or the 4.2 search rule (`searchFirst ∧ searchUnknown`).
-/
import Exchange.Journal.Lemmas

set_option linter.unusedSectionVars false

namespace Journal

variable {ι τ : Type} [DecidableEq ι] [DecidableEq τ] [Fintype ι] [Fintype τ]
variable (U : Universe ι τ) (P : Params)

/-- the assumptions of the safety theorem -/
structure Good (P : Params) : Prop where
  ic1 : P.lateApply = false
  proof : P.noProofRule = false
  dd : P.dedup = true ∨ (P.searchFirst = true ∧ P.searchUnknown = true)

/-- the inductive invariant, per item -/
structure ItemInv (s : State ι τ) (i : ι) : Prop where
  late : s.late i = ∅
  msgSt : s.msg i ≠ .none → s.st i = .sending
  msgSearched : s.msg i ≠ .none → s.searched i = false
  sentC : s.msg i = .inflight → s.sentCreated i = s.created i
  bcreated : ∀ b ∈ appliedB U s.blocks i, b.created = s.created i
  one : (appliedB U s.blocks i).length ≤ 1
  cred : (s.st i = .credited ∨ s.st i = .paid) → appliedB U s.blocks i ≠ []
  fail : (s.st i = .failed ∨ s.st i = .claim) → appliedB U s.blocks i = []
  queued : s.st i = .queued → s.doubt i = false → appliedB U s.blocks i = []
  srch : s.searched i = true → appliedB U s.blocks i = []
  infl : P.searchFirst = true → P.searchUnknown = true → s.msg i = .inflight → appliedB U s.blocks i = []

def Inv (s : State ι τ) : Prop := ∀ i, ItemInv U P s i

theorem inv_init (f : ι → Bool) : Inv U P (init U f : State ι τ) := by
  intro i
  constructor <;> simp [init, appliedB]

/-- the invariant of item `k` depends only on `k`'s own fields and on the blocks -/
theorem ItemInv.frame {s s' : State ι τ} {k : ι} (h : ItemInv U P s k)
    (hl : s'.late k = s.late k) (hm : s'.msg k = s.msg k) (hse : s'.searched k = s.searched k)
    (hsc : s'.sentCreated k = s.sentCreated k) (hc : s'.created k = s.created k)
    (hb : appliedB U s'.blocks k = appliedB U s.blocks k) (hst : s'.st k = s.st k) (hd : s'.doubt k = s.doubt k) :
    ItemInv U P s' k := by
  obtain ⟨h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11⟩ := h
  constructor <;> simp only [hl, hm, hse, hsc, hc, hb, hst, hd] <;> assumption

theorem inv_shift (mt : ℕ) {s : State ι τ} {k : ι} (hk : ItemInv U P s k) : ItemInv U P (shift P mt s) k := by
  have hb := appliedB_shift U P mt s k
  have e1 : (shift P mt s).st = s.st := rfl
  have e2 : (shift P mt s).doubt = s.doubt := rfl
  have e3 : (shift P mt s).msg = s.msg := rfl
  have e4 : (shift P mt s).searched = s.searched := rfl
  have e5 : (shift P mt s).created k = back P mt (s.created k) := rfl
  have e6 : (shift P mt s).sentCreated k = back P mt (s.sentCreated k) := rfl
  have e7 : (shift P mt s).late k = (s.late k).image (back P mt) := rfl
  refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩
  · rw [e7, hk.late]; rfl
  · rw [e1, e3]; exact hk.msgSt
  · rw [e3, e4]; exact hk.msgSearched
  · rw [e3, e5, e6]; intro hm; rw [hk.sentC hm]
  · rw [hb, e5]; intro b hb'
    simp only [List.mem_map] at hb'
    obtain ⟨b0, hb0, rfl⟩ := hb'
    simp [hk.bcreated b0 hb0]
  · rw [hb, List.length_map]; exact hk.one
  · rw [hb, e1]; simpa using hk.cred
  · rw [hb, e1]; simpa using hk.fail
  · rw [hb, e1, e2]; simpa using hk.queued
  · rw [hb, e4]; simpa using hk.srch
  · rw [hb, e3]; simpa using hk.infl

/-- the key step: an execution that applies item `i`'s request finds no block of `i` yet -/
theorem apply_empty {s : State ι τ} {i : ι} (hG : Good P) (hi : ItemInv U P s i) (hm : s.msg i = .inflight)
    (hn : normal U P s i (s.sentCreated i) = .apply) : appliedB U s.blocks i = [] := by
  rcases hG.dd with hd | ⟨hsf, hsu⟩
  · unfold normal at hn
    rw [List.eq_nil_iff_forall_not_mem]
    intro b hb
    have hc := hi.bcreated b hb
    rw [mem_appliedB] at hb
    split_ifs at hn with h1 h2
    simp only [hd, Bool.true_and, Bool.not_eq_true, List.any_eq_false] at h2
    have := h2 b hb.1
    simp [hb.2, hc, hi.sentC hm] at this
  · exact hi.infl hsf hsu hm

theorem msg_none_of_st {s : State ι τ} {i : ι} (hi : ItemInv U P s i) (h : s.st i ≠ .sending) : s.msg i = .none := by
  by_contra hm; exact h (hi.msgSt hm)

/-- as `frame`, for a step that changes only `k`'s call slot, and only from one outstanding call to another -/
theorem ItemInv.frameMsg {s s' : State ι τ} {k : ι} (h : ItemInv U P s k)
    (hl : s'.late k = s.late k) (hm1 : s'.msg k ≠ .none → s.msg k ≠ .none)
    (hm2 : s'.msg k = .inflight → s.msg k = .inflight) (hse : s'.searched k = s.searched k)
    (hsc : s'.sentCreated k = s.sentCreated k) (hc : s'.created k = s.created k)
    (hb : appliedB U s'.blocks k = appliedB U s.blocks k) (hst : s'.st k = s.st k) (hd : s'.doubt k = s.doubt k) :
    ItemInv U P s' k := by
  obtain ⟨h1, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11⟩ := h
  refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> simp only [hl, hse, hsc, hc, hb, hst, hd]
  · exact h1
  · exact fun hm => h2 (hm1 hm)
  · exact fun hm => h3 (hm1 hm)
  · exact fun hm => h4 (hm2 hm)
  all_goals first | assumption | exact fun a b hm => h11 a b (hm2 hm)

/-- a ledger execution of `i`'s outstanding call (`Ledger`, normal or a fault mode) -/
theorem inv_exec (hG : Good P) {s s' : State ι τ} {i k : ι} (hi : ItemInv U P s i) (hk : ItemInv U P s k)
    (hm : s.msg i = .inflight) (d : Bool) (hd : d = true → normal U P s i (s.sentCreated i) = .apply)
    (eb : s'.blocks = addBlock U s i (s.sentCreated i) d) (em : s'.msg = Function.update s.msg i .replied)
    (el : s'.late = s.late) (ese : s'.searched = s.searched) (esc : s'.sentCreated = s.sentCreated)
    (ec : s'.created = s.created) (est : s'.st = s.st) (edb : s'.doubt = s.doubt) :
    ItemInv U P s' k := by
  have hb := appliedB_addBlock U s i (s.sentCreated i) d k
  rw [← eb] at hb
  by_cases hki : k = i
  · subst hki
    have hst := hk.msgSt (by rw [hm]; simp)
    have hse := hk.msgSearched (by rw [hm]; simp)
    refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> simp only [el, ese, esc, ec, est, edb, em, hb,
      Function.update_self]
    · exact hk.late
    · exact fun _ => hst
    · exact fun _ => hse
    · simp
    · split_ifs with h
      · rw [apply_empty U P hG hk hm (hd h.1)]
        intro b hb'; simp at hb'; rw [hb']; exact hk.sentC hm
      · exact hk.bcreated
    · split_ifs with h
      · rw [apply_empty U P hG hk hm (hd h.1)]; simp
      · exact hk.one
    · simp [hst]
    · simp [hst]
    · simp [hst]
    · simp [hse]
    · simp
  · refine hk.frame U P (by rw [el]) (by rw [em, Function.update_of_ne hki]) (by rw [ese]) (by rw [esc])
      (by rw [ec]) ?_ (by rw [est]) (by rw [edb])
    rw [hb]; simp [hki]

/-- a continuation's update of item `i` by `setI` with its call slot emptied -/
theorem inv_set {s s' : State ι τ} {i k : ι} (hk : ItemInv U P s k) (v : IS) (rec : Bool) (d : Rep) (db : Bool)
    (hcred : (v = .credited ∨ v = .paid) → readFound U s i = true)
    (hfail : (v = .failed ∨ v = .claim ∨ v = .queued) → readFound U s i = false)
    (hrec : rec = true → readFound U s i = false)
    (hsrch : s.searched i = true → readFound U s i = false)
    (eb : s'.blocks = s.blocks) (em : s'.msg = Function.update s.msg i .none ∨ (s'.msg = s.msg ∧ s.msg i = .none))
    (el : s'.late = s.late) (ese : s'.searched = s.searched) (esc : s'.sentCreated = s.sentCreated)
    (ec : s'.created = (setI s i v rec d db).created) (est : s'.st = Function.update s.st i v)
    (edb : s'.doubt = Function.update s.doubt i db) :
    ItemInv U P s' k := by
  have hmk : s'.msg i = .none := by rcases em with h | ⟨h, h'⟩ <;> simp [h, *]
  by_cases hki : k = i
  · subst hki
    refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> simp only [el, ese, esc, ec, est, edb, eb, hmk,
      Function.update_self, setI, ne_eq, not_true_eq_false, false_implies, reduceCtorEq, implies_true]
    · exact hk.late
    · split_ifs with hr
      · rw [(readFound_false U s k).1 (hrec hr)]; simp
      · exact hk.bcreated
    · exact hk.one
    · intro h; exact (readFound_iff U s k).1 (hcred h)
    · intro h; exact (readFound_false U s k).1 (hfail (by rcases h with h | h <;> simp [h]))
    · intro h _; exact (readFound_false U s k).1 (hfail (by simp [h]))
    · intro h; exact (readFound_false U s k).1 (hsrch h)
  · have hm' : s'.msg k = s.msg k := by rcases em with h | ⟨h, _⟩ <;> simp [h, Function.update_of_ne hki]
    refine hk.frame U P (by rw [el]) hm' (by rw [ese]) (by rw [esc]) ?_ (by rw [eb])
      (by rw [est, Function.update_of_ne hki]) (by rw [edb, Function.update_of_ne hki])
    rw [ec]; simp only [setI]; split_ifs <;> simp [Function.update_of_ne hki]

/-- the invariant is inductive -/
theorem inv_step (hG : Good P) {s s' : State ι τ} {a : Act ι} (h : Inv U P s) (hs : next U P a s = some s') :
    Inv U P s' := by
  intro k
  have hk := h k
  cases a with
  | tick =>
    simp only [next] at hs
    split at hs
    · cases hs; exact hk.frame U P rfl rfl rfl rfl rfl rfl rfl rfl
    · split_ifs at hs with h1 h2
      · cases hs; exact hk.frame U P rfl rfl rfl rfl rfl rfl rfl rfl
      · cases hs; exact inv_shift U P _ hk
  | send i =>
    simp only [next] at hs
    split_ifs at hs with hg
    cases hs
    obtain ⟨hst, hmsg, _, hns⟩ := hg
    by_cases hki : k = i
    · subst hki
      refine ⟨hk.late, fun _ => by simp, fun _ => by simp, fun _ => by simp, hk.bcreated, hk.one,
        fun h => by simp at h, fun h => by simp at h, fun h => by simp at h, fun h => by simp at h, ?_⟩
      intro hsf hsu _
      rcases hns with hn | hse
      · simp [needSearch, hsf, hsu] at hn
        rcases hst with hq | hu
        · exact hk.queued hq hn.1
        · exact absurd hu hn.2
      · exact hk.srch hse
    · exact hk.frame U P rfl (by simp [Function.update_of_ne hki]) (by simp [Function.update_of_ne hki])
        (by simp [Function.update_of_ne hki]) rfl rfl (by simp [Function.update_of_ne hki]) rfl
  | ledgerNormal i =>
    simp only [next] at hs
    split_ifs at hs with hg
    cases hs
    exact inv_exec U P hG (h i) hk hg.1 _ (fun h => of_decide_eq_true h) rfl rfl rfl rfl rfl rfl rfl rfl
  | ledgerFault i f =>
    simp only [next] at hs
    split_ifs at hs with hg
    cases hs
    exact inv_exec U P hG (h i) hk hg.1 _ (fun h => by simp at h; exact h.2) rfl rfl rfl rfl rfl rfl rfl rfl
  | timeout i =>
    simp only [next] at hs
    split_ifs at hs with hg
    cases hs
    by_cases hki : k = i
    · subst hki
      exact hk.frameMsg U P rfl (fun _ => by rw [hg.1]; simp) (fun h => by simp at h) rfl rfl rfl rfl rfl rfl
    · exact hk.frame U P rfl (by simp [Function.update_of_ne hki]) rfl rfl rfl rfl rfl rfl
  | reply i ok =>
    simp only [next, hG.ic1, Bool.false_eq_true, and_false, ite_false] at hs
    split_ifs at hs with hg
    cases hs
    obtain ⟨v, rc, d, db, hr, hc, hf, hrc, _⟩ := replySet_spec U P s i ok hG.proof
    have hsi : s.searched i = false := (h i).msgSearched (by rcases hg with h | h <;> simp [h])
    refine inv_set U P hk v rc d db hc hf hrc (fun h => by simp [hsi] at h) ?_ (Or.inl ?_) ?_ ?_ ?_ ?_ ?_ ?_
    all_goals simp only [hr, setI]
  | replyTrap i =>
    simp only [next, hG.ic1, Bool.false_eq_true, and_false, ite_false] at hs
    split_ifs at hs with hg htf <;> cases hs <;>
    · have hsti : s.st i = .sending := (h i).msgSt (by rcases hg.1 with h | h <;> simp [h])
      have hsi : s.searched i = false := (h i).msgSearched (by rcases hg.1 with h | h <;> simp [h])
      by_cases hki : k = i
      · subst hki
        refine ⟨hk.late, fun h => by simp at h, fun h => by simp at h, fun h => by simp at h, hk.bcreated, hk.one,
          ?_, ?_, ?_, ?_, fun _ _ h => by simp at h⟩ <;> simp [hsti, hsi]
      · exact hk.frame U P rfl (by simp [Function.update_of_ne hki]) rfl rfl rfl rfl
          (by simp [Function.update_of_ne hki]) (by simp [Function.update_of_ne hki])
  | window i ok =>
    simp only [next] at hs
    split_ifs at hs with hg h1 h2 h3
    · cases hs; exact hk
    · cases hs
      exact inv_set U P hk _ false _ _ (fun _ => h2) (fun h => by simp [credit] at h; split_ifs at h <;> simp at h)
        (fun h => by simp at h) (fun hse => (readFound_false U s i).2 ((h i).srch hse)) rfl (Or.inr ⟨rfl, hg.2.1⟩) rfl rfl rfl rfl rfl rfl
    · cases hs
      have h2' : readFound U s i = false := by simpa using h2
      exact inv_set U P hk _ false _ _ (fun h => by simp at h) (fun _ => h2') (fun h => by simp at h)
        (fun _ => h2') rfl (Or.inr ⟨rfl, hg.2.1⟩) rfl rfl rfl rfl rfl rfl
    · cases hs
      have h2' : readFound U s i = false := by simpa using h2
      exact inv_set U P hk _ true _ _ (fun h => by simp at h) (fun _ => h2') (fun _ => h2')
        (fun _ => h2') rfl (Or.inr ⟨rfl, hg.2.1⟩) rfl rfl rfl rfl rfl rfl
  | search i ok =>
    simp only [next] at hs
    split_ifs at hs with hg h1 h2
    · cases hs; exact hk
    · cases hs
      exact inv_set U P hk _ false _ _ (fun _ => h2) (fun h => by simp [credit] at h; split_ifs at h <;> simp at h)
        (fun h => by simp at h) (fun hse => (readFound_false U s i).2 ((h i).srch hse)) rfl (Or.inr ⟨rfl, hg.2.2.2.1⟩) rfl rfl rfl rfl rfl rfl
    · cases hs
      have h2' : readFound U s i = false := by simpa using h2
      by_cases hki : k = i
      · subst hki
        refine ⟨hk.late, ?_, ?_, ?_, hk.bcreated, hk.one, hk.cred, hk.fail, hk.queued,
          fun _ => (readFound_false U s k).1 h2', hk.infl⟩ <;> simp [hg.2.2.2.1]
      · exact hk.frame U P rfl rfl (by simp [Function.update_of_ne hki]) rfl rfl rfl rfl rfl
  | watch =>
    simp only [next] at hs
    split_ifs at hs with hg
    cases hs; exact hk.frame U P rfl rfl rfl rfl rfl rfl rfl rfl
  | upgrade =>
    simp only [next] at hs
    split_ifs at hs with hg
    cases hs
    have hmk := hg.2 k
    refine ⟨hk.late, fun h => by simp [hmk] at h, fun h => by simp [hmk] at h, fun h => by simp [hmk] at h,
      hk.bcreated, hk.one, ?_, ?_, ?_, hk.srch, fun _ _ h => by simp [hmk] at h⟩
    all_goals (simp only []; split_ifs <;> simp_all [hk.cred, hk.fail, hk.queued])
  | retake i =>
    simp only [next] at hs
    split_ifs at hs with hg
    cases hs
    have hai := (h i).fail (Or.inr hg.2.1)
    have hmi := msg_none_of_st U P (h i) (by rw [hg.2.1]; simp)
    by_cases hki : k = i
    · subst hki
      refine ⟨hk.late, fun h => by simp [hmi] at h, fun h => by simp [hmi] at h, fun h => by simp [hmi] at h,
        ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> simp [hai]
    · exact hk.frame U P rfl rfl rfl rfl (by simp [Function.update_of_ne hki]) rfl
        (by simp [Function.update_of_ne hki]) rfl
  | funds p =>
    simp only [next] at hs
    split_ifs at hs with hg
    cases hs; exact hk.frame U P rfl rfl rfl rfl rfl rfl rfl rfl
  | lateExec i c =>
    simp only [next] at hs
    split_ifs at hs with hg
    simp [(h i).late] at hg

/-- every reachable state satisfies the invariant -/
theorem inv_reachable (hG : Good P) {s : State ι τ} (hs : Reachable U P s) : Inv U P s := by
  induction hs with
  | init f => exact inv_init U P f
  | step a _ hn ih => exact inv_step U P hG ih hn

/-- **L1-a.** The TLA+ Safety, for every finite world. -/
theorem safety (hG : Good P) {s : State ι τ} (hs : Reachable U P s) : Safety U s := by
  have h := inv_reachable U P hG hs
  refine ⟨fun i => (h i).one, fun i _ hf => ?_, fun i _ hc => ?_, fun i hc => ?_⟩
  · exact (readFound_false U s i).2 ((h i).fail (Or.inl hf))
  · exact (readFound_false U s i).2 ((h i).fail (Or.inr hc))
  · exact (readFound_iff U s i).2 ((h i).cred hc)

/-- **L1-b (1).** A claim is left only by taking it again. -/
theorem claim_kept (hG : Good P) {s s' : State ι τ} {a : Act ι} (hs : Reachable U P s)
    (hn : next U P a s = some s') (i : ι) (hc : s.st i = .claim) :
    s'.st i = .claim ∨ a = .retake i := by
  have hi := inv_reachable U P hG hs i
  have hm := msg_none_of_st U P hi (by rw [hc]; simp)
  cases a with
  | retake j =>
    by_cases hj : j = i
    · subst hj; right; rfl
    · simp only [next] at hn; split_ifs at hn; cases hn; left; simp [Function.update_of_ne (Ne.symm hj), hc]
  | tick =>
    left; simp only [next] at hn
    split at hn
    · cases hn; exact hc
    · split_ifs at hn <;> cases hn <;> exact hc
  | upgrade => left; simp only [next] at hn; split_ifs at hn; cases hn; simp [hc]
  | send j | ledgerNormal j | ledgerFault j _ | timeout j | reply j _ | replyTrap j | window j _ | search j _ =>
    left
    by_cases hj : j = i
    · subst hj; simp only [next] at hn; split_ifs at hn <;> simp_all
    · simp only [next] at hn
      split_ifs at hn <;> cases hn <;>
        first
        | exact hc
        | (simp only [replySet] at *; split <;> (try split_ifs) <;> simp [setI, Function.update_of_ne (Ne.symm hj), hc])
        | simp [setI, Function.update_of_ne (Ne.symm hj), hc]
  | watch | funds _ | lateExec _ _ => left; simp only [next] at hn; split_ifs at hn; cases hn; exact hc

/-- **L1-b (2).** A leg leaves the books only paid, with its block on the ledger. -/
theorem leg_closed (hG : Good P) {s : State ι τ} (hs : Reachable U P s) (i : ι) (hp : s.st i = .paid) :
    readFound U s i = true :=
  (safety U P hG hs).2.2.2 i (Or.inr hp)

/-- **L1-b (3).** A claim leg paid nothing, so taking it again cannot pay twice. -/
theorem claim_unpaid (hG : Good P) {s : State ι τ} (hs : Reachable U P s) (i : ι) (hl : U.isPull i = false)
    (hc : s.st i = .claim) : readFound U s i = false :=
  (safety U P hG hs).2.2.1 i hl hc

end Journal
