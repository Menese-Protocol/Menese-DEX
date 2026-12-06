/// The fees of the heavy reads sold to other canisters through paidRead: twice the worst
/// cost measured for each read on a loaded state, in cycles, rounded up to 0.1 B. Changing one is an upgrade, as
/// the instruction budgets are.
module {
  public let BEST_ROUTE : Nat = 3_900_000_000;
  public let QUOTE : Nat = 1_000_000_000;
  public let STATE_TEXT_PAGE : Nat = 400_000_000;
  public let LIST_POOLS_PAGE : Nat = 100_000_000;
  public let ROUTE_CANDIDATES : Nat = 100_000_000;
  public let LAUNCH_QUOTE_BUY : Nat = 100_000_000;
  public let LIST_MY_STANDING : Nat = 100_000_000;
  public let MY_POSITIONS : Nat = 100_000_000;
  public let BOOKS_PAGE : Nat = 100_000_000;
  public let POOL_TICKS_PAGE : Nat = 100_000_000;
  public let STANDING_METERS : Nat = 100_000_000;
  public let MY_CLAIMS_PAGE : Nat = 100_000_000;
  public let SWAPS_PAGE : Nat = 100_000_000;
  public let CANDLES_PAGE : Nat = 100_000_000;
};
