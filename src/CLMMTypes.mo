// CLMMTypes.mo — Type definitions for Concentrated Liquidity Market Maker
// These types are used by CLMMEngine.mo and exposed via main.mo

import Principal "mo:core/Principal";

module {

  // ========================================
  // CONSTANTS
  // ========================================

  /// Q128 for fee growth tracking (higher precision than Q96)
  public let Q128 : Nat = 340_282_366_920_938_463_463_374_607_431_768_211_456;

  /// 2^256 — modulus for wrapping arithmetic (simulates Solidity uint256 overflow)
  public let MOD256 : Nat = 115_792_089_237_316_195_423_570_985_008_687_907_853_269_984_665_640_564_039_457_584_007_913_129_639_936;

  /// Maximum tick crossings per swap (cycle budget safety)
  public let MAX_TICK_CROSSINGS : Nat = 20;

  /// Fee denominator: 1,000,000 pips = 100%
  public let FEE_DENOMINATOR : Nat = 1_000_000;

  // ========================================
  // WRAPPING ARITHMETIC (simulates Solidity uint256)
  // Fee growth values use modular arithmetic to match Uniswap V3.
  // All fee growth subtractions MUST use wrapSub.
  // ========================================

  /// Wrapping addition: (a + b) mod 2^256
  public func wrapAdd(a : Nat, b : Nat) : Nat {
    (a + b) % MOD256
  };

  /// Wrapping subtraction: (a - b) mod 2^256
  /// Safe even when b > a (wraps around like Solidity unchecked math)
  public func wrapSub(a : Nat, b : Nat) : Nat {
    if (a >= b) { a - b } else { MOD256 - (b - a) }
  };

  // ========================================
  // POOL
  // ========================================

  /// Mutable CLMM pool state (in-memory, persistent via actor)
  public type CLMMPool = {
    poolKey : Text;                     // e.g., "USDC-CLOAK-CLMM-3000"
    token0 : Text;                      // canister ID or symbol (sorted: token0 < token1)
    token1 : Text;
    feePips : Nat;                      // fee in pips (3000 = 0.3%)
    tickSpacing : Int;                  // min tick distance (60 for 0.3%)
    var sqrtPriceX96 : Nat;             // current sqrt(price) in Q64.96
    var currentTick : Int;              // current tick index
    var liquidity : Nat;                // total active liquidity at current tick
    var feeGrowthGlobal0X128 : Nat;     // accumulated fees for token0 (Q128)
    var feeGrowthGlobal1X128 : Nat;     // accumulated fees for token1 (Q128)
    var protocolFees0 : Nat;            // unclaimed protocol fees token0
    var protocolFees1 : Nat;            // unclaimed protocol fees token1
    protocolFeeDivisor : Nat;           // e.g., 10 = protocol gets 1/10 of LP fees (10%)
    var totalPositions : Nat;           // count of active positions
    createdAt : Int;
  };

  /// Immutable snapshot for queries/serialization
  public type CLMMPoolInfo = {
    poolKey : Text;
    token0 : Text;
    token1 : Text;
    feePips : Nat;
    tickSpacing : Int;
    sqrtPriceX96 : Nat;
    currentTick : Int;
    liquidity : Nat;
    feeGrowthGlobal0X128 : Nat;
    feeGrowthGlobal1X128 : Nat;
    protocolFees0 : Nat;
    protocolFees1 : Nat;
    totalPositions : Nat;
  };

  // ========================================
  // TICK
  // ========================================

  /// Per-tick state. Only stored for initialized ticks (those referenced by >=1 position).
  public type TickState = {
    var liquidityGross : Nat;           // total liquidity referencing this tick (for cleanup check)
    var liquidityNet : Int;             // net liquidity change when crossing LEFT-to-RIGHT
                                        // positive = liquidity added (positions start here)
                                        // negative = liquidity removed (positions end here)
    var feeGrowthOutside0X128 : Nat;    // fee growth on the "outside" of this tick (token0)
    var feeGrowthOutside1X128 : Nat;    // fee growth on the "outside" of this tick (token1)
    var initialized : Bool;
  };

  /// Stable serializable tick state
  public type StableTickEntry = (Int, {
    liquidityGross : Nat;
    liquidityNet : Int;
    feeGrowthOutside0X128 : Nat;
    feeGrowthOutside1X128 : Nat;
    initialized : Bool;
  });

  // ========================================
  // POSITION
  // ========================================

  /// A single LP position with a specific tick range.
  /// Each position has a unique ID (not keyed by owner+range like Uniswap V3).
  /// This allows multiple positions per user in the same range.
  public type CLMMPosition = {
    id : Nat;
    owner : Principal;
    poolKey : Text;
    tickLower : Int;
    tickUpper : Int;
    var liquidity : Nat;
    // Fee snapshots (taken at mint, updated at each burn/collect)
    var feeGrowthInside0LastX128 : Nat;
    var feeGrowthInside1LastX128 : Nat;
    // Uncollected tokens (accumulated from burns and fee collections)
    var tokensOwed0 : Nat;
    var tokensOwed1 : Nat;
    // Tracking
    depositedToken0 : Nat;              // original deposit amount
    depositedToken1 : Nat;
    createdAt : Int;
    // Automation link
    isStrategy : Bool;                  // true if created by automation rule
    strategyRuleId : ?Nat;              // link to Rule.id in StrategyEngine
  };

  /// Immutable snapshot for queries/serialization
  public type CLMMPositionInfo = {
    id : Nat;
    owner : Principal;
    poolKey : Text;
    tickLower : Int;
    tickUpper : Int;
    liquidity : Nat;
    feeGrowthInside0LastX128 : Nat;
    feeGrowthInside1LastX128 : Nat;
    tokensOwed0 : Nat;
    tokensOwed1 : Nat;
    depositedToken0 : Nat;
    depositedToken1 : Nat;
    createdAt : Int;
    isStrategy : Bool;
    strategyRuleId : ?Nat;
  };

  /// Stable serializable position
  public type StablePositionEntry = (Nat, {
    owner : Principal;
    poolKey : Text;
    tickLower : Int;
    tickUpper : Int;
    liquidity : Nat;
    feeGrowthInside0LastX128 : Nat;
    feeGrowthInside1LastX128 : Nat;
    tokensOwed0 : Nat;
    tokensOwed1 : Nat;
    depositedToken0 : Nat;
    depositedToken1 : Nat;
    createdAt : Int;
    isStrategy : Bool;
    strategyRuleId : ?Nat;
  });

  // ========================================
  // SWAP RESULT
  // ========================================

  /// Result of a completed swap
  public type SwapResult = {
    amountIn : Nat;                     // total input consumed (including fees)
    amountOut : Nat;                    // total output produced
    feeTotal : Nat;                     // total fees charged
    sqrtPriceX96After : Nat;            // pool price after swap
    tickAfter : Int;                    // pool tick after swap
    liquidityAfter : Nat;               // active liquidity after swap
    ticksCrossed : Nat;                 // number of initialized ticks crossed
  };

  // ========================================
  // LIQUIDITY OFFER (for LP marketplace display)
  // ========================================

  /// What swap users see: active liquidity positions surfaced as "offers"
  public type LiquidityOffer = {
    positionId : Nat;
    provider : Text;                    // truncated principal or "treasury"
    tickLower : Int;
    tickUpper : Int;
    liquidity : Nat;
    feeRate : Nat;                      // feePips of the pool
    isActive : Bool;                    // current tick within [tickLower, tickUpper)?
  };

  // ========================================
  // MINT/BURN RESULTS
  // ========================================

  public type MintResult = {
    positionId : Nat;
    liquidity : Nat;
    amount0 : Nat;                      // actual token0 deposited
    amount1 : Nat;                      // actual token1 deposited
  };

  public type BurnResult = {
    amount0 : Nat;                      // token0 withdrawn (from liquidity)
    amount1 : Nat;                      // token1 withdrawn (from liquidity)
    fees0 : Nat;                        // uncollected fees token0
    fees1 : Nat;                        // uncollected fees token1
  };

  public type CollectResult = {
    fees0 : Nat;
    fees1 : Nat;
  };

  // ========================================
  // STABLE STATE (for serialization if needed)
  // ========================================

  public type StableCLMMState = {
    pools : [(Text, CLMMPoolInfo)];
    ticks : [(Text, [StableTickEntry])]; // poolKey -> tick entries
    positions : [StablePositionEntry];
    nextPositionId : Nat;
  };
};
