/// U256.mo: fixed-width integer semantics used by Uniswap v3-core, on Motoko's exact Nat.
///
/// v3-core runs on 256-bit EVM words. Where its code relies on checked arithmetic (revert) these
/// functions return null; where it relies on unchecked wrap-around they reduce modulo 2^bits explicitly.
/// Every function here is checked byte for byte against v3-core's Solidity in the differential tests (oracle/).

import Int "mo:core/Int";

module {

  public let TWO_32 : Nat = 4_294_967_296;
  public let Q96 : Nat = 79_228_162_514_264_337_593_543_950_336;
  public let Q128 : Nat = 340_282_366_920_938_463_463_374_607_431_768_211_456;
  public let TWO_128 : Nat = 340282366920938463463374607431768211456;
  public let TWO_160 : Nat = 1_461_501_637_330_902_918_203_684_832_716_283_019_655_932_542_976;
  public let TWO_255 : Nat = 57_896_044_618_658_097_711_785_492_504_343_953_926_634_992_332_820_282_019_728_792_003_956_564_819_968;
  public let TWO_256 : Nat = 115_792_089_237_316_195_423_570_985_008_687_907_853_269_984_665_640_564_039_457_584_007_913_129_639_936;
  public let MAX_U128 : Nat = 340282366920938463463374607431768211455;
  public let MAX_U160 : Nat = 1461501637330902918203684832716283019655932542975;
  public let MAX_U256 : Nat = 115792089237316195423570985008687907853269984665640564039457584007913129639935;

  /// FullMath.mulDiv: floor(a*b/d); reverts when d == 0 or the result needs more than 256 bits.
  public func mulDiv(a : Nat, b : Nat, d : Nat) : ?Nat {
    if (d == 0) return null;
    let r = (a * b) / d;
    if (r > MAX_U256) null else ?r;
  };

  /// FullMath.mulDivRoundingUp: mulDiv, plus one when there is a remainder (reverts if that overflows).
  public func mulDivRoundingUp(a : Nat, b : Nat, d : Nat) : ?Nat {
    switch (mulDiv(a, b, d)) {
      case null null;
      case (?r) {
        if ((a * b) % d > 0) {
          if (r >= MAX_U256) null else ?(r + 1);
        } else ?r;
      };
    };
  };

  /// UnsafeMath.divRoundingUp: EVM semantics, division by zero gives 0 and never reverts.
  public func divRoundingUp(x : Nat, y : Nat) : Nat {
    if (y == 0) return 0;
    x / y + (if (x % y > 0) 1 else 0);
  };

  /// LowGasSafeMath.add on uint256.
  public func checkedAdd(x : Nat, y : Nat) : ?Nat {
    let z = x + y;
    if (z > MAX_U256) null else ?z;
  };

  /// SafeCast.toUint160.
  public func toU160(y : Nat) : ?Nat { if (y > MAX_U160) null else ?y };

  /// SafeCast.toInt256 of a uint256.
  public func toI256(y : Nat) : ?Int { if (y >= TWO_255) null else ?y };

  /// Unchecked uint256 arithmetic.
  public func wrap256(x : Int) : Nat { mod(x, TWO_256) };
  public func wrap160(x : Nat) : Nat { x % TWO_160 };
  public func wrap128(x : Int) : Nat { mod(x, TWO_128) };

  /// Euclidean remainder (always in [0, m)).
  public func mod(x : Int, m : Nat) : Nat {
    let r = x % m;
    if (r < 0) { Int.abs(r + m) } else { Int.abs(r) };
  };

  /// Floor division by a positive divisor (Solidity's arithmetic right shift on int256).
  public func floorDiv(x : Int, d : Nat) : Int {
    if (x >= 0) { x / d } else { -((-x + d - 1) / d) };
  };

  /// uint256(x) for an int256 x (two's complement).
  public func fromI256(x : Int) : Nat { mod(x, TWO_256) };

  /// int256(x) for a uint256 x (two's complement).
  public func toSigned256(x : Nat) : Int { if (x >= TWO_255) { x - TWO_256 } else { x } };

  /// uint256(-x) for an int256 x, as Solidity 0.7 computes it (int256 min negates to itself).
  public func negToU256(x : Int) : Nat { fromI256(-x) };

};
