/-
The executable side of the agreement check and the trace replay: the successors of a state, as a list, proved to be exactly the `Step`
relation the proofs are about (`mem_succs`), and an encoding of a state as JSON in the variables of Journal.tla.
-/
import Exchange.Journal.Model
import Mathlib.Data.Finset.Lattice.Fold

set_option linter.unusedSectionVars false

namespace Journal

variable {ι τ : Type} [DecidableEq ι] [DecidableEq τ] [Fintype ι] [Fintype τ]
variable (U : Universe ι τ) (P : Params)

/-- the elements of a finite set of times, sorted ascending (computable) -/
def timesOf (S : Finset ℕ) : List ℕ := (List.range (S.sup id + 1)).filter (fun c => decide (c ∈ S))

theorem mem_timesOf {S : Finset ℕ} {c : ℕ} : c ∈ timesOf S ↔ c ∈ S := by
  simp only [timesOf, List.mem_filter, List.mem_range, decide_eq_true_eq, and_iff_right_iff_imp]
  intro h; have := Finset.le_sup (f := id) h; simp at this; omega

/-- every action label that can be enabled in `s`, for the items `items` -/
def allActs (items : List ι) (s : State ι τ) : List (Act ι) :=
  [.tick, .watch, .upgrade] ++ items.flatMap (fun i =>
    [.send i, .ledgerNormal i, .timeout i, .reply i true, .reply i false, .replyTrap i, .window i true,
      .window i false, .search i true, .search i false, .retake i, .funds i] ++
    Fault.all.map (.ledgerFault i) ++ (timesOf (s.late i)).map (.lateExec i))

/-- the successors of `s` (with repeats when two actions give the same state) -/
def succs (items : List ι) (s : State ι τ) : List (Act ι × State ι τ) :=
  (allActs items s).filterMap (fun a => (next U P a s).map (fun s' => (a, s')))

theorem fault_mem (f : Fault) : f ∈ Fault.all := by cases f <;> simp [Fault.all]

/-- **the executable successors are exactly the step relation** -/
theorem mem_succs (items : List ι) (hall : ∀ i, i ∈ items) (s s' : State ι τ) :
    (∃ a, (a, s') ∈ succs U P items s) ↔ Step U P s s' := by
  constructor
  · rintro ⟨a, h⟩
    simp only [succs, List.mem_filterMap, Option.map_eq_some_iff, Prod.mk.injEq] at h
    obtain ⟨a', _, s'', hn, rfl, rfl⟩ := h
    exact ⟨a', hn⟩
  · rintro ⟨a, hn⟩
    refine ⟨a, ?_⟩
    simp only [succs, List.mem_filterMap, Option.map_eq_some_iff, Prod.mk.injEq]
    refine ⟨a, ?_, s', hn, rfl, rfl⟩
    simp only [allActs, List.mem_append, List.mem_cons, List.mem_flatMap, List.mem_map, List.not_mem_nil]
    cases a with
    | tick => simp
    | watch => simp
    | upgrade => simp
    | lateExec i c =>
      have hc : c ∈ s.late i := by
        simp only [next] at hn; split_ifs at hn with h; exact h
      right; exact ⟨i, hall i, Or.inr ⟨c, mem_timesOf.2 hc, rfl⟩⟩
    | ledgerFault i f => right; exact ⟨i, hall i, Or.inl (Or.inr ⟨f, fault_mem f, rfl⟩)⟩
    | send i | ledgerNormal i | timeout i | replyTrap i | retake i | funds i =>
      right; exact ⟨i, hall i, Or.inl (Or.inl (by simp))⟩
    | reply i ok | window i ok | search i ok =>
      right; exact ⟨i, hall i, Or.inl (Or.inl (by cases ok <;> simp))⟩

/-! ## JSON in the variables of Journal.tla -/

def IS.str : IS → String
  | .queued => "queued" | .sending => "sending" | .unknown => "unknown" | .credited => "credited"
  | .failed => "failed" | .paid => "paid" | .claim => "claim"

def Msg.str : Msg → String
  | .none => "none" | .inflight => "inflight" | .replied => "replied" | .timedout => "timedout"

def Rep.str : Rep → String
  | .none => "none" | .ok => "ok" | .dup => "dup" | .tooold => "tooold" | .insuf => "insuf" | .x => "x"
  | .busy => "busy" | .okBogus => "okBogus" | .dupBogus => "dupBogus" | .generic => "generic"

def Act.tla : Act ι → String
  | .tick => "Tick" | .send _ => "Send" | .ledgerNormal _ => "Ledger" | .ledgerFault _ _ => "Ledger"
  | .timeout _ => "Timeout" | .reply _ _ => "Reply" | .replyTrap _ => "Reply" | .window _ _ => "Window"
  | .search _ _ => "Search" | .watch => "Watch" | .upgrade => "Upgrade" | .retake _ => "Retake"
  | .funds _ => "Funds" | .lateExec _ _ => "LateExec"

def jstr (s : String) : String := "\"" ++ s ++ "\""
def jobj (kv : List (String × String)) : String :=
  "{" ++ ",".intercalate (kv.map (fun (k, v) => jstr k ++ ":" ++ v)) ++ "}"
def jlist (xs : List String) : String := "[" ++ ",".intercalate xs ++ "]"
def jbool (b : Bool) : String := if b then "true" else "false"

/-- the state as JSON: each per-item variable a map from the item's name; `funds` over the pulls only, as in
Journal.tla; `blocks` a list of [memo, created, n] with n the block's index (one ledger) -/
def encode (items : List ι) (name : ι → String) (s : State ι τ) (t0 : τ) : String :=
  let per (f : ι → String) := jobj (items.map (fun i => (name i, f i)))
  let blocks := ((s.blocks t0).zipIdx).map (fun (b, n) => jlist [jstr (name b.memo), toString b.created, toString n])
  jobj [("now", toString s.now), ("st", per (fun i => jstr (s.st i).str)),
    ("created", per (fun i => toString (s.created i))), ("defin", per (fun i => jstr (s.defin i).str)),
    ("doubt", per (fun i => jbool (s.doubt i))), ("msg", per (fun i => jstr (s.msg i).str)),
    ("late", per (fun i => jlist ((timesOf (s.late i)).map toString))),
    ("sentAt", per (fun i => toString (s.sentAt i))), ("sentCreated", per (fun i => toString (s.sentCreated i))),
    ("reply", per (fun i => jstr (s.reply i).str)), ("blocks", jlist blocks),
    ("funds", jobj ((items.filter (fun i => U.isPull i)).map (fun i => (name i, jbool (s.funds i))))),
    ("faults", toString s.faults), ("upgrades", toString s.upgrades), ("retakes", toString s.retakes),
    ("searched", per (fun i => jbool (s.searched i))), ("tripped", jbool s.tripped)]

end Journal
