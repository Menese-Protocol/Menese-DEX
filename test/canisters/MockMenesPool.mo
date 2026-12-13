/// A stand-in for the MENES/ICP pool (dwtki), for test/py/pool_open_fee.py: getPoolInfo with the live pool's whole
/// PoolInfo record (2026-12-13 interface), its reserves and pause set by the test.
persistent actor MockMenesPool {
  var icpReserve = 0;
  var menesReserve = 0;
  var paused = false;

  public func set(icp : Nat, menes : Nat, p : Bool) : async () { icpReserve := icp; menesReserve := menes; paused := p };

  public query func getPoolInfo() : async {
    baseBuyFeeBps : Nat;
    baseSellFeeBps : Nat;
    floorPriceMicroUsd : Nat;
    icpReserve : Nat;
    menesPriceMicroUsd : Nat;
    menesReserve : Nat;
    paused : Bool;
    protocolFeeIcp : Nat;
    protocolFeeMenes : Nat;
    totalLpSupply : Nat;
    totalSwapCount : Nat;
    totalVolumeIcp : Nat;
    totalVolumeMenes : Nat;
    treasuryIcp : Nat;
    treasuryMenes : Nat;
  } {
    {
      baseBuyFeeBps = 30;
      baseSellFeeBps = 30;
      floorPriceMicroUsd = 35_000;
      icpReserve;
      menesPriceMicroUsd = 999_999_999; // never read by the exchange: its own ICP price is set from outside
      menesReserve;
      paused;
      protocolFeeIcp = 0;
      protocolFeeMenes = 0;
      totalLpSupply = 0;
      totalSwapCount = 0;
      totalVolumeIcp = 0;
      totalVolumeMenes = 0;
      treasuryIcp = 0;
      treasuryMenes = 0;
    };
  };
};
