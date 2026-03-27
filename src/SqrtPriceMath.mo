/// SqrtPriceMath.mo — Fixed-point Q64.96 price math for CLMM
///
/// Ported from Uniswap V3 core, verified against Raydium CLMM (Solana).
/// Uses Motoko's arbitrary-precision Nat — no overflow, no SafeMath needed.
///
/// Fixes applied (vs original):
///   - C1: getNextSqrtPriceFromInput(zeroForOne=true) now rounds UP (protects LPs)
///   - C1: getNextSqrtPriceFromOutput(zeroForOne=true) delta rounds UP, price rounds DOWN
///   - H1: getLiquidityForAmount0 precision fix — no intermediate truncation
///
/// Rounding rules (match Uniswap V3 / Raydium):
///   - Amount IN calculations: round UP (protocol never undercharges)
///   - Amount OUT calculations: round DOWN (protocol never overpays)
///   - Price from input: round UP for zeroForOne (don't cross too far)
///   - Price from output: round DOWN for zeroForOne (minimize output)

import Nat "mo:core/Nat";
import Int "mo:core/Int";

import TickMath "./TickMath";

module {

  let Q96 : Nat = TickMath.Q96;

  func sortPrices(sqrtPriceAX96 : Nat, sqrtPriceBX96 : Nat) : (Nat, Nat) {
    if (sqrtPriceAX96 <= sqrtPriceBX96) {
      (sqrtPriceAX96, sqrtPriceBX96)
    } else {
      (sqrtPriceBX96, sqrtPriceAX96)
    };
  };

  /// Ceiling division: (a + b - 1) / b
  public func divRoundUp(a : Nat, b : Nat) : Nat {
    assert(b > 0);
    (a + b - 1) / b
  };

  // ═══════════════════════════════════════════════════════
  //  AMOUNT FROM LIQUIDITY (how much token for a price range)
  // ═══════════════════════════════════════════════════════

  /// amount0 = L * (√P_upper - √P_lower) * Q96 / (√P_upper * √P_lower)
  /// Rounds down (used for output calculations)
  public func getAmount0ForLiquidity(
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    liquidity : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);
    if (lower == 0 or upper == 0 or lower == upper) return 0;

    let diff = upper - lower;
    (liquidity * diff * Q96) / (lower * upper)
  };

  /// amount0 rounded UP (used for input calculations — never undercharge)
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

  /// amount1 = L * (√P_upper - √P_lower) / Q96
  /// Rounds down (used for output calculations)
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

  /// amount1 rounded UP (used for input calculations)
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

  // ═══════════════════════════════════════════════════════
  //  LIQUIDITY FROM AMOUNT (inverse: given tokens, how much L)
  // ═══════════════════════════════════════════════════════

  /// FIX H1: Precision fix — multiply before dividing to avoid intermediate truncation.
  /// Original: (amount0 * lower / Q96 * upper) / diff — truncates lower/Q96 first.
  /// Fixed:    (amount0 * lower * upper) / (Q96 * diff) — full precision.
  /// Motoko's arbitrary-precision Nat handles the large intermediate product.
  public func getLiquidityForAmount0(
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    amount0 : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);
    if (lower == 0 or lower == upper) return 0;

    let diff = upper - lower;
    (amount0 * lower * upper) / (Q96 * diff)
  };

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

  public func getLiquidityForAmounts(
    sqrtPriceCurrentX96 : Nat,
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    amount0 : Nat,
    amount1 : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);

    if (sqrtPriceCurrentX96 <= lower) {
      getLiquidityForAmount0(lower, upper, amount0)
    } else if (sqrtPriceCurrentX96 >= upper) {
      getLiquidityForAmount1(lower, upper, amount1)
    } else {
      let liq0 = getLiquidityForAmount0(sqrtPriceCurrentX96, upper, amount0);
      let liq1 = getLiquidityForAmount1(lower, sqrtPriceCurrentX96, amount1);
      Nat.min(liq0, liq1)
    }
  };

  // ═══════════════════════════════════════════════════════
  //  NEXT SQRT PRICE (price movement from swap amounts)
  // ═══════════════════════════════════════════════════════

  /// FIX C1: getNextSqrtPriceFromInput with correct rounding.
  ///
  /// zeroForOne=true  (token0 in → price goes DOWN):
  ///   √P' = √P * L / (L + Δx * √P)  — round UP (don't cross too far down)
  ///   Raydium: get_next_sqrt_price_from_amount_0_rounding_up
  ///
  /// zeroForOne=false (token1 in → price goes UP):
  ///   √P' = √P + Δy / L  — round DOWN (don't cross too far up)
  public func getNextSqrtPriceFromInput(
    sqrtPriceX96 : Nat,
    liquidity : Nat,
    amountIn : Nat,
    zeroForOne : Bool
  ) : Nat {
    assert(sqrtPriceX96 > 0 and liquidity > 0);

    if (zeroForOne) {
      // √P' = L * √P * Q96 / (L * Q96 + Δx * √P)  — ROUND UP
      let numerator = liquidity * sqrtPriceX96 * Q96;
      let denominator = liquidity * Q96 + amountIn * sqrtPriceX96;
      divRoundUp(numerator, denominator)
    } else {
      // √P' = √P + Δy * Q96 / L  — round down (natural division)
      sqrtPriceX96 + (amountIn * Q96 / liquidity)
    }
  };

  /// FIX C1: getNextSqrtPriceFromOutput with correct rounding.
  ///
  /// zeroForOne=true  (token1 out → price goes DOWN):
  ///   √P' = √P - Δy / L  — delta rounds UP so price goes DOWN more (conservative)
  ///   Raydium: get_next_sqrt_price_from_amount_1_rounding_down (subtracts rounded-up delta)
  ///
  /// zeroForOne=false (token0 out → price goes UP):
  ///   √P' = L * √P / (L - Δx * √P)  — round UP
  public func getNextSqrtPriceFromOutput(
    sqrtPriceX96 : Nat,
    liquidity : Nat,
    amountOut : Nat,
    zeroForOne : Bool
  ) : Nat {
    assert(sqrtPriceX96 > 0 and liquidity > 0);

    if (zeroForOne) {
      // delta = Δy * Q96 / L — round UP so we subtract MORE (price goes lower = conservative)
      let delta = divRoundUp(amountOut * Q96, liquidity);
      assert(sqrtPriceX96 > delta);
      sqrtPriceX96 - delta
    } else {
      // √P' = L * √P * Q96 / (L * Q96 - Δx * √P)  — round UP
      let numerator = liquidity * sqrtPriceX96 * Q96;
      let sub = amountOut * sqrtPriceX96;
      let denomBase = liquidity * Q96;
      assert(denomBase > sub);
      let denominator = denomBase - sub;
      divRoundUp(numerator, denominator)
    }
  };
};
