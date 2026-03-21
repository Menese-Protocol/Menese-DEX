// SwapMath.mo — Compute a single swap step within one tick range
// Port of Uniswap V3 SwapMath.sol to Motoko
//
// A full swap may cross multiple ticks. This module handles ONE step:
// "Given current price, target price (next tick), liquidity, and remaining amount,
//  how much is consumed and what's the new price?"

import Nat "mo:core/Nat";
import Int "mo:core/Int";

import SqrtPriceMath "./SqrtPriceMath";

module {

  /// Fee denominator: 1,000,000 pips = 100%
  /// 3000 pips = 0.3%, 500 pips = 0.05%, 10000 pips = 1.0%
  let FEE_DENOMINATOR : Nat = 1_000_000;

  // ========================================
  // SWAP STEP RESULT
  // ========================================

  public type StepResult = {
    sqrtRatioNextX96 : Nat;   // price after this step
    amountIn : Nat;           // amount of input token consumed
    amountOut : Nat;          // amount of output token produced
    feeAmount : Nat;          // fee charged on input
  };

  // ========================================
  // COMPUTE SWAP STEP
  // ========================================

  /// Compute the result of swapping within a single tick range.
  ///
  /// sqrtRatioCurrentX96: current sqrt price
  /// sqrtRatioTargetX96: sqrt price at the next initialized tick
  /// liquidity: active liquidity in this range
  /// amountRemaining: how much input (or output) is left to fill
  /// feePips: fee rate (e.g., 3000 = 0.3%)
  /// exactInput: true = amountRemaining is exact input, false = exact output
  public func computeSwapStep(
    sqrtRatioCurrentX96 : Nat,
    sqrtRatioTargetX96 : Nat,
    liquidity : Nat,
    amountRemaining : Nat,
    feePips : Nat,
    exactInput : Bool
  ) : StepResult {

    // Direction: zeroForOne means price is decreasing (current >= target)
    let zeroForOne : Bool = sqrtRatioCurrentX96 >= sqrtRatioTargetX96;

    var sqrtRatioNextX96 : Nat = 0;
    var amountIn : Nat = 0;
    var amountOut : Nat = 0;
    var feeAmount : Nat = 0;

    if (exactInput) {
      // === EXACT INPUT ===
      // Remove fee from the remaining amount first
      let amountRemainingLessFee = amountRemaining * (FEE_DENOMINATOR - feePips) / FEE_DENOMINATOR;

      // How much input fills the entire range to the target tick?
      let amountInMax = if (zeroForOne) {
        SqrtPriceMath.getAmount0ForLiquidityRoundUp(sqrtRatioTargetX96, sqrtRatioCurrentX96, liquidity)
      } else {
        SqrtPriceMath.getAmount1ForLiquidityRoundUp(sqrtRatioCurrentX96, sqrtRatioTargetX96, liquidity)
      };

      if (amountRemainingLessFee >= amountInMax) {
        // CASE 1: Enough input to reach the target tick
        sqrtRatioNextX96 := sqrtRatioTargetX96;
        amountIn := amountInMax;
      } else {
        // CASE 2: Partial fill — compute new sqrt price from available input
        sqrtRatioNextX96 := SqrtPriceMath.getNextSqrtPriceFromInput(
          sqrtRatioCurrentX96, liquidity, amountRemainingLessFee, zeroForOne
        );
        amountIn := if (zeroForOne) {
          SqrtPriceMath.getAmount0ForLiquidityRoundUp(sqrtRatioNextX96, sqrtRatioCurrentX96, liquidity)
        } else {
          SqrtPriceMath.getAmount1ForLiquidityRoundUp(sqrtRatioCurrentX96, sqrtRatioNextX96, liquidity)
        };
      };

      // Compute output amount (always round down — against the swapper)
      amountOut := if (zeroForOne) {
        SqrtPriceMath.getAmount1ForLiquidity(sqrtRatioNextX96, sqrtRatioCurrentX96, liquidity)
      } else {
        SqrtPriceMath.getAmount0ForLiquidity(sqrtRatioCurrentX96, sqrtRatioNextX96, liquidity)
      };

      // Compute fee
      if (sqrtRatioNextX96 != sqrtRatioTargetX96) {
        // Partial fill: fee = leftover (absorbs rounding dust)
        if (amountRemaining > amountIn) {
          feeAmount := amountRemaining - amountIn;
        } else {
          feeAmount := 0;
        };
      } else {
        // Full fill to target: fee = amountIn * feePips / (1 - feePips)
        feeAmount := SqrtPriceMath.divRoundUp(amountIn * feePips, FEE_DENOMINATOR - feePips);
      };

    } else {
      // === EXACT OUTPUT ===
      // How much output fills the entire range to the target tick?
      let amountOutMax = if (zeroForOne) {
        SqrtPriceMath.getAmount1ForLiquidity(sqrtRatioTargetX96, sqrtRatioCurrentX96, liquidity)
      } else {
        SqrtPriceMath.getAmount0ForLiquidity(sqrtRatioCurrentX96, sqrtRatioTargetX96, liquidity)
      };

      if (amountRemaining >= amountOutMax) {
        // CASE 1: Need more output than this range provides
        sqrtRatioNextX96 := sqrtRatioTargetX96;
        amountOut := amountOutMax;
      } else {
        // CASE 2: Partial fill — compute new sqrt price from desired output
        sqrtRatioNextX96 := SqrtPriceMath.getNextSqrtPriceFromOutput(
          sqrtRatioCurrentX96, liquidity, amountRemaining, zeroForOne
        );
        amountOut := if (zeroForOne) {
          SqrtPriceMath.getAmount1ForLiquidity(sqrtRatioNextX96, sqrtRatioCurrentX96, liquidity)
        } else {
          SqrtPriceMath.getAmount0ForLiquidity(sqrtRatioCurrentX96, sqrtRatioNextX96, liquidity)
        };
      };

      // Compute input amount (always round up — against the swapper)
      amountIn := if (zeroForOne) {
        SqrtPriceMath.getAmount0ForLiquidityRoundUp(sqrtRatioNextX96, sqrtRatioCurrentX96, liquidity)
      } else {
        SqrtPriceMath.getAmount1ForLiquidityRoundUp(sqrtRatioCurrentX96, sqrtRatioNextX96, liquidity)
      };

      // Fee on the input amount
      feeAmount := SqrtPriceMath.divRoundUp(amountIn * feePips, FEE_DENOMINATOR - feePips);
    };

    { sqrtRatioNextX96; amountIn; amountOut; feeAmount }
  };
};
