/// Bounds.mo: the range of every caller-sized number, checked as the first statement of each public method
/// Candid's nat and int are unbounded, so without these checks the
/// cost of a call is set by the length of a number the caller chose. A Nat or Int comparison in the Motoko
/// runtime compares the numbers' lengths before any digit (libtommath mp_cmp), so refusing a 60,000-byte
/// number costs about the same as refusing a small one. Nothing here changes state.

import T "../math/TickMath";

module {

  /// Token amounts, liquidity, fees and sizes: at most 2^256 - 1. ICRC ledgers hold amounts as u64, or as U256
  /// with the u256-tokens feature, and the v3 math is defined on 256-bit values.
  public let MAX_AMOUNT : Nat = 115_792_089_237_316_195_423_570_985_008_687_907_853_269_984_665_640_564_039_457_584_007_913_129_639_935;
  /// Ids (pool, row, position, launch, leg): below 2^64.
  public let ID_LIMIT : Nat = 18_446_744_073_709_551_616;
  /// deadlineSec: at most one day.
  public let MAX_DEADLINE_SEC : Nat = 86_400;

  public let AMOUNT_MSG = "amount too large";
  public let ID_MSG = "id too large";
  public let TICK_MSG = "tick out of range";
  public let PRICE_MSG = "sqrt price out of range";
  public let DEADLINE_MSG = "deadline too long";

  public func amount(n : Nat) : Bool { n <= MAX_AMOUNT };
  public func optAmount(n : ?Nat) : Bool { switch n {
    case (?x) x <= MAX_AMOUNT;
    case null true;
  } };
  public func amounts(v : [Nat]) : Bool { for (x in v.vals()) { if (x > MAX_AMOUNT) return false }; true };
  public func id(n : Nat) : Bool { n < ID_LIMIT };
  public func optId(n : ?Nat) : Bool { switch n {
    case (?x) x < ID_LIMIT;
    case null true;
  } };
  public func ids(v : [Nat]) : Bool { for (x in v.vals()) { if (x >= ID_LIMIT) return false }; true };
  /// A tick: within -887,272 .. 887,272 (v3-core TickMath).
  public func tick(t : Int) : Bool { t >= T.MIN_TICK and t <= T.MAX_TICK };
  /// A sqrt price (Q64.96): within MIN_SQRT_RATIO .. MAX_SQRT_RATIO. The pool math then answers as v3-core does
  /// at the edges (a limit must lie strictly inside for the direction; a pool price must be below the maximum).
  public func sqrtPrice(p : Nat) : Bool { p >= T.MIN_SQRT_RATIO and p <= T.MAX_SQRT_RATIO };
  public func optSqrtPrice(p : ?Nat) : Bool { switch p {
    case (?x) sqrtPrice(x);
    case null true;
  } };
  public func deadline(d : ?Nat) : Bool { switch d {
    case (?x) x <= MAX_DEADLINE_SEC;
    case null true;
  } };

  /// The first refusal for a list of checks, as the method's error text: null when every check holds.
  public func first(checks : [(Bool, Text)]) : ?Text {
    for ((ok, why) in checks.vals()) { if (not ok) return ?why };
    null;
  };
};
