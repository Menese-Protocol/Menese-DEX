/// TickMath.mo: tick <-> sqrt price (Q64.96), Uniswap v3-core TickMath, same algorithm and constants.
/// Starting point: Menese-CLMM TickMath (constants). The inverse is v3-core's log2 method, so the
/// result is exactly v3-core's, including its revert cases. Checked on every tick against v3-core in the differential tests.

import Nat32 "mo:core/Nat32";
import Int "mo:core/Int";
import U "U256";

module {

  public let MIN_TICK : Int = -887272;
  public let MAX_TICK : Int = 887272;
  public let MIN_SQRT_RATIO : Nat = 4_295_128_739;
  public let MAX_SQRT_RATIO : Nat = 1_461_446_703_485_210_103_287_273_052_203_988_822_378_723_970_342;

  let Q128 = U.Q128;

  let MAGS : [Nat] = [
    0xfffcb933bd6fad37aa2d162d1a594001,
    0xfff97272373d413259a46990580e213a,
    0xfff2e50f5f656932ef12357cf3c7fdcc,
    0xffe5caca7e10e4e61c3624eaa0941cd0,
    0xffcb9843d60f6159c9db58835c926644,
    0xff973b41fa98c081472e6896dfb254c0,
    0xff2ea16466c96a3843ec78b326b52861,
    0xfe5dee046a99a2a811c461f1969c3053,
    0xfcbe86c7900a88aedcffc83b479aa3a4,
    0xf987a7253ac413176f2b074cf7815e54,
    0xf3392b0822b70005940c7a398e4b70f3,
    0xe7159475a2c29b7443b29c7fa6e889d9,
    0xd097f3bdfd2022b8845ad8f792aa5825,
    0xa9f746462d870fdf8a65dc1f90e061e5,
    0x70d869a156d2a1b890bb3df62baf32f7,
    0x31be135f97d08fd981231505542fcfa6,
    0x9aa508b5b7a84e1c677de54f3e99bc9,
    0x5d6af8dedb81196699c329225ee604,
    0x2216e584f5fa1ea926041bedfe98,
    0x48a170391f7dc42444e8fa2,
  ];

  /// getSqrtRatioAtTick; null where v3-core reverts ('T').
  public func getSqrtRatioAtTick(tick : Int) : ?Nat {
    let absTick : Nat = Int.abs(tick);
    if (absTick > 887272) return null;
    let a : Nat32 = Nat32.fromNat(absTick);
    var ratio : Nat = if (a & 1 != 0) MAGS[0] else Q128;
    var bit : Nat32 = 2;
    var i = 1;
    while (i < 20) {
      if (a & bit != 0) { ratio := (ratio * MAGS[i]) / Q128 };
      bit <<= 1;
      i += 1;
    };
    if (tick > 0) { ratio := U.MAX_U256 / ratio };
    ?((ratio / U.TWO_32) + (if (ratio % U.TWO_32 == 0) 0 else 1));
  };

  /// getSqrtRatioAtTick for a tick already known to be in range.
  public func sqrtAt(tick : Int) : Nat {
    switch (getSqrtRatioAtTick(tick)) {
      case (?v) v;
      case null { assert false; 0 }
    };
  };

  func msb(x : Nat) : Nat {
    var r = x;
    var m : Nat = 0;
    for ((sh, pow) in [(128, U.TWO_128), (64, 18_446_744_073_709_551_616), (32, 4_294_967_296), (16, 65_536), (8, 256), (4, 16), (2, 4)].values()) {
      if (r >= pow) { m += sh; r /= pow };
    };
    if (r > 1) { m += 1 };
    m;
  };

  /// getTickAtSqrtRatio; null where v3-core reverts ('R', or 'T' from its final check).
  public func getTickAtSqrtRatio(sqrtPriceX96 : Nat) : ?Int {
    if (sqrtPriceX96 < MIN_SQRT_RATIO or sqrtPriceX96 >= MAX_SQRT_RATIO) return null;
    let ratio : Nat = sqrtPriceX96 * U.TWO_32;
    let m = msb(ratio);
    var r : Nat = if (m >= 128) { ratio / (2 ** (m - 127 : Nat)) } else { ratio * (2 ** (127 - m : Nat)) };
    var log2 : Int = (m - 128 : Int) * 18_446_744_073_709_551_616;
    var b : Nat = 63;
    while (b >= 50) {
      r := (r * r) / (2 ** 127);
      let f : Nat = r / Q128;
      if (f == 1) { log2 += 2 ** b; r /= 2 };
      b -= 1;
    };
    let logSqrt10001 : Int = log2 * 255_738_958_999_603_826_347_141;
    let tickLow = U.floorDiv(logSqrt10001 - 3_402_992_956_809_132_418_596_140_100_660_247_210, Q128);
    let tickHi = U.floorDiv(logSqrt10001 + 291_339_464_771_989_622_907_027_621_153_398_088_495, Q128);
    if (tickLow == tickHi) return ?tickLow;
    switch (getSqrtRatioAtTick(tickHi)) {
      case null null;
      case (?p) { if (p <= sqrtPriceX96) ?tickHi else ?tickLow };
    };
  };
};
