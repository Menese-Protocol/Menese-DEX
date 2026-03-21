import Nat "mo:core/Nat";
import Int "mo:core/Int";

import SqrtPriceMath "./SqrtPriceMath";

module {

  let FEE_DENOMINATOR : Nat = 1_000_000;

  public type StepResult = {
    sqrtRatioNextX96 : Nat;
    amountIn : Nat;
    amountOut : Nat;
    feeAmount : Nat;
  };

  public func computeSwapStep(
    sqrtRatioCurrentX96 : Nat,
    sqrtRatioTargetX96 : Nat,
    liquidity : Nat,
    amountRemaining : Nat,
    feePips : Nat,
    exactInput : Bool
  ) : StepResult {

    let zeroForOne : Bool = sqrtRatioCurrentX96 >= sqrtRatioTargetX96;

    var sqrtRatioNextX96 : Nat = 0;
    var amountIn : Nat = 0;
    var amountOut : Nat = 0;
    var feeAmount : Nat = 0;

    if (exactInput) {
      let amountRemainingLessFee = amountRemaining * (FEE_DENOMINATOR - feePips) / FEE_DENOMINATOR;

      let amountInMax = if (zeroForOne) {
        SqrtPriceMath.getAmount0ForLiquidityRoundUp(sqrtRatioTargetX96, sqrtRatioCurrentX96, liquidity)
      } else {
        SqrtPriceMath.getAmount1ForLiquidityRoundUp(sqrtRatioCurrentX96, sqrtRatioTargetX96, liquidity)
      };

      if (amountRemainingLessFee >= amountInMax) {
        sqrtRatioNextX96 := sqrtRatioTargetX96;
        amountIn := amountInMax;
      } else {
        sqrtRatioNextX96 := SqrtPriceMath.getNextSqrtPriceFromInput(
          sqrtRatioCurrentX96, liquidity, amountRemainingLessFee, zeroForOne
        );
        amountIn := if (zeroForOne) {
          SqrtPriceMath.getAmount0ForLiquidityRoundUp(sqrtRatioNextX96, sqrtRatioCurrentX96, liquidity)
        } else {
          SqrtPriceMath.getAmount1ForLiquidityRoundUp(sqrtRatioCurrentX96, sqrtRatioNextX96, liquidity)
        };
      };

      amountOut := if (zeroForOne) {
        SqrtPriceMath.getAmount1ForLiquidity(sqrtRatioNextX96, sqrtRatioCurrentX96, liquidity)
      } else {
        SqrtPriceMath.getAmount0ForLiquidity(sqrtRatioCurrentX96, sqrtRatioNextX96, liquidity)
      };

      if (sqrtRatioNextX96 != sqrtRatioTargetX96) {
        if (amountRemaining > amountIn) {
          feeAmount := amountRemaining - amountIn;
        } else {
          feeAmount := 0;
        };
      } else {
        feeAmount := SqrtPriceMath.divRoundUp(amountIn * feePips, FEE_DENOMINATOR - feePips);
      };

    } else {
      let amountOutMax = if (zeroForOne) {
        SqrtPriceMath.getAmount1ForLiquidity(sqrtRatioTargetX96, sqrtRatioCurrentX96, liquidity)
      } else {
        SqrtPriceMath.getAmount0ForLiquidity(sqrtRatioCurrentX96, sqrtRatioTargetX96, liquidity)
      };

      if (amountRemaining >= amountOutMax) {
        sqrtRatioNextX96 := sqrtRatioTargetX96;
        amountOut := amountOutMax;
      } else {
        sqrtRatioNextX96 := SqrtPriceMath.getNextSqrtPriceFromOutput(
          sqrtRatioCurrentX96, liquidity, amountRemaining, zeroForOne
        );
        amountOut := if (zeroForOne) {
          SqrtPriceMath.getAmount1ForLiquidity(sqrtRatioNextX96, sqrtRatioCurrentX96, liquidity)
        } else {
          SqrtPriceMath.getAmount0ForLiquidity(sqrtRatioCurrentX96, sqrtRatioNextX96, liquidity)
        };
      };

      amountIn := if (zeroForOne) {
        SqrtPriceMath.getAmount0ForLiquidityRoundUp(sqrtRatioNextX96, sqrtRatioCurrentX96, liquidity)
      } else {
        SqrtPriceMath.getAmount1ForLiquidityRoundUp(sqrtRatioCurrentX96, sqrtRatioNextX96, liquidity)
      };

      feeAmount := SqrtPriceMath.divRoundUp(amountIn * feePips, FEE_DENOMINATOR - feePips);
    };

    { sqrtRatioNextX96; amountIn; amountOut; feeAmount }
  };
};
