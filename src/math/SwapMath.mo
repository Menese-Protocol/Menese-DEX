/// SwapMath.mo: v3-core SwapMath.computeSwapStep, same branch structure, caps and fee rule.
/// amountRemaining >= 0 is exact input, < 0 is exact output (as in v3-core).

import Int "mo:core/Int";
import U "U256";
import S "SqrtPriceMath";

module {

  public type Step = {
    sqrtRatioNextX96 : Nat;
    amountIn : Nat;
    amountOut : Nat;
    feeAmount : Nat;
  };

  public func computeSwapStep(cur : Nat, target : Nat, liquidity : Nat, amountRemaining : Int, feePips : Nat) : ?Step {
    let zeroForOne = cur >= target;
    let exactIn = amountRemaining >= 0;
    // Solidity 0.7: `1e6 - feePips` is uint24 arithmetic, unchecked, so it wraps modulo 2^24.
    let feeComplement : Nat = U.mod(1_000_000 - feePips, 16_777_216);
    var amountIn : Nat = 0;
    var amountOut : Nat = 0;
    var next : Nat = 0;

    if (exactIn) {
      let rem : Nat = Int.abs(amountRemaining);
      let ?lessFee = U.mulDiv(rem, feeComplement, 1_000_000) else return null;
      let ?inMax = (
        if (zeroForOne) S.getAmount0Delta(target, cur, liquidity, true) else S.getAmount1Delta(cur, target, liquidity, true)
      ) else return null;
      amountIn := inMax;
      if (lessFee >= inMax) { next := target } else {
        let ?n = S.getNextSqrtPriceFromInput(cur, liquidity, lessFee, zeroForOne) else return null;
        next := n;
      };
    } else {
      let want = U.negToU256(amountRemaining);
      let ?outMax = (
        if (zeroForOne) S.getAmount1Delta(target, cur, liquidity, false) else S.getAmount0Delta(cur, target, liquidity, false)
      ) else return null;
      amountOut := outMax;
      if (want >= outMax) { next := target } else {
        let ?n = S.getNextSqrtPriceFromOutput(cur, liquidity, want, zeroForOne) else return null;
        next := n;
      };
    };

    let max = target == next;
    if (zeroForOne) {
      if (not (max and exactIn)) {
        let ?v = S.getAmount0Delta(next, cur, liquidity, true) else return null;
        amountIn := v;
      };
      if (not (max and not exactIn)) {
        let ?v = S.getAmount1Delta(next, cur, liquidity, false) else return null;
        amountOut := v;
      };
    } else {
      if (not (max and exactIn)) {
        let ?v = S.getAmount1Delta(cur, next, liquidity, true) else return null;
        amountIn := v;
      };
      if (not (max and not exactIn)) {
        let ?v = S.getAmount0Delta(cur, next, liquidity, false) else return null;
        amountOut := v;
      };
    };

    if (not exactIn) {
      let want = U.negToU256(amountRemaining);
      if (amountOut > want) { amountOut := want };
    };

    let feeAmount : Nat = if (exactIn and next != target) {
      U.wrap256(Int.abs(amountRemaining) - amountIn);
    } else {
      let ?f = U.mulDivRoundingUp(amountIn, feePips, feeComplement) else return null;
      f;
    };

    ?{ sqrtRatioNextX96 = next; amountIn; amountOut; feeAmount };
  };
};
