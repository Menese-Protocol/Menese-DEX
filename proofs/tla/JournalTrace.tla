---------------------------- MODULE JournalTrace ----------------------------
(***************************************************************************)
(* Trace validation (the method of    *)
(* "Validating Traces of Distributed Programs Against TLA+ Specifications",  *)
(* 2024).                                                                     *)
(*                                                                             *)
(* One trace is one pull or one payout leg from a PocketIC run, recorded by    *)
(* test/py/tracer.py: after every message the test sends and every round of    *)
(* ticks, the item's state (getPulls / getRow) and the number of blocks with   *)
(* its memo on the ledger (icrc3_get_blocks). A line is written when either    *)
(* changes. Times are whole seconds since the item was first seen.            *)
(*                                                                             *)
(* The trace is accepted when some behaviour of Journal's steps matches every  *)
(* line in order, with any number of unrecorded steps between two lines. The   *)
(* clock does not tick by one here: it jumps to the next line's time, or to an *)
(* earlier time at which the window path opens or the item's arguments become  *)
(* TooOld (created + W - M + 1, created + W + 1), while the item is queued or   *)
(* unknown. A call's deadline is not a jump point: a timeout then happens at   *)
(* the next time kept. Keeping each deadline chained a new clock value every T *)
(* seconds across a day. Leaving them out can only make *)
(* a trace harder to match, never easier, so an accepted trace stands; each    *)
(* rejected trace is read by hand before it is reported.                      *)
(*                                                                             *)
(* Check: INVARIANT Unmatched. A violation means the whole trace was matched   *)
(* (accepted); TLC printing "No error" means it was not (rejected), and the   *)
(* highest line matched is printed as <<"matched", k>>. Run single-threaded  *)
(* (TLC's default): the TLCGet/TLCSet register is per thread.                *)
(***************************************************************************)
EXTENDS Journal, Sequences, TLC

CONSTANTS Trace, I     \* the recorded lines [t, st, applied]; the item they belong to

ASSUME I \in Items /\ Cardinality(Items) = 1

VARIABLE l             \* the number of lines matched so far

Line(k) == Trace[k]
Matches(k) == /\ now = Line(k).t
              /\ st[I] = Line(k).st
              /\ Cardinality(Applied(I)) = Line(k).applied

TraceInit == /\ Init /\ l = 0 /\ TLCSet(1, 0)

\* the times after `now` and before the next line at which a time guard of Journal changes value
Marks == LET b == Line(l + 1).t IN
         {b} \cup {x \in (IF st[I] \in {"queued", "unknown"} THEN {created[I] + W - M + 1, created[I] + W + 1} ELSE {}) :
                     now < x /\ x < b}

TraceTick == /\ l < Len(Trace) /\ now < Line(l + 1).t
             /\ \E x \in Marks : now' = x
             /\ UNCHANGED <<st, created, defin, doubt, msg, late, sentAt, sentCreated, reply, blocks, funds, faults, upgrades, retakes, searched, tripped, l>>

Hidden == /\ l < Len(Trace) /\ Step /\ UNCHANGED l

Observe == /\ l < Len(Trace) /\ Matches(l + 1) /\ l' = l + 1 /\ UNCHANGED vars
           /\ IF TLCGet(1) < l + 1 THEN TLCSet(1, l + 1) /\ PrintT(<<"matched", l + 1>>) ELSE TRUE

TraceNext == Observe \/ TraceTick \/ Hidden

\* violated exactly when every line has been matched
Unmatched == l < Len(Trace)
=============================================================================
