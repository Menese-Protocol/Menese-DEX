/// Settings.mo: every DAO setting with its default and hard bounds. The bounds are code, not settings:
/// a change outside them is refused by the validator and by the setter.

import Nat "mo:core/Nat";
import Array "mo:core/Array";
import Principal "mo:core/Principal";
import Text "mo:core/Text";
import Iter "mo:core/Iter";
import List "mo:core/List";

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
    // DAO fees (step G)
    feeSplitter : ?Principal;  // the MPV fee splitter the DAO's fees are sent to (null: kept in the DAO book)
    forwardSec : Nat;          // at most one forward per this many seconds
    forwardMinFees : Nat;      // a token is forwarded once the DAO holds at least this many of its ledger fees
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
    feeSplitter = null; forwardSec = 86_400; forwardMinFees = 100;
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
    switch (s.feeSplitter) { case (?c) { if (Principal.isAnonymous(c)) return ?"feeSplitter is anonymous" }; case null {} };
    if (s.forwardSec < 3_600 or s.forwardSec > 2_592_000) return ?"forwardSec 1 hour..30 days";
    if (s.forwardMinFees < 10 or s.forwardMinFees > 1_000_000) return ?"forwardMinFees 10..1000000";
    var i = 0;
    while (i < s.hubs.size()) { var j = i + 1; while (j < s.hubs.size()) { if (s.hubs[i] == s.hubs[j]) return ?"hubs repeat"; j += 1 }; i += 1 };
    null
  };


  /// A DAO change: a field left out keeps its value. Money fields go through dao_fee_settings (critical), the
  /// others through dao_settings; a change that mixes the two is refused by both.
  public type Change = {
    daoFeeDen : ?Nat;
    feeTiers : ?[Nat];
    tickCap : ?Nat;
    largeOrderBps : ?Nat;
    instantCapBps : ?Nat;
    roundSec : ?Nat;
    settingsDelaySec : ?Nat;
    callTimeoutSec : ?Nat;
    maxInFlightPerToken : ?Nat;
    maxPositionsPerOwner : ?Nat;
    maxOrdersPerRound : ?Nat;
    defaultDeadlineSec : ?Nat;
    claimAutoRetries : ?Nat;
    curveFeeBps : ?Nat;
    hubs : ?[Principal];
    launchQuote : ?Principal;
    graduationTarget : ?Nat;
    launchSupply : ?Nat;
    openingSec : ?Nat;
    openingMaxBps : ?Nat;
    creatorMaxBuyBps : ?Nat;
    creatorFeeBps : ?Nat;
    launchPoolFee : ?Nat;
    launchFee : ?Nat;
    launchCycles : ?Nat;
    launchController : ??Principal;
    feeSplitter : ??Principal;
    forwardSec : ?Nat;
    forwardMinFees : ?Nat;
    retentionSec : ?Nat; // held outside Settings (Exchange.mo, journal retention); a trading setting
  };

  public func merge(s : Settings, c : Change) : Settings = {
      daoFeeDen = switch (c.daoFeeDen) { case (?v) v; case null s.daoFeeDen };
      feeTiers = switch (c.feeTiers) { case (?v) v; case null s.feeTiers };
      tickCap = switch (c.tickCap) { case (?v) v; case null s.tickCap };
      largeOrderBps = switch (c.largeOrderBps) { case (?v) v; case null s.largeOrderBps };
      instantCapBps = switch (c.instantCapBps) { case (?v) v; case null s.instantCapBps };
      roundSec = switch (c.roundSec) { case (?v) v; case null s.roundSec };
      settingsDelaySec = switch (c.settingsDelaySec) { case (?v) v; case null s.settingsDelaySec };
      callTimeoutSec = switch (c.callTimeoutSec) { case (?v) v; case null s.callTimeoutSec };
      maxInFlightPerToken = switch (c.maxInFlightPerToken) { case (?v) v; case null s.maxInFlightPerToken };
      maxPositionsPerOwner = switch (c.maxPositionsPerOwner) { case (?v) v; case null s.maxPositionsPerOwner };
      maxOrdersPerRound = switch (c.maxOrdersPerRound) { case (?v) v; case null s.maxOrdersPerRound };
      defaultDeadlineSec = switch (c.defaultDeadlineSec) { case (?v) v; case null s.defaultDeadlineSec };
      claimAutoRetries = switch (c.claimAutoRetries) { case (?v) v; case null s.claimAutoRetries };
      curveFeeBps = switch (c.curveFeeBps) { case (?v) v; case null s.curveFeeBps };
      hubs = switch (c.hubs) { case (?v) v; case null s.hubs };
      launchQuote = switch (c.launchQuote) { case (?v) v; case null s.launchQuote };
      graduationTarget = switch (c.graduationTarget) { case (?v) v; case null s.graduationTarget };
      launchSupply = switch (c.launchSupply) { case (?v) v; case null s.launchSupply };
      openingSec = switch (c.openingSec) { case (?v) v; case null s.openingSec };
      openingMaxBps = switch (c.openingMaxBps) { case (?v) v; case null s.openingMaxBps };
      creatorMaxBuyBps = switch (c.creatorMaxBuyBps) { case (?v) v; case null s.creatorMaxBuyBps };
      creatorFeeBps = switch (c.creatorFeeBps) { case (?v) v; case null s.creatorFeeBps };
      launchPoolFee = switch (c.launchPoolFee) { case (?v) v; case null s.launchPoolFee };
      launchFee = switch (c.launchFee) { case (?v) v; case null s.launchFee };
      launchCycles = switch (c.launchCycles) { case (?v) v; case null s.launchCycles };
      launchController = switch (c.launchController) { case (?v) v; case null s.launchController };
      feeSplitter = switch (c.feeSplitter) { case (?v) v; case null s.feeSplitter };
      forwardSec = switch (c.forwardSec) { case (?v) v; case null s.forwardSec };
      forwardMinFees = switch (c.forwardMinFees) { case (?v) v; case null s.forwardMinFees };
  };

  public func isEmpty(c : Change) : Bool { c.daoFeeDen == null and c.feeTiers == null and c.tickCap == null and c.largeOrderBps == null and c.instantCapBps == null and c.roundSec == null and c.settingsDelaySec == null and c.callTimeoutSec == null and c.maxInFlightPerToken == null and c.maxPositionsPerOwner == null and c.maxOrdersPerRound == null and c.defaultDeadlineSec == null and c.claimAutoRetries == null and c.curveFeeBps == null and c.hubs == null and c.launchQuote == null and c.graduationTarget == null and c.launchSupply == null and c.openingSec == null and c.openingMaxBps == null and c.creatorMaxBuyBps == null and c.creatorFeeBps == null and c.launchPoolFee == null and c.launchFee == null and c.launchCycles == null and c.launchController == null and c.feeSplitter == null and c.forwardSec == null and c.forwardMinFees == null and c.retentionSec == null };
  public func hasMoney(c : Change) : Bool { c.daoFeeDen != null or c.feeTiers != null or c.settingsDelaySec != null or c.curveFeeBps != null or c.launchQuote != null or c.graduationTarget != null or c.launchSupply != null or c.creatorFeeBps != null or c.launchPoolFee != null or c.launchFee != null or c.launchCycles != null or c.launchController != null or c.feeSplitter != null };
  public func hasTrading(c : Change) : Bool { c.tickCap != null or c.largeOrderBps != null or c.instantCapBps != null or c.roundSec != null or c.callTimeoutSec != null or c.maxInFlightPerToken != null or c.maxPositionsPerOwner != null or c.maxOrdersPerRound != null or c.defaultDeadlineSec != null or c.claimAutoRetries != null or c.hubs != null or c.openingSec != null or c.openingMaxBps != null or c.creatorMaxBuyBps != null or c.forwardSec != null or c.forwardMinFees != null or c.retentionSec != null };

  func natsText(a : [Nat]) : Text { Text.join(Iter.map<Nat, Text>(a.values(), Nat.toText), ", ") };
  func prinsText(a : [Principal]) : Text { if (a.size() == 0) "none" else Text.join(Iter.map<Principal, Text>(a.values(), Principal.toText), ", ") };
  func optText(p : ?Principal) : Text { switch p { case (?x) Principal.toText(x); case null "none" } };

  /// The change in plain words, old value to new value, for the proposal.
  public func describe(s : Settings, c : Change) : Text {
    let parts = List.empty<Text>();
    switch (c.daoFeeDen) { case (?v) List.add(parts, "daoFeeDen " # Nat.toText(s.daoFeeDen) # " -> " # Nat.toText(v)); case null {} };
    switch (c.feeTiers) { case (?v) List.add(parts, "feeTiers " # natsText(s.feeTiers) # " -> " # natsText(v)); case null {} };
    switch (c.tickCap) { case (?v) List.add(parts, "tickCap " # Nat.toText(s.tickCap) # " -> " # Nat.toText(v)); case null {} };
    switch (c.largeOrderBps) { case (?v) List.add(parts, "largeOrderBps " # Nat.toText(s.largeOrderBps) # " -> " # Nat.toText(v)); case null {} };
    switch (c.instantCapBps) { case (?v) List.add(parts, "instantCapBps " # Nat.toText(s.instantCapBps) # " -> " # Nat.toText(v)); case null {} };
    switch (c.roundSec) { case (?v) List.add(parts, "roundSec " # Nat.toText(s.roundSec) # " -> " # Nat.toText(v)); case null {} };
    switch (c.settingsDelaySec) { case (?v) List.add(parts, "settingsDelaySec " # Nat.toText(s.settingsDelaySec) # " -> " # Nat.toText(v)); case null {} };
    switch (c.callTimeoutSec) { case (?v) List.add(parts, "callTimeoutSec " # Nat.toText(s.callTimeoutSec) # " -> " # Nat.toText(v)); case null {} };
    switch (c.maxInFlightPerToken) { case (?v) List.add(parts, "maxInFlightPerToken " # Nat.toText(s.maxInFlightPerToken) # " -> " # Nat.toText(v)); case null {} };
    switch (c.maxPositionsPerOwner) { case (?v) List.add(parts, "maxPositionsPerOwner " # Nat.toText(s.maxPositionsPerOwner) # " -> " # Nat.toText(v)); case null {} };
    switch (c.maxOrdersPerRound) { case (?v) List.add(parts, "maxOrdersPerRound " # Nat.toText(s.maxOrdersPerRound) # " -> " # Nat.toText(v)); case null {} };
    switch (c.defaultDeadlineSec) { case (?v) List.add(parts, "defaultDeadlineSec " # Nat.toText(s.defaultDeadlineSec) # " -> " # Nat.toText(v)); case null {} };
    switch (c.claimAutoRetries) { case (?v) List.add(parts, "claimAutoRetries " # Nat.toText(s.claimAutoRetries) # " -> " # Nat.toText(v)); case null {} };
    switch (c.curveFeeBps) { case (?v) List.add(parts, "curveFeeBps " # Nat.toText(s.curveFeeBps) # " -> " # Nat.toText(v)); case null {} };
    switch (c.hubs) { case (?v) List.add(parts, "hubs " # prinsText(s.hubs) # " -> " # prinsText(v)); case null {} };
    switch (c.launchQuote) { case (?v) List.add(parts, "launchQuote " # Principal.toText(s.launchQuote) # " -> " # Principal.toText(v)); case null {} };
    switch (c.graduationTarget) { case (?v) List.add(parts, "graduationTarget " # Nat.toText(s.graduationTarget) # " -> " # Nat.toText(v)); case null {} };
    switch (c.launchSupply) { case (?v) List.add(parts, "launchSupply " # Nat.toText(s.launchSupply) # " -> " # Nat.toText(v)); case null {} };
    switch (c.openingSec) { case (?v) List.add(parts, "openingSec " # Nat.toText(s.openingSec) # " -> " # Nat.toText(v)); case null {} };
    switch (c.openingMaxBps) { case (?v) List.add(parts, "openingMaxBps " # Nat.toText(s.openingMaxBps) # " -> " # Nat.toText(v)); case null {} };
    switch (c.creatorMaxBuyBps) { case (?v) List.add(parts, "creatorMaxBuyBps " # Nat.toText(s.creatorMaxBuyBps) # " -> " # Nat.toText(v)); case null {} };
    switch (c.creatorFeeBps) { case (?v) List.add(parts, "creatorFeeBps " # Nat.toText(s.creatorFeeBps) # " -> " # Nat.toText(v)); case null {} };
    switch (c.launchPoolFee) { case (?v) List.add(parts, "launchPoolFee " # Nat.toText(s.launchPoolFee) # " -> " # Nat.toText(v)); case null {} };
    switch (c.launchFee) { case (?v) List.add(parts, "launchFee " # Nat.toText(s.launchFee) # " -> " # Nat.toText(v)); case null {} };
    switch (c.launchCycles) { case (?v) List.add(parts, "launchCycles " # Nat.toText(s.launchCycles) # " -> " # Nat.toText(v)); case null {} };
    switch (c.launchController) { case (?v) List.add(parts, "launchController " # optText(s.launchController) # " -> " # optText(v)); case null {} };
    switch (c.feeSplitter) { case (?v) List.add(parts, "feeSplitter " # optText(s.feeSplitter) # " -> " # optText(v)); case null {} };
    switch (c.forwardSec) { case (?v) List.add(parts, "forwardSec " # Nat.toText(s.forwardSec) # " -> " # Nat.toText(v)); case null {} };
    switch (c.forwardMinFees) { case (?v) List.add(parts, "forwardMinFees " # Nat.toText(s.forwardMinFees) # " -> " # Nat.toText(v)); case null {} };
    Text.join(List.values(parts), "; ")
  };

  /// Journal retention: finished rows older than this are compacted. Default 7 days, bounds 1 to 90 days.
  public let RETENTION_DEFAULT : Nat = 604_800;
  public func retentionCheck(v : Nat) : ?Text { if (v < 86_400 or v > 7_776_000) ?"retentionSec 1 day..90 days" else null };

  public func hasTier(s : Settings, fee : Nat) : Bool { Array.find<Nat>(s.feeTiers, func(f) { f == fee }) != null };
};
