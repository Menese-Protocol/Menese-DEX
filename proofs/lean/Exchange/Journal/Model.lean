/-
The exchange's payment journal (proofs/tla/Journal.tla, model 4.2, sha256 3c2735ea…) as a
Lean state machine.

One set of actions serves two layers:
* `Journal.Spec` is `Params.clock = some MaxTime`: the windowed clock of Journal.tla 29-36 and 123-133, with the
  counters bounded, one ledger (`τ = Unit`);
* `Journal.World` is `Params.clock = none`: an unbounded clock, any finite set of ledgers, counters unbounded
  (`maxFaults = none` etc.).

Each action is `next U P a s`, a function of the state and the action's label (which carries every choice the TLA+
action's existential quantifiers make). `Step` is `∃ a, next U P a s = some s'`. Each case cites the TLA+ lines it
transcribes.
-/
import Mathlib.Data.Finset.Image
import Mathlib.Data.List.Basic
import Mathlib.Data.Fintype.Basic

namespace Journal

/-- item state (`st`, Journal.tla 86) -/
inductive IS | queued | sending | unknown | credited | failed | paid | claim
  deriving DecidableEq, Repr, Inhabited

/-- the call outstanding (`msg`, 90) -/
inductive Msg | none | inflight | replied | timedout
  deriving DecidableEq, Repr, Inhabited

/-- replies and refusals (`reply`, `defin`): every string value either variable takes in Journal.tla -/
inductive Rep | none | ok | dup | tooold | insuf | x | busy | okBogus | dupBogus | generic
  deriving DecidableEq, Repr, Inhabited

/-- `Normal(i, c)` (151-155) -/
inductive Norm | tooold | dup | insuf | apply
  deriving DecidableEq, Repr

/-- the ledger fault modes of `Ledger` (167) -/
inductive Fault | rejectBefore | applyThenReject | applyThenBusy | okNoApply | dupLie | generic | applyThenFalseInsuf
  deriving DecidableEq, Repr

def Fault.all : List Fault :=
  [.rejectBefore, .applyThenReject, .applyThenBusy, .okNoApply, .dupLie, .generic, .applyThenFalseInsuf]

/-- the reply a fault mode gives (168-173) -/
def Fault.reply : Fault → Rep
  | .rejectBefore | .applyThenReject => .x
  | .applyThenBusy => .busy
  | .okNoApply => .okBogus
  | .dupLie => .dupBogus
  | .generic => .generic
  | .applyThenFalseInsuf => .insuf

/-- whether a fault mode applies the request (when the ledger would) (174) -/
def Fault.applies : Fault → Bool
  | .applyThenReject | .applyThenBusy | .applyThenFalseInsuf => true
  | _ => false

/-- a block: the memo (= item) and created_at_time. Its index `n` is its position in the ledger's list (4.1). -/
structure Block (ι : Type) where
  memo : ι
  created : ℕ
  deriving DecidableEq, Repr

/-- the world: which items are pulls, each item's ledger and amount -/
structure Universe (ι τ : Type) where
  isPull : ι → Bool
  ledger : ι → τ
  amount : ι → ℕ

/-- the constants (64-76). `clock = some MaxTime` is the TLA+ window; `none` is an unbounded clock.
A bound `none` is no bound. -/
structure Params where
  W : ℕ
  M : ℕ
  T : ℕ
  clock : Option ℕ
  maxFaults : Option ℕ
  maxUpgrades : Option ℕ
  maxRetakes : Option ℕ
  lateApply : Bool
  traps : Bool
  noProofRule : Bool
  trapFinally : Bool
  dedup : Bool
  searchFirst : Bool
  searchUnknown : Bool
  deriving DecidableEq, Repr

/-- `n < bound`, no bound when `none` -/
def under (n : ℕ) : Option ℕ → Bool
  | none => true
  | some m => decide (n < m)

/-- the variables (84-97) -/
@[ext] structure State (ι τ : Type) where
  now : ℕ
  st : ι → IS
  created : ι → ℕ
  defin : ι → Rep
  doubt : ι → Bool
  msg : ι → Msg
  late : ι → Finset ℕ
  sentAt : ι → ℕ
  sentCreated : ι → ℕ
  reply : ι → Rep
  blocks : τ → List (Block ι)
  funds : ι → Bool
  faults : ℕ
  upgrades : ℕ
  retakes : ℕ
  searched : ι → Bool
  tripped : Bool

/-- the action labels: one per TLA+ action, carrying its choices (286-290, 125) -/
inductive Act (ι : Type)
  | tick
  | send (i : ι)
  | ledgerNormal (i : ι)
  | ledgerFault (i : ι) (f : Fault)
  | timeout (i : ι)
  | reply (i : ι) (ok : Bool)
  | replyTrap (i : ι)
  | window (i : ι) (ok : Bool)
  | search (i : ι) (ok : Bool)
  | watch
  | upgrade
  | retake (i : ι)
  | funds (p : ι)
  | lateExec (i : ι) (c : ℕ)
  deriving DecidableEq, Repr

variable {ι τ : Type} [DecidableEq ι] [DecidableEq τ] [Fintype ι] [Fintype τ]
variable (U : Universe ι τ) (P : Params)

/-- `Init` (107-121); `f` is the initial `funds` of the pulls (a leg's entry is fixed to `false`) -/
def init (f : ι → Bool) : State ι τ where
  now := 0
  st := fun _ => .queued
  created := fun _ => 0
  defin := fun _ => .none
  doubt := fun _ => false
  msg := fun _ => .none
  late := fun _ => ∅
  sentAt := fun _ => 0
  sentCreated := fun _ => 0
  reply := fun _ => .none
  blocks := fun _ => []
  funds := fun i => U.isPull i && f i
  faults := 0
  upgrades := 0
  retakes := 0
  searched := fun _ => false
  tripped := false

/-- the blocks with memo `i`, on `i`'s ledger (`Applied(i)`, 103) -/
def applied (s : State ι τ) (i : ι) : List (Block ι) :=
  (s.blocks (U.ledger i)).filter (fun b => decide (b.memo = i))

/-- `HasBlock(i)` = `ReadFound(i)` (104, 192) -/
def readFound (s : State ι τ) (i : ι) : Bool :=
  (s.blocks (U.ledger i)).any (fun b => decide (b.memo = i))

/-- `InWindowPath(i)` (136) -/
def inWin (s : State ι τ) (i : ι) : Bool := decide (s.now + P.M > s.created i + P.W)

/-- `NeedSearch(i)` (4.2, 148): looked for in the blocks before it is sent again -/
def needSearch (s : State ι τ) (i : ι) : Bool :=
  P.searchFirst && (s.doubt i || (P.searchUnknown && decide (s.st i = .unknown)))

/-- `Normal(i, c)` (163-167) -/
def normal (s : State ι τ) (i : ι) (c : ℕ) : Norm :=
  if s.now > c + P.W then .tooold
  else if P.dedup && (s.blocks (U.ledger i)).any (fun b => decide (b.memo = i) && decide (b.created = c)) then .dup
  else if U.isPull i && !s.funds i then .insuf
  else .apply

/-- the reply of a normal execution (165) -/
def Norm.reply : Norm → Rep
  | .apply => .ok
  | .dup => .dup
  | .tooold => .tooold
  | .insuf => .insuf

/-- `Execute`'s block: appended on `i`'s ledger when `doApply` (158, 182) -/
def addBlock (s : State ι τ) (i : ι) (c : ℕ) (doApply : Bool) : τ → List (Block ι) :=
  if doApply then Function.update s.blocks (U.ledger i) (s.blocks (U.ledger i) ++ [⟨i, c⟩]) else s.blocks

/-- `Credit(i)` (194) -/
def credit (i : ι) : IS := if U.isPull i then .credited else .paid

/-- `Absent(i, e)` (197-199): the new state and whether the arguments are made again -/
def absent (i : ι) (e : Rep) : IS × Bool :=
  if U.isPull i then (.failed, false) else if e = .tooold then (.queued, true) else (.claim, false)

/-- `Set(i, s, rec, d, db)` (201-205) -/
def setI (s : State ι τ) (i : ι) (v : IS) (rec : Bool) (d : Rep) (db : Bool) : State ι τ :=
  { s with
    st := Function.update s.st i v
    created := if rec then Function.update s.created i s.now else s.created
    defin := Function.update s.defin i (if rec then .none else d)
    doubt := Function.update s.doubt i db }

/-- the item part of `Reply(i, ok)`'s non-trap branch (220-235) -/
def replySet (s : State ι τ) (i : ι) (ok : Bool) : State ι τ :=
  let r := s.reply i
  match r with
  | .x => setI s i .unknown false (s.defin i) true
  | .ok | .dup =>
      if ok then setI s i (if readFound U s i then credit U i else .unknown) false (s.defin i) (s.doubt i)
      else setI s i .unknown false (s.defin i) (s.doubt i)
  | .okBogus | .dupBogus => setI s i .unknown false (s.defin i) (s.doubt i)
  | .busy => setI s i .unknown false (s.defin i) (s.doubt i)
  | _ =>
      if r = .tooold ∧ U.isPull i then setI s i .unknown false .tooold (s.doubt i)
      else if s.defin i ≠ r then setI s i .unknown false r (s.doubt i)
      else if s.doubt i then setI s i .unknown false r true
      else if P.noProofRule then setI s i (absent U i r).1 (absent U i r).2 r (s.doubt i)
      else if !ok then setI s i .unknown false r (s.doubt i)
      else if readFound U s i then setI s i (credit U i) false r (s.doubt i)
      else setI s i (absent U i r).1 (absent U i r).2 r (s.doubt i)

/-- `Back(x)` (124) for the window `mt` -/
def back (mt : ℕ) (x : ℕ) : ℕ := if x - 1 > mt - P.W - 1 then x - 1 else mt - P.W - 1

/-- `Tick`'s second disjunct (127-133): every stored time moved back by one -/
def shift (mt : ℕ) (s : State ι τ) : State ι τ :=
  { s with
    created := fun i => back P mt (s.created i)
    sentAt := fun i => back P mt (s.sentAt i)
    sentCreated := fun i => back P mt (s.sentCreated i)
    late := fun i => (s.late i).image (back P mt)
    blocks := fun t => (s.blocks t).map (fun b => ⟨b.memo, back P mt b.created⟩) }

/-- one step of the journal for the action `a`, or `none` when `a` is not enabled -/
def next : Act ι → State ι τ → Option (State ι τ)
  -- Tick (125-133); an unbounded clock only moves forward
  | .tick, s =>
      match P.clock with
      | none => some { s with now := s.now + 1 }
      | some mt =>
          if s.now < mt then some { s with now := s.now + 1 }
          else if s.now = mt then some (shift P mt s)
          else none
  -- Send (150-158)
  | .send i, s =>
      if (s.st i = .queued ∨ s.st i = .unknown) ∧ s.msg i = .none ∧ inWin P s i = false ∧
          (needSearch P s i = false ∨ s.searched i = true) then
        some { s with
          searched := Function.update s.searched i false
          st := Function.update s.st i .sending
          msg := Function.update s.msg i .inflight
          sentAt := Function.update s.sentAt i s.now
          sentCreated := Function.update s.sentCreated i (s.created i) }
      else none
  -- Ledger, the honest execution (161-165, 175)
  | .ledgerNormal i, s =>
      if s.msg i = .inflight ∧ s.now ≤ s.sentAt i + P.T then
        let n := normal U P s i (s.sentCreated i)
        some { s with
          blocks := addBlock U s i (s.sentCreated i) (decide (n = .apply))
          reply := Function.update s.reply i n.reply
          msg := Function.update s.msg i .replied }
      else none
  -- Ledger, a fault mode (166-175)
  | .ledgerFault i f, s =>
      if s.msg i = .inflight ∧ s.now ≤ s.sentAt i + P.T ∧ under s.faults P.maxFaults = true then
        let n := normal U P s i (s.sentCreated i)
        some { s with
          faults := s.faults + 1
          blocks := addBlock U s i (s.sentCreated i) (f.applies && decide (n = .apply))
          reply := Function.update s.reply i f.reply
          msg := Function.update s.msg i .replied }
      else none
  -- Timeout (185-189)
  | .timeout i, s =>
      if s.msg i = .inflight ∧ s.now ≥ s.sentAt i + P.T then
        some { s with
          reply := Function.update s.reply i .x
          msg := Function.update s.msg i .timedout }
      else none
  -- Reply(i, ok), the continuation that does not trap (209-213, 220-236)
  | .reply i ok, s =>
      if s.msg i = .replied ∨ s.msg i = .timedout then
        let s1 := replySet U P s i ok
        some { s1 with
          msg := Function.update s.msg i .none
          late := if s.msg i = .timedout ∧ P.lateApply = true
                  then Function.update s.late i (insert (s.sentCreated i) (s.late i)) else s.late }
      else none
  -- Reply(i, FALSE), the continuation traps (214-219)
  | .replyTrap i, s =>
      if (s.msg i = .replied ∨ s.msg i = .timedout) ∧ P.traps = true ∧ under s.faults P.maxFaults = true then
        some { s with
          msg := Function.update s.msg i .none
          late := if s.msg i = .timedout ∧ P.lateApply = true
                  then Function.update s.late i (insert (s.sentCreated i) (s.late i)) else s.late
          faults := s.faults + 1
          st := if P.trapFinally then Function.update s.st i .unknown else s.st
          doubt := if P.trapFinally then Function.update s.doubt i true else s.doubt }
      else none
  -- Window(i, ok) (238-244)
  | .window i ok, s =>
      if (s.st i = .queued ∨ s.st i = .unknown) ∧ s.msg i = .none ∧ inWin P s i = true then
        if !ok then some s
        else if readFound U s i then some (setI s i (credit U i) false (s.defin i) (s.doubt i))
        else if U.isPull i then some (setI s i .failed false (s.defin i) (s.doubt i))
        else some (setI s i .queued true .none false)
      else none
  -- Search(i, ok) (260-266)
  | .search i ok, s =>
      if needSearch P s i = true ∧ s.searched i = false ∧
          (s.st i = .queued ∨ s.st i = .unknown) ∧ s.msg i = .none ∧ inWin P s i = false then
        if !ok then some s
        else if readFound U s i then some (setI s i (credit U i) false (s.defin i) (s.doubt i))
        else some { s with searched := Function.update s.searched i true }
      else none
  -- Watch (258-261)
  | .watch, s =>
      if s.tripped = false ∧ ∃ t, ∃ i, ((s.blocks t).filter (fun b => decide (b.memo = i))).length ≥ 2 then
        some { s with tripped := true }
      else none
  -- Upgrade (264-268)
  | .upgrade, s =>
      if under s.upgrades P.maxUpgrades = true ∧ ∀ i, s.msg i = .none then
        some { s with
          upgrades := s.upgrades + 1
          st := fun i => if s.st i = .sending then .unknown else s.st i }
      else none
  -- Retake(i) (271-277)
  | .retake i, s =>
      if U.isPull i = false ∧ s.st i = .claim ∧ under s.retakes P.maxRetakes = true then
        some { s with
          retakes := s.retakes + 1
          st := Function.update s.st i .queued
          created := Function.update s.created i s.now
          defin := Function.update s.defin i .none }
      else none
  -- Funds(p) (280-283)
  | .funds p, s =>
      if U.isPull p = true ∧ under s.faults P.maxFaults = true then
        some { s with
          faults := s.faults + 1
          funds := Function.update s.funds p (!s.funds p) }
      else none
  -- LateExec(i, c) (179-183)
  | .lateExec i c, s =>
      if c ∈ s.late i then
        some { s with
          late := Function.update s.late i ((s.late i).erase c)
          blocks := addBlock U s i c (decide (normal U P s i c = .apply)) }
      else none

/-- `Next` (292) -/
def Step (s s' : State ι τ) : Prop := ∃ a, next U P a s = some s'

/-- the states `Spec` reaches (301) -/
inductive Reachable : State ι τ → Prop
  | init (f : ι → Bool) : Reachable (init U f)
  | step {s s' : State ι τ} (a : Act ι) : Reachable s → next U P a s = some s' → Reachable s'

/-! ## The properties (305-314) -/

/-- no memo is ever applied twice on its ledger -/
def NoDouble (s : State ι τ) : Prop := ∀ i, (applied U s i).length ≤ 1
/-- a failed pull moved no money -/
def FailedMovedNothing (s : State ι τ) : Prop := ∀ i, U.isPull i = true → s.st i = .failed → readFound U s i = false
/-- a claim leg paid nothing -/
def ClaimPaidNothing (s : State ι τ) : Prop := ∀ i, U.isPull i = false → s.st i = .claim → readFound U s i = false
/-- what the exchange books is on the ledger -/
def CreditedIsReal (s : State ι τ) : Prop := ∀ i, (s.st i = .credited ∨ s.st i = .paid) → readFound U s i = true

def Safety (s : State ι τ) : Prop :=
  NoDouble U s ∧ FailedMovedNothing U s ∧ ClaimPaidNothing U s ∧ CreditedIsReal U s

end Journal
