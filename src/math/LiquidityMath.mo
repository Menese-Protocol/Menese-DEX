/// LiquidityMath.mo: v3-core LiquidityMath.addDelta (uint128 + int128 with 'LS' / 'LA' reverts).
import Int "mo:core/Int";
import U "U256";

module {
  public func addDelta(x : Nat, y : Int) : ?Nat {
    if (y < 0) {
      // uint128(-y) with Solidity 0.7 wrap (int128 min negates to itself), unchecked subtraction.
      let ny = U.wrap128(-y);
      let z = U.wrap128(x - ny);
      if (z < x) ?z else null;
    } else {
      let z = U.wrap128(x + Int.abs(y));
      if (z >= x) ?z else null;
    };
  };
};
