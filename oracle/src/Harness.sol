// SPDX-License-Identifier: GPL-2.0-or-later
pragma solidity =0.7.6;

import 'v3/TickMath.sol';
import 'v3/FullMath.sol';
import 'v3/SqrtPriceMath.sol';
import 'v3/SwapMath.sol';
import 'v3/LiquidityMath.sol';

/// Thin external wrappers so each library call can be caught (try/catch) when it reverts.
contract Harness {
    function sqrtAt(int24 t) external pure returns (uint160) { return TickMath.getSqrtRatioAtTick(t); }
    function tickAt(uint160 p) external pure returns (int24) { return TickMath.getTickAtSqrtRatio(p); }
    function mulDiv(uint256 a, uint256 b, uint256 d) external pure returns (uint256) { return FullMath.mulDiv(a, b, d); }
    function mulDivUp(uint256 a, uint256 b, uint256 d) external pure returns (uint256) { return FullMath.mulDivRoundingUp(a, b, d); }
    function amt0(uint160 a, uint160 b, uint128 l, bool up) external pure returns (uint256) { return SqrtPriceMath.getAmount0Delta(a, b, l, up); }
    function amt1(uint160 a, uint160 b, uint128 l, bool up) external pure returns (uint256) { return SqrtPriceMath.getAmount1Delta(a, b, l, up); }
    function amt0s(uint160 a, uint160 b, int128 l) external pure returns (int256) { return SqrtPriceMath.getAmount0Delta(a, b, l); }
    function amt1s(uint160 a, uint160 b, int128 l) external pure returns (int256) { return SqrtPriceMath.getAmount1Delta(a, b, l); }
    function nextIn(uint160 p, uint128 l, uint256 x, bool z) external pure returns (uint160) { return SqrtPriceMath.getNextSqrtPriceFromInput(p, l, x, z); }
    function nextOut(uint160 p, uint128 l, uint256 x, bool z) external pure returns (uint160) { return SqrtPriceMath.getNextSqrtPriceFromOutput(p, l, x, z); }
    function step(uint160 c, uint160 t, uint128 l, int256 r, uint24 f) external pure returns (uint160, uint256, uint256, uint256) {
        return SwapMath.computeSwapStep(c, t, l, r, f);
    }
    function addDelta(uint128 x, int128 y) external pure returns (uint128) { return LiquidityMath.addDelta(x, y); }
}
