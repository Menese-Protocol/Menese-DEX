// TickMath.mo — Tick ↔ SqrtPriceX96 conversion
// Port of Uniswap V3 TickMath.sol to Motoko
// Uses Q64.96 fixed-point (sqrtPriceX96 = sqrt(price) * 2^96)
// Motoko's arbitrary-precision Nat eliminates all overflow concerns.

import Int "mo:core/Int";
import Nat "mo:core/Nat";
import Debug "mo:core/Debug";

module {

  // ========================================
  // CONSTANTS
  // ========================================

  /// 2^96 — the Q96 scaling factor
  public let Q96 : Nat = 79_228_162_514_264_337_593_543_950_336;

  /// 2^128 — used internally by the lookup table
  let Q128 : Nat = 340_282_366_920_938_463_463_374_607_431_768_211_456;

  /// Minimum usable tick
  public let MIN_TICK : Int = -887272;

  /// Maximum usable tick
  public let MAX_TICK : Int = 887272;

  /// Minimum sqrt ratio (getSqrtRatioAtTick(MIN_TICK))
  public let MIN_SQRT_RATIO : Nat = 4_295_128_739;

  /// Maximum sqrt ratio (getSqrtRatioAtTick(MAX_TICK))
  public let MAX_SQRT_RATIO : Nat = 1_461_446_703_485_210_103_287_273_052_203_988_822_378_723_970_342;

  // ========================================
  // LOOKUP TABLE — 20 pre-computed constants
  // Each = floor(2^128 / sqrt(1.0001^(2^i)))
  // From Uniswap V3 TickMath.sol getSqrtRatioAtTick()
  // ========================================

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

  // ========================================
  // tickToSqrtPriceX96
  // ========================================

  /// Convert a tick index to its corresponding sqrtPriceX96.
  /// Uses Uniswap V3's bit-decomposition with pre-computed constants.
  /// Always exactly 20 conditional multiplications — O(1).
  public func tickToSqrtPriceX96(tick : Int) : Nat {
    let absTick : Nat = Int.abs(tick);
    assert(absTick <= 887272);

    // Start with ratio = Q128 (represents 1.0 in Q128 format)
    var ratio : Nat = Q128;

    // For each bit set in absTick, multiply by the corresponding magic constant
    // and right-shift by 128 (divide by Q128) to stay in Q128 format.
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

    // If tick > 0, invert: ratio = Q128 * Q128 / ratio
    // The magic constants above are reciprocals (for negative ticks).
    // Positive ticks need inversion.
    if (tick > 0) {
      ratio := (Q128 * Q128) / ratio;
    };

    // Convert from Q128 to Q96: divide by 2^32
    ratio / 4_294_967_296
  };

  // ========================================
  // sqrtPriceX96ToTick
  // ========================================

  /// Convert a sqrtPriceX96 to its corresponding tick index.
  /// Uses binary search over the tick range.
  /// O(21 iterations) — each calls tickToSqrtPriceX96.
  /// Returns the largest tick where tickToSqrtPriceX96(tick) <= sqrtPriceX96.
  public func sqrtPriceX96ToTick(sqrtPriceX96 : Nat) : Int {
    assert(sqrtPriceX96 >= MIN_SQRT_RATIO and sqrtPriceX96 < MAX_SQRT_RATIO);

    var lo : Int = MIN_TICK;
    var hi : Int = MAX_TICK;

    while (lo < hi) {
      // Ceiling midpoint to avoid infinite loop when lo + 1 == hi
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

  // ========================================
  // HELPERS
  // ========================================

  /// Snap a tick to the nearest valid tick for a given tick spacing.
  /// Rounds DOWN (toward negative infinity).
  public func snapToSpacing(tick : Int, tickSpacing : Int) : Int {
    if (tick >= 0) {
      tick - (tick % tickSpacing)
    } else {
      // For negative ticks: snap toward more negative
      let rem = Int.abs(tick) % Int.abs(tickSpacing);
      if (rem == 0) { tick } else { tick - (Int.abs(tickSpacing) - rem) }
    };
  };

  /// Check if a tick is valid for a given spacing.
  public func isValidTick(tick : Int, tickSpacing : Int) : Bool {
    tick >= MIN_TICK and tick <= MAX_TICK and (tick % tickSpacing == 0)
  };

  /// Get the tick spacing for a fee tier (in pips, where 3000 = 0.3%).
  public func getTickSpacing(feePips : Nat) : Int {
    if (feePips == 500) { 10 }         // 0.05%
    else if (feePips == 3000) { 60 }   // 0.3%
    else if (feePips == 10000) { 200 } // 1.0%
    else { Debug.print("Unknown fee tier"); 60 }
  };
};
