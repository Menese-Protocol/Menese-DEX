/-
`lake env lean --run Main/Agree.lean <pulls> <legs> <W> <M> <T> <MaxTime> <MaxFaults> <MaxUpgrades> <MaxRetakes> <LateApply> <Traps>
  <NoProofRule> <TrapFinally> <Dedup> <SearchFirst> <SearchUnknown>`: the reachable state graph of the Lean model
(the TLA+ window clock), by breadth-first search with `succs` (proved equal to `Step`, `Journal.mem_succs`).
Prints `N <index> <json>` per state and `E <from> <to> <TLA+ action>` per transition.
-/
import Exchange.Exec.Graph
import Std.Data.HashMap

open Journal

/-- the action with every choice it makes, for the coverage lines -/
def detail {n : Nat} (mt : Nat) (s : State (Fin n) Unit) : Act (Fin n) → String
  | .tick => if s.now = mt then "Tick(window slides)" else "Tick(clock moves)"
  | .ledgerNormal _ => "Ledger(normal)"
  | .ledgerFault _ f => s!"Ledger({repr f})"
  | .reply _ ok => s!"Reply(ok={ok})"
  | .replyTrap _ => "Reply(trap)"
  | .window _ ok => s!"Window(ok={ok})"
  | .search _ ok => s!"Search(ok={ok})"
  | a => Act.tla a

def parseBool (s : String) : Bool := s == "TRUE" || s == "true"

def runGraph (np nl mt : Nat) (P : Params) : IO Unit := do
  let n := np + nl
  let items : List (Fin n) := List.finRange n
  let name : Fin n → String := fun i => if i.val < np then s!"p{i.val + 1}" else s!"l{i.val - np + 1}"
  let U : Universe (Fin n) Unit := { isPull := fun i => decide (i.val < np), ledger := fun _ => (), amount := fun _ => 0 }
  let out ← IO.getStdout
  let mut idx : Std.HashMap String Nat := {}
  let mut queue : Array (State (Fin n) Unit) := #[]
  -- the initial states: every funds value of the pulls
  for m in List.range (2 ^ np) do
    let f : Fin n → Bool := fun i => (m / 2 ^ i.val) % 2 == 1
    let s := init U f
    let e := encode U items name s ()
    if !idx.contains e then
      out.putStrLn s!"N {idx.size} {e}"
      out.putStrLn s!"I {idx.size}"
      idx := idx.insert e idx.size
      queue := queue.push s
  let mut head := 0
  let mut cov : Std.HashMap String Nat := {}
  while head < queue.size do
    let some s := queue[head]? | break
    let si := idx.getD (encode U items name s ()) 0
    head := head + 1
    for (a, s') in succs U P items s do
      let e := encode U items name s' ()
      let j ← match idx.get? e with
        | some j => pure j
        | none => do
            let j := idx.size
            out.putStrLn s!"N {j} {e}"
            idx := idx.insert e j
            queue := queue.push s'
            pure j
      out.putStrLn s!"E {si} {j} {Act.tla a}"
      let d := detail mt s a
      cov := cov.insert d (cov.getD d 0 + 1)
  for (d, c) in cov.toList do
    out.putStrLn s!"C {c} {d}"

def main (args : List String) : IO UInt32 := do
  match args with
  | [np, nl, w, m, t, mt, mf, mu, mr, la, tr, npr, tf, dd, sf, su] =>
    let P : Params := Params.mk w.toNat! m.toNat! t.toNat! (some mt.toNat!) (some mf.toNat!) (some mu.toNat!)
      (some mr.toNat!) (parseBool la) (parseBool tr) (parseBool npr) (parseBool tf) (parseBool dd) (parseBool sf)
      (parseBool su)
    runGraph np.toNat! nl.toNat! mt.toNat! P
    return 0
  | _ => IO.eprintln "usage: agree <pulls> <legs> W M T MaxTime MaxFaults MaxUpgrades MaxRetakes LateApply Traps NoProofRule TrapFinally Dedup SearchFirst SearchUnknown"; return 2
