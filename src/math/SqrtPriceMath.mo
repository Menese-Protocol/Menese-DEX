/// SqrtPriceMath.mo: v3-core SqrtPriceMath with its exact rounding, overflow branches and reverts.
/// Starting point: Menese-CLMM SqrtPriceMath; rewritten so results equal v3-core byte for byte
/// (the earlier version took a single exact path where v3-core takes an overflow fallback).

import Int "mo:core/Int";
import U "U256";

module {

  let Q96 = U.Q96;

  public func getNextSqrtPriceFromAmount0RoundingUp(sqrtPX96 : Nat, liquidity : Nat, amount : Nat, add : Bool) : ?Nat {
    if (amount == 0) return ?sqrtPX96;
    let numerator1 = liquidity * Q96;
    let full = amount * sqrtPX96;
    let noOverflow = full <= U.MAX_U256;
    let product = full % U.TWO_256;
    if (add) {
      if (noOverflow) {
        let denominator = numerator1 + product;
        if (denominator <= U.MAX_U256) {
          return switch (U.mulDivRoundingUp(numerator1, sqrtPX96, denominator)) {
            case null null;
            case (?v) ?U.wrap160(v);
          };
        };
      };
      switch (U.checkedAdd(numerator1 / sqrtPX96, amount)) {
        case null null;
        case (?d) ?U.wrap160(U.divRoundingUp(numerator1, d));
      };
    } else {
      if (not noOverflow or numerator1 <= product) return null;
      let denominator : Nat = numerator1 - product;
      switch (U.mulDivRoundingUp(numerator1, sqrtPX96, denominator)) {
        case null null;
        case (?v) U.toU160(v);
      };
    };
  };

  public func getNextSqrtPriceFromAmount1RoundingDown(sqrtPX96 : Nat, liquidity : Nat, amount : Nat, add : Bool) : ?Nat {
    if (add) {
      let q : ?Nat = if (amount <= U.MAX_U160) {
        if (liquidity == 0) null else ?((amount * Q96) / liquidity);
      } else U.mulDiv(amount, Q96, liquidity);
      switch (q) {
        case null null;
        case (?quotient) {
          switch (U.checkedAdd(sqrtPX96, quotient)) {
            case null null;
            case (?s) U.toU160(s);
          };
        };
      };
    } else {
      let q : ?Nat = if (amount <= U.MAX_U160) {
        ?U.divRoundingUp(amount * Q96, liquidity);
      } else U.mulDivRoundingUp(amount, Q96, liquidity);
      switch (q) {
        case null null;
        case (?quotient) { if (sqrtPX96 > quotient) ?U.wrap160(sqrtPX96 - quotient) else null };
      };
    };
  };

  public func getNextSqrtPriceFromInput(sqrtPX96 : Nat, liquidity : Nat, amountIn : Nat, zeroForOne : Bool) : ?Nat {
    if (sqrtPX96 == 0 or liquidity == 0) return null;
    if (zeroForOne) getNextSqrtPriceFromAmount0RoundingUp(sqrtPX96, liquidity, amountIn, true) else getNextSqrtPriceFromAmount1RoundingDown(sqrtPX96, liquidity, amountIn, true);
  };

  public func getNextSqrtPriceFromOutput(sqrtPX96 : Nat, liquidity : Nat, amountOut : Nat, zeroForOne : Bool) : ?Nat {
    if (sqrtPX96 == 0 or liquidity == 0) return null;
    if (zeroForOne) getNextSqrtPriceFromAmount1RoundingDown(sqrtPX96, liquidity, amountOut, false) else getNextSqrtPriceFromAmount0RoundingUp(sqrtPX96, liquidity, amountOut, false);
  };

  public func getAmount0Delta(a : Nat, b : Nat, liquidity : Nat, roundUp : Bool) : ?Nat {
    let (lo, hi) = if (a > b) (b, a) else (a, b);
    if (lo == 0) return null;
    let numerator1 = liquidity * Q96;
    let numerator2 : Nat = hi - lo;
    if (roundUp) {
      switch (U.mulDivRoundingUp(numerator1, numerator2, hi)) {
        case null null;
        case (?v) ?U.divRoundingUp(v, lo);
      };
    } else {
      switch (U.mulDiv(numerator1, numerator2, hi)) {
        case null null;
        case (?v) ?(v / lo);
      };
    };
  };

  public func getAmount1Delta(a : Nat, b : Nat, liquidity : Nat, roundUp : Bool) : ?Nat {
    let (lo, hi) = if (a > b) (b, a) else (a, b);
    if (roundUp) U.mulDivRoundingUp(liquidity, hi - lo, Q96) else U.mulDiv(liquidity, hi - lo, Q96);
  };

  /// Signed variants: negative liquidity rounds down and negates; positive rounds up.
  public func getAmount0DeltaSigned(a : Nat, b : Nat, liquidity : Int) : ?Int {
    signed(liquidity, func(l : Nat, up : Bool) : ?Nat = getAmount0Delta(a, b, l, up));
  };

  public func getAmount1DeltaSigned(a : Nat, b : Nat, liquidity : Int) : ?Int {
    signed(liquidity, func(l : Nat, up : Bool) : ?Nat = getAmount1Delta(a, b, l, up));
  };

  func signed(liquidity : Int, f : (Nat, Bool) -> ?Nat) : ?Int {
    if (liquidity < 0) {
      switch (f(U.wrap128(-liquidity), false)) {
        case null null;
        case (?v) { switch (U.toI256(v)) {
          case null null;
          case (?s) ?(-s);
        } };
      };
    } else {
      switch (f(Int.abs(liquidity), true)) {
        case null null;
        case (?v) U.toI256(v);
      };
    };
  };
};
