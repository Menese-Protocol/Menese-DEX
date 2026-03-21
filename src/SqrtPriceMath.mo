// SqrtPriceMath.mo — Token amount ↔ Liquidity calculations
// Port of Uniswap V3 SqrtPriceMath.sol to Motoko
// All values are Q64.96 fixed-point (sqrtPriceX96 = sqrt(price) * 2^96)
//
// PRECISION RULES:
// - Multiply before dividing (preserves precision)
// - Round UP for amountIn: (a + b - 1) / b
// - Round DOWN for amountOut: a / b
// - Guard all Nat subtractions: assert a >= b before a - b

import Nat "mo:core/Nat";
import Int "mo:core/Int";
import Debug "mo:core/Debug";

import TickMath "./TickMath";

module {

  let Q96 : Nat = TickMath.Q96;
  let Q128 : Nat = 340_282_366_920_938_463_463_374_607_431_768_211_456;

  // ========================================
  // SORT HELPER
  // ========================================

  func sortPrices(sqrtPriceAX96 : Nat, sqrtPriceBX96 : Nat) : (Nat, Nat) {
    if (sqrtPriceAX96 <= sqrtPriceBX96) {
      (sqrtPriceAX96, sqrtPriceBX96)
    } else {
      (sqrtPriceBX96, sqrtPriceAX96)
    };
  };

  // ========================================
  // CEILING DIVISION
  // ========================================

  /// Integer division that rounds up: ceil(a / b)
  public func divRoundUp(a : Nat, b : Nat) : Nat {
    assert(b > 0);
    (a + b - 1) / b
  };

  // ========================================
  // TOKEN AMOUNTS FROM LIQUIDITY
  // ========================================

  /// Get the amount of token0 for a given liquidity and price range.
  /// amount0 = L * Q96 * (sqrtB - sqrtA) / (sqrtA * sqrtB)
  /// This is the real-terms formula: L * (1/sqrtA - 1/sqrtB)
  public func getAmount0ForLiquidity(
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    liquidity : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);
    if (lower == 0 or upper == 0 or lower == upper) return 0;

    let diff = upper - lower;
    // L * Q96 * diff / (lower * upper)
    // Split to avoid unnecessarily large intermediates:
    // = L * diff / (lower * upper / Q96)
    // = L * diff * Q96 / (lower * upper)
    (liquidity * diff * Q96) / (lower * upper)
  };

  /// Same as above but rounds UP (for computing amountIn).
  public func getAmount0ForLiquidityRoundUp(
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    liquidity : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);
    if (lower == 0 or upper == 0 or lower == upper) return 0;

    let diff = upper - lower;
    let numerator = liquidity * diff * Q96;
    let denominator = lower * upper;
    divRoundUp(numerator, denominator)
  };

  /// Get the amount of token1 for a given liquidity and price range.
  /// amount1 = L * (sqrtB - sqrtA) / Q96
  public func getAmount1ForLiquidity(
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    liquidity : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);
    if (lower == upper) return 0;

    let diff = upper - lower;
    (liquidity * diff) / Q96
  };

  /// Same as above but rounds UP (for computing amountIn).
  public func getAmount1ForLiquidityRoundUp(
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    liquidity : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);
    if (lower == upper) return 0;

    let diff = upper - lower;
    divRoundUp(liquidity * diff, Q96)
  };

  // ========================================
  // LIQUIDITY FROM TOKEN AMOUNTS
  // ========================================

  /// Get liquidity from amount0 deposited in a price range.
  /// L = amount0 * sqrtA / Q96 * sqrtB / (sqrtB - sqrtA)
  /// Note: sqrtA * sqrtB is Q192, so we divide by Q96 to get Q96 scale.
  public func getLiquidityForAmount0(
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    amount0 : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);
    if (lower == 0 or lower == upper) return 0;

    let diff = upper - lower;
    // L = amount0 * (sqrtA * sqrtB / Q96) / diff
    // Split: amount0 * sqrtA / Q96 * sqrtB / diff
    (amount0 * lower / Q96 * upper) / diff
  };

  /// Get liquidity from amount1 deposited in a price range.
  /// L = amount1 * Q96 / (sqrtB - sqrtA)
  public func getLiquidityForAmount1(
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    amount1 : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);
    if (lower == upper) return 0;

    let diff = upper - lower;
    (amount1 * Q96) / diff
  };

  /// Get the maximum liquidity that can be provided given both token amounts
  /// and the current price within the range.
  /// Returns min(L_from_token0, L_from_token1) when price is in range.
  public func getLiquidityForAmounts(
    sqrtPriceCurrentX96 : Nat,
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    amount0 : Nat,
    amount1 : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);

    if (sqrtPriceCurrentX96 <= lower) {
      // Current price below range: all token0
      getLiquidityForAmount0(lower, upper, amount0)
    } else if (sqrtPriceCurrentX96 >= upper) {
      // Current price above range: all token1
      getLiquidityForAmount1(lower, upper, amount1)
    } else {
      // Current price in range: need both tokens, take the minimum
      let liq0 = getLiquidityForAmount0(sqrtPriceCurrentX96, upper, amount0);
      let liq1 = getLiquidityForAmount1(lower, sqrtPriceCurrentX96, amount1);
      Nat.min(liq0, liq1)
    }
  };

  // ========================================
  // NEXT SQRT PRICE FROM INPUT/OUTPUT
  // ========================================

  /// Compute the next sqrt price when adding an exact input of token.
  /// zeroForOne = true: adding token0 (price decreases)
  /// zeroForOne = false: adding token1 (price increases)
  public func getNextSqrtPriceFromInput(
    sqrtPriceX96 : Nat,
    liquidity : Nat,
    amountIn : Nat,
    zeroForOne : Bool
  ) : Nat {
    assert(sqrtPriceX96 > 0 and liquidity > 0);

    if (zeroForOne) {
      // Adding token0 → price decreases
      // newSqrt = L * sqrtP * Q96 / (L * Q96 + amount * sqrtP)
      let numerator = liquidity * sqrtPriceX96 * Q96;
      let denominator = liquidity * Q96 + amountIn * sqrtPriceX96;
      numerator / denominator
    } else {
      // Adding token1 → price increases
      // newSqrt = sqrtP + amount * Q96 / L
      sqrtPriceX96 + (amountIn * Q96 / liquidity)
    }
  };

  /// Compute the next sqrt price when removing an exact output of token.
  /// zeroForOne = true: removing token1 (price decreases)
  /// zeroForOne = false: removing token0 (price increases)
  public func getNextSqrtPriceFromOutput(
    sqrtPriceX96 : Nat,
    liquidity : Nat,
    amountOut : Nat,
    zeroForOne : Bool
  ) : Nat {
    assert(sqrtPriceX96 > 0 and liquidity > 0);

    if (zeroForOne) {
      // Removing token1 → price decreases
      // newSqrt = sqrtP - amount * Q96 / L
      let delta = amountOut * Q96 / liquidity;
      assert(sqrtPriceX96 > delta); // prevent underflow
      sqrtPriceX96 - delta
    } else {
      // Removing token0 → price increases
      // newSqrt = L * sqrtP * Q96 / (L * Q96 - amount * sqrtP)
      let numerator = liquidity * sqrtPriceX96 * Q96;
      let sub = amountOut * sqrtPriceX96;
      let denomBase = liquidity * Q96;
      assert(denomBase > sub); // prevent underflow
      let denominator = denomBase - sub;
      // Round up to ensure we don't undershoot
      divRoundUp(numerator, denominator)
    }
  };
};
