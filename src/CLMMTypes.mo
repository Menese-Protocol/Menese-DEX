import Principal "mo:core/Principal";

module {

  public let Q128 : Nat = 340_282_366_920_938_463_463_374_607_431_768_211_456;

  public let MOD256 : Nat = 115_792_089_237_316_195_423_570_985_008_687_907_853_269_984_665_640_564_039_457_584_007_913_129_639_936;

  public let MAX_TICK_CROSSINGS : Nat = 20;

  public let FEE_DENOMINATOR : Nat = 1_000_000;

  public func wrapAdd(a : Nat, b : Nat) : Nat {
    (a + b) % MOD256
  };

  public func wrapSub(a : Nat, b : Nat) : Nat {
    if (a >= b) { a - b } else { MOD256 - (b - a) }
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
