/// CLMMTypes.mo — Pool, tick, position, and result types for CLMM
///
/// Fixes applied:
///   - L1: Removed unused Principal import
///   - C2: Added feeGrowthSub() for safe wrapping subtraction on fee growth accumulators
///   - Added Q96 re-export for convenience

module {

  public let Q96 : Nat = 79_228_162_514_264_337_593_543_950_336;

  public let Q128 : Nat = 340_282_366_920_938_463_463_374_607_431_768_211_456;

  public let MOD256 : Nat = 115_792_089_237_316_195_423_570_985_008_687_907_853_269_984_665_640_564_039_457_584_007_913_129_639_936;

  /// Instruction budget for swap loop: 30B of 40B limit, leaving 10B headroom
  /// for token transfers, fee lookups, and other post-swap work.
  public let SWAP_INSTR_BUDGET : Nat64 = 30_000_000_000;

  /// Pending swap expiry: 5 minutes in nanoseconds
  public let PENDING_SWAP_EXPIRY_NS : Int = 300_000_000_000;

  public let FEE_DENOMINATOR : Nat = 1_000_000;

  /// Wrapping addition mod 2^256 (matches Solidity uint256 overflow behavior)
  public func wrapAdd(a : Nat, b : Nat) : Nat {
    (a + b) % MOD256
  };

  /// Wrapping subtraction mod 2^256 (matches Solidity uint256 underflow behavior)
  public func wrapSub(a : Nat, b : Nat) : Nat {
    if (a >= b) { a - b } else { MOD256 - (b - a) }
  };

  /// FIX C2: Fee growth subtraction with wrapping semantics.
  /// Uniswap V3 fee accumulators intentionally wrap around uint256.
  /// In Motoko (unbounded Nat), we must explicitly simulate this wrapping.
  /// Use this for ALL fee growth calculations (feeGrowthGlobal - feeGrowthOutside).
  public func feeGrowthSub(a : Nat, b : Nat) : Nat {
    wrapSub(a % MOD256, b % MOD256)
  };

  /// Fee growth addition with wrapping semantics.
  public func feeGrowthAdd(a : Nat, b : Nat) : Nat {
    wrapAdd(a % MOD256, b % MOD256)
  };

  public type CLMMPool = {
    poolKey : Text;
    token0 : Text;
    token1 : Text;
    feePips : Nat;
    tickSpacing : Int;
    var sqrtPriceX96 : Nat;
    var currentTick : Int;
    var liquidity : Nat;
    var feeGrowthGlobal0X128 : Nat;
    var feeGrowthGlobal1X128 : Nat;
    var protocolFees0 : Nat;
    var protocolFees1 : Nat;
    protocolFeeDivisor : Nat;
    var totalPositions : Nat;
    createdAt : Int;
  };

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

  public type TickState = {
    var liquidityGross : Nat;
    var liquidityNet : Int;
    var feeGrowthOutside0X128 : Nat;
    var feeGrowthOutside1X128 : Nat;
    var initialized : Bool;
  };

  public type StableTickEntry = (Int, {
    liquidityGross : Nat;
    liquidityNet : Int;
    feeGrowthOutside0X128 : Nat;
    feeGrowthOutside1X128 : Nat;
    initialized : Bool;
  });

  public type CLMMPosition = {
    id : Nat;
    owner : Principal;
    poolKey : Text;
    tickLower : Int;
    tickUpper : Int;
    var liquidity : Nat;
    var feeGrowthInside0LastX128 : Nat;
    var feeGrowthInside1LastX128 : Nat;
    var tokensOwed0 : Nat;
    var tokensOwed1 : Nat;
    depositedToken0 : Nat;
    depositedToken1 : Nat;
    createdAt : Int;
    isStrategy : Bool;
    strategyRuleId : ?Nat;
  };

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

  public type SwapResult = {
    amountIn : Nat;
    amountOut : Nat;
    feeTotal : Nat;
    sqrtPriceX96After : Nat;
    tickAfter : Int;
    liquidityAfter : Nat;
    ticksCrossed : Nat;
  };

  /// Chunked swap: tracks in-progress swaps that span multiple IC messages.
  /// Tokens are pulled upfront; output sent when remaining == 0.
  public type PendingSwap = {
    caller : Principal;
    poolKey : Text;
    zeroForOne : Bool;
    exactInput : Bool;
    amountPulled : Nat;        // Total tokens pulled from user upfront
    var remaining : Nat;       // Input still to consume
    var totalIn : Nat;         // Accumulated amount consumed (excl fee in final calc)
    var totalOut : Nat;        // Accumulated output
    var totalFee : Nat;        // Accumulated fees
    minOut : Nat;              // Slippage protection — checked at END
    payToken : Text;
    receiveToken : Text;
    createdAt : Int;
  };

  /// Result for swaps that may complete across multiple chunks
  public type SwapResponse = {
    #complete : { amountIn : Nat; amountOut : Nat; fee : Nat };
    #pending : { swapId : Nat; chunksCompleted : Nat; currentOut : Nat; remaining : Nat };
  };

  public type LiquidityOffer = {
    positionId : Nat;
    provider : Text;
    tickLower : Int;
    tickUpper : Int;
    liquidity : Nat;
    feeRate : Nat;
    isActive : Bool;
  };

  public type MintResult = {
    positionId : Nat;
    liquidity : Nat;
    amount0 : Nat;
    amount1 : Nat;
  };

  public type BurnResult = {
    amount0 : Nat;
    amount1 : Nat;
    fees0 : Nat;
    fees1 : Nat;
  };

  public type CollectResult = {
    fees0 : Nat;
    fees1 : Nat;
  };

  public type StableCLMMState = {
    pools : [(Text, CLMMPoolInfo)];
    ticks : [(Text, [StableTickEntry])];
    positions : [StablePositionEntry];
    nextPositionId : Nat;
  };
};
