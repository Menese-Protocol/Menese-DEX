/-
Recorded traces of the exchange replayed through the Lean step function.

`lake env lean --run Main/Replay.lean < traces.txt`. Each trace in the input is
  T <key>
  P <W> <M> <T> <MaxTime> <MaxFaults> <MaxUpgrades> <MaxRetakes> <LateApply> <Traps> <NoProofRule> <TrapFinally>
    <Dedup> <SearchFirst> <SearchUnknown>
  K pull|leg
  L <t> <st> <applied>        (one per recorded line)
  END
The rule is JournalTrace.tla's, for a world of one item: from Init, any number of hidden steps (every action of
Journal but Tick, through `succs`, which is proved equal to `Step`), the clock jumping only to the next line's time
or to a time at which a time guard changes (created + W - M + 1, created + W + 1, while queued or unknown), and a
line observed when `now`, the item's state and its number of blocks equal the line's. A trace is accepted when
every line is observed. Prints `R <key> accepted|rejected <highest line matched> <lines> states <n>`.
-/
import Exchange.Exec.Graph
import Std.Data.HashSet

open Journal

def parseBool (s : String) : Bool := s == "TRUE" || s == "true"

def parseIS : String → Option IS
  | "queued" => some .queued | "sending" => some .sending | "unknown" => some .unknown
  | "credited" => some .credited | "failed" => some .failed | "paid" => some .paid | "claim" => some .claim
  | _ => none

structure Line where
  t : Nat
  st : IS
  applied : Nat

def replay (P : Params) (isPull : Bool) (lines : Array Line) : Nat × Bool × Nat := Id.run do
  let U : Universe (Fin 1) Unit := { isPull := fun _ => isPull, ledger := fun _ => (), amount := fun _ => 0 }
  let items : List (Fin 1) := [0]
  let name : Fin 1 → String := fun _ => "it"
  let i : Fin 1 := 0
  let len := lines.size
  let key (s : State (Fin 1) Unit) (l : Nat) : String := s!"{l} {encode U items name s ()}"
  let mut seen : Std.HashSet String := {}
  let mut queue : Array (State (Fin 1) Unit × Nat) := #[]
  for f in (if isPull then [false, true] else [false]) do
    let s := init U (fun _ => f)
    let k := key s 0
    if !seen.contains k then
      seen := seen.insert k
      queue := queue.push (s, 0)
  let mut head := 0
  let mut best := 0
  while head < queue.size do
    let some (s, l) := queue[head]? | break
    head := head + 1
    if l > best then best := l
    if l == len then return (len, true, seen.size)
    let some ln := lines[l]? | break
    let mut nexts : Array (State (Fin 1) Unit × Nat) := #[]
    -- Observe
    if s.now == ln.t && s.st i == ln.st && (applied U s i).length == ln.applied then
      nexts := nexts.push (s, l + 1)
    -- TraceTick: the clock jumps to a mark before the next line, or to its time
    if s.now < ln.t then
      let guards := if s.st i == .queued || s.st i == .unknown then
          [s.created i + P.W - P.M + 1, s.created i + P.W + 1] else []
      for x in ln.t :: guards.filter (fun x => s.now < x && x < ln.t) do
        nexts := nexts.push ({ s with now := x }, l)
    -- Hidden: every step of Journal but the clock's
    for (a, s') in succs U P items s do
      match a with
      | .tick => pure ()
      | _ => nexts := nexts.push (s', l)
    for (s', l') in nexts do
      let k := key s' l'
      if !seen.contains k then
        seen := seen.insert k
        queue := queue.push (s', l')
  return (best, false, seen.size)

def main : IO UInt32 := do
  let stdin ← IO.getStdin
  let out ← IO.getStdout
  let mut key := ""
  let mut P? : Option Params := none
  let mut isPull := false
  let mut lines : Array Line := #[]
  let mut bad := false
  repeat
    let line ← stdin.getLine
    if line.isEmpty then break
    let ws := (line.trimAscii.toString.splitOn " ").filter (· ≠ "")
    match ws with
    | ["T", k] => key := k; P? := none; lines := #[]; bad := false
    | ["P", w, m, t, mt, mf, mu, mr, la, tr, npr, tf, dd, sf, su] =>
      P? := some (Params.mk w.toNat! m.toNat! t.toNat! (some mt.toNat!) (some mf.toNat!) (some mu.toNat!)
        (some mr.toNat!) (parseBool la) (parseBool tr) (parseBool npr) (parseBool tf) (parseBool dd) (parseBool sf)
        (parseBool su))
    | ["K", k] => isPull := k == "pull"
    | ["L", t, st, a] =>
      match parseIS st with
      | some v => lines := lines.push { t := t.toNat!, st := v, applied := a.toNat! }
      | none => bad := true
    | ["END"] =>
      match P? with
      | some P =>
        if bad then out.putStrLn s!"R {key} error 0 {lines.size} states 0"
        else
          let (best, ok, n) := replay P isPull lines
          out.putStrLn s!"R {key} {if ok then "accepted" else "rejected"} {best} {lines.size} states {n}"
      | none => out.putStrLn s!"R {key} error 0 0 states 0"
      out.flush
    | _ => pure ()
  return 0
