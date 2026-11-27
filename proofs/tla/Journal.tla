------------------------------- MODULE Journal -------------------------------
(***************************************************************************)
(* The exchange's payment journal against one ICRC ledger, as src/Exchange.mo  *)
(* writes it: pulls (icrc2_transfer_from into the                            *)
(* exchange) and legs (icrc1_transfer payouts), the doubt rule, the dedupe     *)
(* window, block reads, upgrades and the ledger fault modes gate 8 uses.       *)
(*                                                                             *)
(* Each `await` splits a method into message handlers; each handler is one     *)
(* atomic step here:               *)
(*   Send        pullOnce / payOnce up to the call (Exchange.mo 316-335, 395-412) *)
(*   Ledger      the ledger executing the call (ICRC-1/2 dedupe, TooOld)       *)
(*   Timeout     the bounded-wait call timing out at the exchange              *)
(*   Reply       the continuation after the call, including verifyBlock and    *)
(*               findByMemo, which read the ledger's blocks (336-364, 413-447) *)
(*   Window      the dedupe-window path: findByMemo once now > created+W-M     *)
(*               (318-326, 396-403)                                            *)
(*   Upgrade     stop (waits for every call), upgrade, recover() (2481-2490)   *)
(*   Retake      a claim taken again (takeClaim / claimAutoRetries, 2318)      *)
(*                                                                             *)
(* findByMemo and verifyBlock are taken as one step. That is exact here         *)
(* because both run only while the item has no call outstanding, so no ledger *)
(* step of this item can fall between their reads.                             *)
(*                                                                             *)
(* Assumption IC-1 (the IC's bounded-wait calls): a call is executed by the    *)
(* ledger before its deadline or not at all, and the exchange sees the         *)
(* timeout at the deadline. LateApply = TRUE drops IC-1: a timed-out call may  *)
(* still be executed until the ledger's window refuses it.                     *)
(*                                                                             *)
(* The clock (version 2). Every guard compares two times by their difference,  *)
(* so the clock is kept as a window of MaxTime steps: at now = MaxTime a Tick   *)
(* moves every stored time back by one instead of moving now forward, and a    *)
(* time older than Floor = now - W - 1 is kept at Floor. That is exact: every  *)
(* guard has the same value at Floor as at any older time (the window path is  *)
(* taken, a call's deadline has passed, a request is TooOld), and the ledger's *)
(* duplicate check compares only times newer than now - W, which are never    *)
(* moved to Floor. So time runs without bound and the state space stays finite. *)
(*                                                                             *)
(* Liveness assumptions (LiveSpec), on top of IC-1:                            *)
(*   L-1  finitely many ledger faults, trapped continuations and allowance      *)
(*        changes (MaxFaults);                                                 *)
(*   L-2  a call that is sent again and again is eventually executed before    *)
(*        its deadline (strong fairness on Ledger);                            *)
(*   L-3  a block read asked again and again eventually answers (strong        *)
(*        fairness on the read that answers, Reply(i, TRUE), Window(i, TRUE)). *)
(*   L-4  an item that can be sent again and again is eventually sent (strong *)
(*        fairness on Send). The sweep runs every 5 s and offers every open    *)
(*        item in id order (Exchange.mo 2380, sweep); the window path opens    *)
(*        W - M = 85,800 s after the arguments are made. Added in version 2.1 *)
(*        so that liveness does not rest on luck in the order of offers.    *)
(* Version 3: constant TrapFinally models the outer try ... finally of each *)
(*   attempt: a                              *)
(*   continuation that traps leaves the item "unknown" with doubt set.       *)
(*   FALSE gives version 2.1's trap, which leaves the item "sending".        *)
(* Version 4 (G1): constant Dedup says     *)
(*   whether the ledger refuses an identical request inside its window (a     *)
(*   SHOULD in ICRC-1). Constant SearchFirst is the build's rule that an item *)
(*   in doubt is settled from the blocks before anything is sent again: Send  *)
(*   needs a Search that proved the memo absent since the last send. FALSE is *)
(*   the plant (a repeat sent at once). Watch is the watch on a second block  *)
(*   for one memo, which trips the token's breaker (tripped).                 *)
(* Version 4.2 (Finding F-2): constant SearchUnknown is the build's rule that *)
(*   every item "unknown" (an earlier attempt whose outcome is not proven,    *)
(*   with or without doubt) is searched for before it is sent again. FALSE is *)
(*   version 4.1's rule (only an item in doubt), kept as the plant           *)
(*   plant-unknown-resend-nodedup: a reply that did not prove the outcome     *)
(*   (a block read that leaves the block out, busy, a first refusal, a bogus  *)
(*   Ok or Duplicate) then leads to a repeat without a search.                *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS
    Pulls, Legs,        \* item ids; a pull or leg's memo is its id
    W,                  \* the ledger's dedupe window, in clock steps
    M,                  \* the exchange's margin before the window closes (MARGIN)
    T,                  \* the call timeout (callTimeoutSec)
    MaxTime, MaxFaults, MaxUpgrades, MaxRetakes,
    LateApply,          \* FALSE: assumption IC-1 holds
    Traps,              \* TRUE: a continuation may trap after its call (ML-21)
    NoProofRule,        \* TRUE: the plant: a repeated refusal is believed without the block search
    TrapFinally,        \* TRUE: the outer finally of each attempt: a trapped
                        \* continuation leaves the item "unknown" with doubt; FALSE: it stays "sending" (version 2.1)
    Dedup,              \* TRUE: the ledger refuses an identical request inside its window (version 4)
    SearchFirst,        \* TRUE: an item in doubt is searched for in the blocks before it is sent again (G1)
    SearchUnknown       \* TRUE: so is every item "unknown", in doubt or not (version 4.2, Finding F-2)

ASSUME T < M /\ M < W /\ MaxTime >= W + 1

Items == Pulls \cup Legs
IsPull(i) == i \in Pulls
Errs == {"insuf", "generic", "tooold"}

VARIABLES
    now,        \* the clock
    st,         \* item state: queued sending unknown credited failed paid claim
    created,    \* created_at_time of the item's current arguments
    defin,      \* the refusal seen last ("none" or an error), for the doubt rule
    doubt,      \* TRUE once an attempt's outcome was not seen (a reject or timeout)
    msg,        \* the call outstanding: "none" | "inflight" | "replied" | "timedout"
    late,       \* per item: created_at values of calls that timed out and may still execute (LateApply only)
    sentAt, sentCreated, reply,
    blocks,     \* the ledger's blocks: [memo, created, n], n the block's index (version 4.1: two applied requests are two blocks)
    funds,      \* per pull: whether the payer's allowance and balance cover it
    faults, upgrades, retakes,
    searched,   \* per item: a search since the last send proved the memo absent (version 4)
    tripped     \* the token's breaker, tripped by a second block for one memo (version 4)

vars == <<now, st, created, defin, doubt, msg, late, sentAt, sentCreated, reply, blocks, funds, faults, upgrades, retakes, searched, tripped>>

Done(i) == IF IsPull(i) THEN st[i] \in {"credited", "failed"} ELSE st[i] \in {"paid", "claim"}

Applied(i) == {b \in blocks : b.memo = i}
HasBlock(i) == Applied(i) # {}
Outstanding == \E i \in Items : msg[i] # "none"

Init ==
    /\ now = 0
    /\ st = [i \in Items |-> "queued"]
    /\ created = [i \in Items |-> 0]
    /\ defin = [i \in Items |-> "none"]
    /\ doubt = [i \in Items |-> FALSE]
    /\ msg = [i \in Items |-> "none"]
    /\ late = [i \in Items |-> {}]
    /\ sentAt = [i \in Items |-> 0]
    /\ sentCreated = [i \in Items |-> 0]
    /\ reply = [i \in Items |-> "none"]
    /\ blocks = {}
    /\ funds \in [Pulls -> BOOLEAN]
    /\ faults = 0 /\ upgrades = 0 /\ retakes = 0
    /\ searched = [i \in Items |-> FALSE] /\ tripped = FALSE

Floor == MaxTime - W - 1
Back(x) == IF x - 1 > Floor THEN x - 1 ELSE Floor
Tick == \/ /\ now < MaxTime /\ now' = now + 1
           /\ UNCHANGED <<created, sentAt, sentCreated, late, blocks>>
        \/ /\ now = MaxTime /\ now' = now
           /\ created' = [i \in Items |-> Back(created[i])]
           /\ sentAt' = [i \in Items |-> Back(sentAt[i])]
           /\ sentCreated' = [i \in Items |-> Back(sentCreated[i])]
           /\ late' = [i \in Items |-> {Back(c) : c \in late[i]}]
           /\ blocks' = {[memo |-> b.memo, created |-> Back(b.created), n |-> b.n] : b \in blocks}
        /\ UNCHANGED <<st, defin, doubt, msg, reply, funds, faults, upgrades, retakes, searched, tripped>>

\* the window path is taken instead of a call once now > created + W - M (Exchange.mo 318, 396)
InWindowPath(i) == now + M > created[i] + W

\* the items that are looked for in the blocks before they are sent again: in doubt (G1), and, from version 4.2,
\* every item whose earlier attempt left it "unknown"
NeedSearch(i) == SearchFirst /\ (doubt[i] \/ (SearchUnknown /\ st[i] = "unknown"))

Send(i) ==
    /\ st[i] \in {"queued", "unknown"} /\ msg[i] = "none" /\ ~InWindowPath(i)
    /\ ~NeedSearch(i) \/ searched[i]                    \* only after the blocks proved it absent
    /\ searched' = [searched EXCEPT ![i] = FALSE]
    /\ st' = [st EXCEPT ![i] = "sending"]
    /\ msg' = [msg EXCEPT ![i] = "inflight"]
    /\ sentAt' = [sentAt EXCEPT ![i] = now]
    /\ sentCreated' = [sentCreated EXCEPT ![i] = created[i]]
    /\ UNCHANGED <<now, late, created, defin, doubt, reply, blocks, funds, faults, upgrades, retakes, tripped>>

\* what an honest ICRC ledger does with the arguments (memo i, created c) at time `now`, in the ledger's
\* order: TooOld is checked before the duplicate search (version 2; version 1 had them the other way round,
\* which differs only for a request older than the window, and the exchange never sends one)
Normal(i, c) ==
    IF now > c + W THEN "tooold"
    ELSE IF Dedup /\ \E b \in blocks : b.memo = i /\ b.created = c THEN "dup"   \* identical request inside the window
    ELSE IF IsPull(i) /\ ~funds[i] THEN "insuf"
    ELSE "apply"

Execute(i, c, r, doApply) ==
    /\ blocks' = IF doApply THEN blocks \cup {[memo |-> i, created |-> c, n |-> Cardinality(blocks)]} ELSE blocks
    /\ reply' = [reply EXCEPT ![i] = r]

Ledger(i) ==
    /\ msg[i] = "inflight" /\ now <= sentAt[i] + T
    /\ LET n == Normal(i, sentCreated[i]) IN
       \/ /\ faults' = faults
          /\ Execute(i, sentCreated[i], CASE n = "apply" -> "ok" [] n = "dup" -> "dup" [] OTHER -> n, n = "apply")
       \/ /\ faults < MaxFaults /\ faults' = faults + 1
          /\ \E f \in {"rejectBefore", "applyThenReject", "applyThenBusy", "okNoApply", "dupLie", "generic", "applyThenFalseInsuf"} :
                Execute(i, sentCreated[i], CASE f \in {"rejectBefore", "applyThenReject"} -> "x"
                             [] f = "applyThenBusy" -> "busy"
                             [] f = "okNoApply" -> "okBogus"
                             [] f = "dupLie" -> "dupBogus"
                             [] f = "generic" -> "generic"
                             [] OTHER -> "insuf",
                        f \in {"applyThenReject", "applyThenBusy", "applyThenFalseInsuf"} /\ n = "apply")
    /\ msg' = [msg EXCEPT ![i] = "replied"]
    /\ UNCHANGED <<now, st, created, defin, doubt, late, sentAt, sentCreated, funds, upgrades, retakes, searched, tripped>>

\* LateApply only: a call the exchange saw time out is executed after all; nobody sees its reply
LateExec(i, c) ==
    /\ c \in late[i]
    /\ late' = [late EXCEPT ![i] = @ \ {c}]
    /\ blocks' = IF Normal(i, c) = "apply" THEN blocks \cup {[memo |-> i, created |-> c, n |-> Cardinality(blocks)]} ELSE blocks
    /\ UNCHANGED <<now, st, created, defin, doubt, msg, sentAt, sentCreated, reply, funds, faults, upgrades, retakes, searched, tripped>>

Timeout(i) ==
    /\ msg[i] = "inflight" /\ now >= sentAt[i] + T
    /\ reply' = [reply EXCEPT ![i] = "x"]
    /\ msg' = [msg EXCEPT ![i] = "timedout"]
    /\ UNCHANGED <<now, late, st, created, defin, doubt, sentAt, sentCreated, blocks, funds, faults, upgrades, retakes, searched, tripped>>

\* a block read (verifyBlock, findByMemo): the truth, or "unknown" when the ledger leaves a block out
ReadFound(i) == HasBlock(i)

Credit(i) == IF IsPull(i) THEN "credited" ELSE "paid"

\* the outcome once a repeated refusal e is believed and the blocks show no transfer (pull: failed; leg: by e)
Absent(i, e) == IF IsPull(i) THEN [s |-> "failed", recreate |-> FALSE]
                ELSE IF e = "tooold" THEN [s |-> "queued", recreate |-> TRUE]
                ELSE [s |-> "claim", recreate |-> FALSE]

Set(i, s, rec, d, db) ==
    /\ st' = [st EXCEPT ![i] = s]
    /\ created' = IF rec THEN [created EXCEPT ![i] = now] ELSE created
    /\ defin' = [defin EXCEPT ![i] = IF rec THEN "none" ELSE d]
    /\ doubt' = [doubt EXCEPT ![i] = db]

\* ok = TRUE: every block read this continuation makes answers; ok = FALSE: a read leaves the block out
\* (unknown), or the continuation traps
Reply(i, ok) ==
    /\ msg[i] \in {"replied", "timedout"}
    /\ LET wasTimeout == msg[i] = "timedout" IN
       /\ msg' = [msg EXCEPT ![i] = "none"]
       /\ late' = IF wasTimeout /\ LateApply THEN [late EXCEPT ![i] = @ \cup {sentCreated[i]}] ELSE late
       /\ \/ \* the continuation traps (ML-21): its changes are lost. Without the outer finally the item stays
             \* "sending"; with it, the cleanup sets the item "unknown" and sets doubt (the reply it saw is lost)
             /\ ~ok /\ Traps /\ faults < MaxFaults /\ faults' = faults + 1
             /\ st' = IF TrapFinally THEN [st EXCEPT ![i] = "unknown"] ELSE st
             /\ doubt' = IF TrapFinally THEN [doubt EXCEPT ![i] = TRUE] ELSE doubt
             /\ UNCHANGED <<created, defin>>
          \/ /\ faults' = faults
             /\ LET r == reply[i] IN
                CASE r = "x" -> Set(i, "unknown", FALSE, defin[i], TRUE)
                  [] r \in {"ok", "dup"} ->                  \* verifyBlock on the block the ledger named
                        IF ok THEN Set(i, IF ReadFound(i) THEN Credit(i) ELSE "unknown", FALSE, defin[i], doubt[i])
                        ELSE Set(i, "unknown", FALSE, defin[i], doubt[i])      \* the block read left it out
                  [] r \in {"okBogus", "dupBogus"} -> Set(i, "unknown", FALSE, defin[i], doubt[i])  \* no such block: mismatch
                  [] r = "busy" -> Set(i, "unknown", FALSE, defin[i], doubt[i])
                  [] r = "tooold" /\ IsPull(i) -> Set(i, "unknown", FALSE, "tooold", doubt[i])
                  [] OTHER ->                                \* a refusal that looks definitive
                        IF defin[i] # r THEN Set(i, "unknown", FALSE, r, doubt[i])
                        ELSE IF doubt[i] THEN Set(i, "unknown", FALSE, r, TRUE)   \* the window path decides
                        ELSE IF NoProofRule THEN Set(i, Absent(i, r).s, Absent(i, r).recreate, r, doubt[i])
                        ELSE IF ~ok THEN Set(i, "unknown", FALSE, r, doubt[i])            \* findByMemo: unknown
                        ELSE IF ReadFound(i) THEN Set(i, Credit(i), FALSE, r, doubt[i])
                        ELSE Set(i, Absent(i, r).s, Absent(i, r).recreate, r, doubt[i])
    /\ UNCHANGED <<now, sentAt, sentCreated, reply, blocks, funds, upgrades, retakes, searched, tripped>>

Window(i, ok) ==
    /\ st[i] \in {"queued", "unknown"} /\ msg[i] = "none" /\ InWindowPath(i)
    /\ IF ~ok THEN UNCHANGED <<st, created, defin, doubt>>       \* findByMemo: unknown
       ELSE IF ReadFound(i) THEN Set(i, Credit(i), FALSE, defin[i], doubt[i])
       ELSE IF IsPull(i) THEN Set(i, "failed", FALSE, defin[i], doubt[i])
       ELSE Set(i, "queued", TRUE, "none", FALSE)
    /\ UNCHANGED <<now, late, msg, sentAt, sentCreated, reply, blocks, funds, faults, upgrades, retakes, searched, tripped>>

\* G1: an item in doubt (and from version 4.2 every item "unknown"), before anything is sent again, is looked for in the blocks (findByMemo, the proven range
\* kept): found, it is settled; proven absent, it may be sent; a read that leaves a block out proves nothing
Search(i, ok) ==
    /\ NeedSearch(i) /\ ~searched[i]
    /\ st[i] \in {"queued", "unknown"} /\ msg[i] = "none" /\ ~InWindowPath(i)
    /\ IF ~ok THEN UNCHANGED <<st, created, defin, doubt, searched>>
       ELSE IF ReadFound(i) THEN Set(i, Credit(i), FALSE, defin[i], doubt[i]) /\ UNCHANGED searched
       ELSE searched' = [searched EXCEPT ![i] = TRUE] /\ UNCHANGED <<st, created, defin, doubt>>
    /\ UNCHANGED <<now, late, msg, sentAt, sentCreated, reply, blocks, funds, faults, upgrades, retakes, tripped>>

\* G1: the watch on a second block for one memo trips the token's breaker. Each request executes at most once, so a
\* second block can only come from a repeat sent while an earlier request was still undelivered (LateApply)
Watch ==
    /\ ~tripped /\ \E i \in Items : Cardinality(Applied(i)) >= 2
    /\ tripped' = TRUE
    /\ UNCHANGED <<now, st, created, defin, doubt, msg, late, sentAt, sentCreated, reply, blocks, funds, faults, upgrades, retakes, searched>>

\* stop waits for every outstanding call (the IC's stopping state); recover() marks "sending" unknown
Upgrade ==
    /\ upgrades < MaxUpgrades /\ ~Outstanding
    /\ upgrades' = upgrades + 1
    /\ st' = [i \in Items |-> IF st[i] = "sending" THEN "unknown" ELSE st[i]]
    /\ UNCHANGED <<now, late, created, defin, doubt, msg, sentAt, sentCreated, reply, blocks, funds, faults, retakes, searched, tripped>>

\* a claim taken again: new arguments, the refusal forgotten (Exchange.mo 2318)
Retake(i) ==
    /\ ~IsPull(i) /\ st[i] = "claim" /\ retakes < MaxRetakes
    /\ retakes' = retakes + 1
    /\ st' = [st EXCEPT ![i] = "queued"]
    /\ created' = [created EXCEPT ![i] = now]
    /\ defin' = [defin EXCEPT ![i] = "none"]
    /\ UNCHANGED <<now, late, doubt, msg, sentAt, sentCreated, reply, blocks, funds, faults, upgrades, searched, tripped>>

\* the payer changes its allowance or balance between attempts
Funds(p) ==
    /\ faults < MaxFaults /\ faults' = faults + 1
    /\ funds' = [funds EXCEPT ![p] = ~funds[p]]
    /\ UNCHANGED <<now, late, st, created, defin, doubt, msg, sentAt, sentCreated, reply, blocks, upgrades, retakes, searched, tripped>>

\* every step but the clock's; JournalTrace.tla drives the clock from a recorded trace instead
Step ==
    \/ Upgrade \/ Watch
    \/ \E i \in Items : Send(i) \/ Ledger(i) \/ Timeout(i) \/ Retake(i)
                         \/ (\E ok \in BOOLEAN : Reply(i, ok) \/ Window(i, ok) \/ Search(i, ok)) \/ \E c \in late[i] : LateExec(i, c)
    \/ \E p \in Pulls : Funds(p)

Next == Tick \/ Step

\* weak fairness on Ledger, Reply and Window as a whole would let a read leave the block out for ever;
\* strong fairness on each item rules that behaviour out
Fairness == /\ WF_vars(Tick)
            /\ \A i \in Items : /\ SF_vars(Send(i)) /\ SF_vars(Ledger(i)) /\ WF_vars(Timeout(i))
                               /\ SF_vars(Reply(i, TRUE)) /\ SF_vars(Window(i, TRUE)) /\ SF_vars(Search(i, TRUE))
            /\ WF_vars(Watch)

Spec == Init /\ [][Next]_vars
LiveSpec == Spec /\ Fairness

\* ── properties ──
TypeOK == /\ st \in [Items -> {"queued", "sending", "unknown", "credited", "failed", "paid", "claim"}]
          /\ msg \in [Items -> {"none", "inflight", "replied", "timedout"}]
\* no memo is ever applied twice on the ledger: no double pull, no double payout
NoDouble == \A i \in Items : Cardinality(Applied(i)) <= 1
\* a failed pull moved no money; a claim leg paid nothing (taking it again cannot pay twice)
FailedMovedNothing == \A p \in Pulls : st[p] = "failed" => ~HasBlock(p)
ClaimPaidNothing == \A l \in Legs : st[l] = "claim" => ~HasBlock(l)
\* what the exchange books is on the ledger
CreditedIsReal == \A i \in Items : st[i] \in {"credited", "paid"} => HasBlock(i)
Safety == NoDouble /\ FailedMovedNothing /\ ClaimPaidNothing /\ CreditedIsReal

\* G1, with no deduplication and no bound on a late request: a second block for one memo trips the breaker
DoubleDetected == \A i \in Items : [](Cardinality(Applied(i)) >= 2 => <>tripped)

\* every pull ends credited or failed, every leg paid or a claim its owner can take
EveryItemEnds == \A i \in Items : <>Done(i)
=============================================================================
