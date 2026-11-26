/// Settings.mo: every DAO setting with its default and hard bounds. The bounds are code, not settings:
/// a change outside them is refused by the validator and by the setter.

import Nat "mo:core/Nat";
import Array "mo:core/Array";
import Principal "mo:core/Principal";

module {

  public type Settings = {
    daoFeeDen : Nat;          // DAO part of each pool fee = fee / daoFeeDen; 0 = none (decision 4)
    feeTiers : [Nat];         // fee levels open for new pools, pips (decision 4)
    tickCap : Nat;            // most initialized ticks one hop may cross
    largeOrderBps : Nat;      // price move that makes an order large (decision 12)
    instantCapBps : Nat;      // most price move by instant swaps within one round
    roundSec : Nat;           // round length, seconds (decision 12)
    settingsDelaySec : Nat;   // adopted setting takes effect after this delay (decision 8)
    callTimeoutSec : Nat;     // bounded wait for ledger calls
    maxInFlightPerToken : Nat;
    maxPositionsPerOwner : Nat;
    maxOrdersPerRound : Nat;
    defaultDeadlineSec : Nat;
    claimAutoRetries : Nat;
    curveFeeBps : Nat;        // launch curve fee (decision 11)
    hubs : [Principal];       // hub tokens for routing, by ledger id (at most 6)
    // launches (decisions 10 and 11)
    launchQuote : Principal;  // quote token of every launch curve, by ledger id
    graduationTarget : Nat;   // real quote raised when the curve sells out (quote units)
    launchSupply : Nat;       // total supply of a launch token (S on the curve + L to the pool)
    openingSec : Nat;         // length of the same-rate opening round
    openingMaxBps : Nat;      // the opening round buys at most this share of S
    creatorMaxBuyBps : Nat;   // the creator buys at most this share of S, in the opening round only
    creatorFeeBps : Nat;      // creator's share of the locked pool's trading fees
    launchPoolFee : Nat;      // fee level of the graduation pool
    launchFee : Nat;          // paid by the creator, in the quote token, to the DAO
    launchCycles : Nat;       // cycles given to each new ledger
    launchController : ?Principal; // controller and ICRC-ME admin of launch ledgers (null: governance)
  };

  public func defaults() : Settings = {
    daoFeeDen = 6; feeTiers = [500, 3000, 10000]; tickCap = 200; largeOrderBps = 100; instantCapBps = 100;
    roundSec = 15; settingsDelaySec = 172_800; callTimeoutSec = 120; maxInFlightPerToken = 100;
    maxPositionsPerOwner = 500; maxOrdersPerRound = 200; defaultDeadlineSec = 600; claimAutoRetries = 8; curveFeeBps = 100;
    // ICP, ckUSDC, ckBTC, MENES ledgers
    hubs = [
      Principal.fromText("ryjl3-tyaaa-aaaaa-aaaba-cai"), Principal.fromText("xevnm-gaaaa-aaaar-qafnq-cai"),
      Principal.fromText("mxzaz-hqaaa-aaaar-qaada-cai"), Principal.fromText("drgmr-ayaaa-aaaab-aereq-cai"),
    ];
    launchQuote = Principal.fromText("ryjl3-tyaaa-aaaaa-aaaba-cai");
    graduationTarget = 100_000_000_000; launchSupply = 100_000_000_000_000_000; openingSec = 60; openingMaxBps = 5000;
    creatorMaxBuyBps = 300; creatorFeeBps = 5000; launchPoolFee = 10000; launchFee = 1_000_000_000;
    launchCycles = 2_000_000_000_000; launchController = null;
  };

  /// Hard bounds. A value outside them can never be set.
  public func check(s : Settings) : ?Text {
    if (not (s.daoFeeDen == 0 or (s.daoFeeDen >= 4 and s.daoFeeDen <= 10))) return ?"daoFeeDen must be 0 or 4..10";
    if (s.feeTiers.size() == 0) return ?"at least one fee tier";
    for (f in s.feeTiers.values()) { if (f != 500 and f != 3000 and f != 10000) return ?"fee tiers: 500, 3000, 10000" };
    if (s.tickCap < 10 or s.tickCap > 500) return ?"tickCap 10..500";
    if (s.largeOrderBps < 10 or s.largeOrderBps > 1000) return ?"largeOrderBps 10..1000";
    if (s.instantCapBps < 10 or s.instantCapBps > 1000) return ?"instantCapBps 10..1000";
    if (s.roundSec < 3 or s.roundSec > 300) return ?"roundSec 3..300";
    if (s.settingsDelaySec < 3_600 or s.settingsDelaySec > 1_209_600) return ?"settingsDelaySec 1 hour..14 days";
    if (s.callTimeoutSec < 10 or s.callTimeoutSec > 300) return ?"callTimeoutSec 10..300";
    if (s.maxInFlightPerToken < 1 or s.maxInFlightPerToken > 1000) return ?"maxInFlightPerToken 1..1000";
    if (s.maxPositionsPerOwner < 1 or s.maxPositionsPerOwner > 5000) return ?"maxPositionsPerOwner 1..5000";
    if (s.maxOrdersPerRound < 1 or s.maxOrdersPerRound > 1000) return ?"maxOrdersPerRound 1..1000";
    if (s.defaultDeadlineSec < 30 or s.defaultDeadlineSec > 86_400) return ?"defaultDeadlineSec 30..86400";
    if (s.claimAutoRetries > 100) return ?"claimAutoRetries 0..100";
    if (s.curveFeeBps < 10 or s.curveFeeBps > 200) return ?"curveFeeBps 10..200";
    if (s.hubs.size() > 6) return ?"at most 6 hubs";
    if (s.graduationTarget < 10_000_000_000 or s.graduationTarget > 10_000_000_000_000) return ?"graduationTarget 100..100000 (8 decimals)";
    if (s.launchSupply < 100_000_000_000_000 or s.launchSupply > 100_000_000_000_000_000_000) return ?"launchSupply 10^6..10^12 tokens (8 decimals)";
    if (s.openingSec < 10 or s.openingSec > 600) return ?"openingSec 10..600";
    if (s.openingMaxBps < 100 or s.openingMaxBps > 9000) return ?"openingMaxBps 100..9000";
    if (s.creatorMaxBuyBps > 1000) return ?"creatorMaxBuyBps 0..1000";
    if (s.creatorMaxBuyBps > s.openingMaxBps) return ?"creator cap above the opening cap";
    if (s.creatorFeeBps > 10_000) return ?"creatorFeeBps 0..10000";
    if (s.launchPoolFee != 500 and s.launchPoolFee != 3000 and s.launchPoolFee != 10000) return ?"launchPoolFee: 500, 3000, 10000";
    if (s.launchFee < 100_000_000 or s.launchFee > 100_000_000_000) return ?"launchFee 1..1000 (8 decimals)";
    if (s.launchCycles < 500_000_000_000 or s.launchCycles > 10_000_000_000_000) return ?"launchCycles 0.5T..10T";
    switch (s.launchController) { case (?c) { if (Principal.isAnonymous(c)) return ?"launchController is anonymous" }; case null {} };
    var i = 0;
    while (i < s.hubs.size()) { var j = i + 1; while (j < s.hubs.size()) { if (s.hubs[i] == s.hubs[j]) return ?"hubs repeat"; j += 1 }; i += 1 };
    null
  };

  public func hasTier(s : Settings, fee : Nat) : Bool { Array.find<Nat>(s.feeTiers, func(f) { f == fee }) != null };
};
