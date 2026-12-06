/// An archive of the exchange's swap log. The exchange creates it, is its only controller, and
/// is the only caller of `append`; it moves its oldest whole pages of rows here once its own log passes the size the
/// DAO set (`historyArchiveBytes`). Rows keep their pool and their per-pool `seq`, so a page reads the same here as
/// it did in the exchange. Each append carries the cycles for its storage. The module is fixed at creation, as the
/// archives of the ICP and ICRC ledgers are.
import H "History";
import Prim "mo:⛔";
import Cycles "mo:core/Cycles";
import Nat "mo:core/Nat";

persistent actor class HistoryArchive(init : { exchange : Principal; first : Nat }) {
  let log : H.Log = H.newLog(init.first);

  /// Copy whole pages of rows, starting at row `first` (the archive's top). The same call again, after an answer
  /// that was lost, changes nothing and returns the same top.
  public shared ({ caller }) func append(first : Nat, pages : [Blob]) : async Nat {
    if (caller != init.exchange) Prim.trap("only the exchange appends");
    ignore Cycles.accept<system>(Cycles.available());
    if (first >= init.first and first + pages.size() * H.PER_PAGE <= log.top) return log.top;
    H.copyIn(log, first, pages);
    log.top;
  };

  /// Up to `take` (at most 1,000) of a pool's swap rows after `afterSeq` that this archive holds, in seq order. The
  /// rows after the last one returned are in the next archive or in the exchange: ask the exchange's swapsPage with
  /// that row's seq.
  public query func swapsPage(pool : Nat, afterSeq : ?Nat, take : Nat) : async [H.StepView] {
    let from = switch afterSeq { case (?s) s + 1; case null 0 };
    H.stepsFrom(log, pool, from, Nat.min(take, 1_000));
  };

  public query func info() : async { exchange : Principal; first : Nat; top : Nat; bytes : Nat; cycles : Nat } {
    { exchange = init.exchange; first = init.first; top = log.top; bytes = H.regionBytes(log); cycles = Cycles.balance() };
  };
};
