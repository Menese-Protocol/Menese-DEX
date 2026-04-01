/// TickMath.mo — Tick ↔ √Price conversion using Q64.96 fixed-point
///
/// Ported from Uniswap V3 core (getSqrtRatioAtTick / getTickAtSqrtRatio).
/// Magic constants are sqrt(1.0001)^(2^i) in Q128 format — bit-exact with Uniswap V3.
///
/// Fixes applied (vs original):
///   - C3: tickToSqrtPriceX96 inversion uses (2^256-1)/ratio (Uniswap V3 exact)
///   - H3: getTickSpacing traps on unknown fee tier instead of silent fallback
///   - Added 100bp (1bps) fee tier
///   - Removed unused Debug import

import Int "mo:core/Int";
import Nat "mo:core/Nat";
import Runtime "mo:core/Runtime";

module {

  public let Q96 : Nat = 79_228_162_514_264_337_593_543_950_336;

  let Q128 : Nat = 340_282_366_920_938_463_463_374_607_431_768_211_456;

  /// 2^256 - 1 (for bit-exact inversion matching Uniswap V3)
  let MAX_UINT256 : Nat = 115_792_089_237_316_195_423_570_985_008_687_907_853_269_984_665_640_564_039_457_584_007_913_129_639_935;

  public let MIN_TICK : Int = -887272;
  public let MAX_TICK : Int = 887272;

  public let MIN_SQRT_RATIO : Nat = 4_295_128_739;
  public let MAX_SQRT_RATIO : Nat = 1_461_446_703_485_210_103_287_273_052_203_988_822_378_723_970_342;

  let MAG_0  : Nat = 0xfffcb933bd6fad37aa2d162d1a594001;
  let MAG_1  : Nat = 0xfff97272373d413259a46990580e213a;
  let MAG_2  : Nat = 0xfff2e50f5f656932ef12357cf3c7fdcc;
  let MAG_3  : Nat = 0xffe5caca7e10e4e61c3624eaa0941cd0;
  let MAG_4  : Nat = 0xffcb9843d60f6159c9db58835c926644;
  let MAG_5  : Nat = 0xff973b41fa98c081472e6896dfb254c0;
  let MAG_6  : Nat = 0xff2ea16466c96a3843ec78b326b52861;
  let MAG_7  : Nat = 0xfe5dee046a99a2a811c461f1969c3053;
  let MAG_8  : Nat = 0xfcbe86c7900a88aedcffc83b479aa3a4;
  let MAG_9  : Nat = 0xf987a7253ac413176f2b074cf7815e54;
  let MAG_10 : Nat = 0xf3392b0822b70005940c7a398e4b70f3;
  let MAG_11 : Nat = 0xe7159475a2c29b7443b29c7fa6e889d9;
  let MAG_12 : Nat = 0xd097f3bdfd2022b8845ad8f792aa5825;
  let MAG_13 : Nat = 0xa9f746462d870fdf8a65dc1f90e061e5;
  let MAG_14 : Nat = 0x70d869a156d2a1b890bb3df62baf32f7;
  let MAG_15 : Nat = 0x31be135f97d08fd981231505542fcfa6;
  let MAG_16 : Nat = 0x9aa508b5b7a84e1c677de54f3e99bc9;
  let MAG_17 : Nat = 0x5d6af8dedb81196699c329225ee604;
  let MAG_18 : Nat = 0x2216e584f5fa1ea926041bedfe98;
  let MAG_19 : Nat = 0x48a170391f7dc42444e8fa2;

  /// Convert tick → √price in Q64.96 format.
  /// FIX C3: Positive tick inversion uses (2^256 - 1) / ratio for Uniswap V3 bit-exactness.
  public func tickToSqrtPriceX96(tick : Int) : Nat {
    let absTick : Nat = Int.abs(tick);
    assert(absTick <= 887272);

    var ratio : Nat = Q128;

    if (absTick % 2 != 0)               { ratio := (ratio * MAG_0) / Q128 };
    if ((absTick / 2) % 2 != 0)         { ratio := (ratio * MAG_1) / Q128 };
    if ((absTick / 4) % 2 != 0)         { ratio := (ratio * MAG_2) / Q128 };
    if ((absTick / 8) % 2 != 0)         { ratio := (ratio * MAG_3) / Q128 };
    if ((absTick / 16) % 2 != 0)        { ratio := (ratio * MAG_4) / Q128 };
    if ((absTick / 32) % 2 != 0)        { ratio := (ratio * MAG_5) / Q128 };
    if ((absTick / 64) % 2 != 0)        { ratio := (ratio * MAG_6) / Q128 };
    if ((absTick / 128) % 2 != 0)       { ratio := (ratio * MAG_7) / Q128 };
    if ((absTick / 256) % 2 != 0)       { ratio := (ratio * MAG_8) / Q128 };
    if ((absTick / 512) % 2 != 0)       { ratio := (ratio * MAG_9) / Q128 };
    if ((absTick / 1024) % 2 != 0)      { ratio := (ratio * MAG_10) / Q128 };
    if ((absTick / 2048) % 2 != 0)      { ratio := (ratio * MAG_11) / Q128 };
    if ((absTick / 4096) % 2 != 0)      { ratio := (ratio * MAG_12) / Q128 };
    if ((absTick / 8192) % 2 != 0)      { ratio := (ratio * MAG_13) / Q128 };
    if ((absTick / 16384) % 2 != 0)     { ratio := (ratio * MAG_14) / Q128 };
    if ((absTick / 32768) % 2 != 0)     { ratio := (ratio * MAG_15) / Q128 };
    if ((absTick / 65536) % 2 != 0)     { ratio := (ratio * MAG_16) / Q128 };
    if ((absTick / 131072) % 2 != 0)    { ratio := (ratio * MAG_17) / Q128 };
    if ((absTick / 262144) % 2 != 0)    { ratio := (ratio * MAG_18) / Q128 };
    if ((absTick / 524288) % 2 != 0)    { ratio := (ratio * MAG_19) / Q128 };

    if (tick > 0) {
      ratio := MAX_UINT256 / ratio;
    };

    // Q128 → Q96 shift: round UP if remainder != 0 (matches Uniswap V3 Solidity exactly)
    let shifted = ratio / 4_294_967_296;
    if (ratio % 4_294_967_296 != 0) { shifted + 1 } else { shifted }
  };

  /// Convert √price → tick. Binary search — O(log n) but correct.
  public func sqrtPriceX96ToTick(sqrtPriceX96 : Nat) : Int {
    assert(sqrtPriceX96 >= MIN_SQRT_RATIO and sqrtPriceX96 < MAX_SQRT_RATIO);

    var lo : Int = MIN_TICK;
    var hi : Int = MAX_TICK;

    while (lo < hi) {
      let mid : Int = lo + (hi - lo + 1) / 2;
      let sqrtAtMid = tickToSqrtPriceX96(mid);
      if (sqrtAtMid <= sqrtPriceX96) {
        lo := mid;
      } else {
        hi := mid - 1;
      };
    };
    lo
  };

  public func snapToSpacing(tick : Int, tickSpacing : Int) : Int {
    if (tick >= 0) {
      tick - (tick % tickSpacing)
    } else {
      let rem = Int.abs(tick) % Int.abs(tickSpacing);
      if (rem == 0) { tick } else { tick - (Int.abs(tickSpacing) - rem) }
    };
  };

  public func isValidTick(tick : Int, tickSpacing : Int) : Bool {
    tick >= MIN_TICK and tick <= MAX_TICK and (tick % tickSpacing == 0)
  };

  /// FIX H3: Trap on unknown fee tier. Added 100bp tier.
  public func getTickSpacing(feePips : Nat) : Int {
    if (feePips == 100) { 1 }
    else if (feePips == 500) { 10 }
    else if (feePips == 3000) { 60 }
    else if (feePips == 10000) { 200 }
    else { Runtime.trap("TickMath: unsupported fee tier " # Nat.toText(feePips)) }
  };
};
