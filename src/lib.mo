/// motoko-clmm — Concentrated Liquidity Market Maker library for Motoko
///
/// Port of Uniswap V3 core math to Motoko with Q64.96 fixed-point arithmetic.
/// Leverages Motoko's arbitrary-precision Nat to eliminate all overflow concerns
/// present in the original Solidity implementation.
///
/// Usage:
///   import CLMM "mo:motoko-clmm";
///   let sqrtPrice = CLMM.TickMath.tickToSqrtPriceX96(tick);
///   let liquidity = CLMM.SqrtPriceMath.getLiquidityForAmounts(...);
///   let step = CLMM.SwapMath.computeSwapStep(...);

import TickMath "TickMath";
import SqrtPriceMath "SqrtPriceMath";
import SwapMath "SwapMath";
import TickBitmap "TickBitmap";
import Types "CLMMTypes";

module {
  public let TickMath = TickMath;
  public let SqrtPriceMath = SqrtPriceMath;
  public let SwapMath = SwapMath;
  public let TickBitmap = TickBitmap;
  public let Types = Types;
};
