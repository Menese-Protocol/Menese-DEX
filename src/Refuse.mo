/// Refusal codes (docs/DESIGN.md §2, "Replies"). Every `#err` text of an update method starts with one of these codes
/// and ": "; the same code is the `#refused` outcome of a refused row. An `#err` reply means no token moved and
/// nothing is owed (checked by test/py/err_before_write.py).
import Text "mo:core/Text";

module {
  public type RefuseCode = {
    #paused; // trading, deposits or launches are paused
    #breaker; // a token's, pool's or launch's breaker is on, or the pool is stopped
    #notListed; // the token is not listed, or delisted
    #belowFee; // an amount at or below the ledger fee
    #notFound; // no such row, position, pool, launch, claim, order or share
    #notOwner; // it belongs to someone else, or needs a role the caller does not have
    #locked; // a launch lock or an owner lock holds it
    #busy; // a ledger is busy or another step is under way: the same call may succeed when retried
    #deadline; // the deadline passed, or the order or round ended
    #slippage; // the output is below the caller's minimum, or the price moved past its limit
    #payment; // the payment did not arrive, or the allowance or balance is short
    #limit; // a count, size or cap is reached
    #inProgress; // the first call with this opId is still running
    #invalid; // an argument is malformed or out of its bounds, or does not fit the current state
  };

  /// The code's text, as it starts an `#err` reply.
  public func text(c : RefuseCode) : Text {
    switch c {
      case (#paused) "E_PAUSED";
      case (#breaker) "E_BREAKER";
      case (#notListed) "E_NOT_LISTED";
      case (#belowFee) "E_BELOW_FEE";
      case (#notFound) "E_NOT_FOUND";
      case (#notOwner) "E_NOT_OWNER";
      case (#locked) "E_LOCKED";
      case (#busy) "E_BUSY";
      case (#deadline) "E_DEADLINE";
      case (#slippage) "E_SLIPPAGE";
      case (#payment) "E_PAYMENT";
      case (#limit) "E_LIMIT";
      case (#inProgress) "E_IN_PROGRESS";
      case (#invalid) "E_INVALID";
    };
  };

  let ALL : [RefuseCode] = [#paused, #breaker, #notListed, #belowFee, #notFound, #notOwner, #locked, #busy, #deadline, #slippage, #payment, #limit, #inProgress, #invalid];

  /// The code's place in the list above (stored with a compacted row's outcome), and back.
  public func toNat(c : RefuseCode) : Nat {
    var i = 0;
    for (x in ALL.values()) { if (x == c) return i; i += 1 };
    i;
  };
  public func fromNat(n : Nat) : RefuseCode { if (n < ALL.size()) ALL[n] else #invalid };

  /// The code a reply text already carries, if it starts with one.
  public func carried(t : Text) : ?RefuseCode {
    for (c in ALL.values()) { if (Text.startsWith(t, #text(text(c) # ": "))) return ?c };
    null;
  };

  /// The code of a refusal text, by the rules below, in order (the first that matches). Texts are the exchange's own;
  /// test/py/refuse_codes.py lists every literal refusal text of the source with its code.
  public func classify(t : Text) : RefuseCode {
    switch (carried(t)) {
      case (?c) return c;
      case null {};
    };
    let l = Text.toLower(t);
    func has(s : Text) : Bool { Text.contains(l, #text s) };
    if (has("opid") and has("running")) return #inProgress;
    if (has("paused")) return #paused;
    if (has("breaker") or has("stopped") or has("audit")) return #breaker;
    if (has("not listed") or has("delisted")) return #notListed;
    if (has("ledger fee") or has("below the fee")) return #belowFee;
    if (has("not your") or has("only the") or has("only a ") or has("sign in") or has("not governance")) return #notOwner;
    if (has("locked") or has("lock is final") or has("can only be extended")) return #locked;
    if (has("busy") or has("try again") or has("being built") or has("being updated") or has("still arriving")) return #busy;
    if (has("deadline") or has("expired") or has("has ended") or has("expires")) return #deadline;
    if (has("minimum") or has("slip") or has("price limit") or has("deviation")) return #slippage;
    if (has("payment did not arrive") or has("allowance") or has("balance on")) return #payment;
    if (has("too many") or has("reserve cap") or has(" full") or has("at most") or has("maxlaunchershare") or has("largest share")) return #limit;
    if (Text.startsWith(l, #text "no ") or has("not found") or has("this pool has no") or has("no share")) return #notFound;
    #invalid;
  };

  /// A reply text with its code in front (once).
  public func coded(t : Text) : Text {
    if (Text.startsWith(t, #text(LOW_CYCLES # ": "))) return t;
    if (Text.startsWith(t, #text(POOL_TOO_SMALL # ": "))) return t;
    switch (carried(t)) {
      case (?_) t;
      case null text(classify(t)) # ": " # t;
    };
  };

  /// The code of the low-cycles refusal: the exchange is under its cycles reserve and takes no new deposit or work.
  /// It is a reply code only, not a case of RefuseCode: the refusal comes before anything is written, so no row and no
  /// kept outcome ever carries it, and the kept outcomes' type stays as it is.
  public let LOW_CYCLES = "E_LOW_CYCLES";
  public func lowCycles(t : Text) : Text { LOW_CYCLES # ": " # t };

  /// The code of the refusal of a new pool whose first deposit is worth less than the least value (poolOpenMinUsd).
  /// A reply code only, as LOW_CYCLES is: given at entry, before anything is written. A row refused for it at its
  /// commit carries the text under #invalid.
  public let POOL_TOO_SMALL = "E_POOL_TOO_SMALL";
  public func poolTooSmall(t : Text) : Text { POOL_TOO_SMALL # ": " # t };
};
