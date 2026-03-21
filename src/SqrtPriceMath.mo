import Nat "mo:core/Nat";
import Int "mo:core/Int";
import Debug "mo:core/Debug";

import TickMath "./TickMath";

module {

  let Q96 : Nat = TickMath.Q96;
  let Q128 : Nat = 340_282_366_920_938_463_463_374_607_431_768_211_456;

  func sortPrices(sqrtPriceAX96 : Nat, sqrtPriceBX96 : Nat) : (Nat, Nat) {
    if (sqrtPriceAX96 <= sqrtPriceBX96) {
      (sqrtPriceAX96, sqrtPriceBX96)
    } else {
      (sqrtPriceBX96, sqrtPriceAX96)
    };
  };

  public func divRoundUp(a : Nat, b : Nat) : Nat {
    assert(b > 0);
    (a + b - 1) / b
  };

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

  public func getLiquidityForAmount0(
    sqrtPriceAX96 : Nat,
    sqrtPriceBX96 : Nat,
    amount0 : Nat
  ) : Nat {
    let (lower, upper) = sortPrices(sqrtPriceAX96, sqrtPriceBX96);
    if (lower == 0 or lower == upper) return 0;

    let diff = upper - lower;
    (amount0 * lower / Q96 * upper) / diff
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

  public func getNextSqrtPriceFromInput(
    sqrtPriceX96 : Nat,
    liquidity : Nat,
    amountIn : Nat,
    zeroForOne : Bool
  ) : Nat {
    assert(sqrtPriceX96 > 0 and liquidity > 0);

    if (zeroForOne) {
      let numerator = liquidity * sqrtPriceX96 * Q96;
      let denominator = liquidity * Q96 + amountIn * sqrtPriceX96;
      numerator / denominator
    } else {
      sqrtPriceX96 + (amountIn * Q96 / liquidity)
    }
  };

  public func getNextSqrtPriceFromOutput(
    sqrtPriceX96 : Nat,
    liquidity : Nat,
    amountOut : Nat,
    zeroForOne : Bool
  ) : Nat {
    assert(sqrtPriceX96 > 0 and liquidity > 0);

    if (zeroForOne) {
      let delta = amountOut * Q96 / liquidity;
      assert(sqrtPriceX96 > delta);
      sqrtPriceX96 - delta
    } else {
      let numerator = liquidity * sqrtPriceX96 * Q96;
      let sub = amountOut * sqrtPriceX96;
      let denomBase = liquidity * Q96;
      assert(denomBase > sub);
      let denominator = denomBase - sub;
      divRoundUp(numerator, denominator)
    }
  };
};
