/// Settings.mo: every DAO setting with its default and hard bounds. The bounds are code, not settings:
/// a change outside them is refused by the validator and by the setter.

import Nat "mo:core/Nat";
import Array "mo:core/Array";
import Principal "mo:core/Principal";
import Text "mo:core/Text";
import Iter "mo:core/Iter";
import List "mo:core/List";
import Blob "mo:core/Blob";
import Nat8 "mo:core/Nat8";

module {

  public type Settings = {
    daoFeeDen : Nat; // DAO part of each pool fee = fee / daoFeeDen; 0 = none (decision 4)
    feeTiers : [Nat]; // fee levels open for new pools, pips (decision 4)
    tickCap : Nat; // most initialized ticks one hop may cross
    largeOrderBps : Nat; // retired 2026-12-13: a large order is set by Rounds.roundEntryBps; kept so the stored record keeps its type, never read, and a change naming it is refused
    instantCapBps : Nat; // most price move by instant swaps within one round
    roundSec : Nat; // round length, seconds (decision 12)
    settingsDelaySec : Nat; // adopted setting takes effect after this delay (decision 8)
    callTimeoutSec : Nat; // bounded wait for ledger calls
    maxInFlightPerToken : Nat;
    maxPositionsPerOwner : Nat;
    maxOrdersPerRound : Nat;
    defaultDeadlineSec : Nat;
    claimAutoRetries : Nat;
    curveFeeBps : Nat; // launch curve fee (decision 11)
    hubs : [Principal]; // hub tokens for routing, by ledger id (at most 6)
    // Launches (decisions 10 and 11).
    launchQuote : Principal; // quote token of every launch curve, by ledger id
    graduationTarget : Nat; // real quote raised when the curve sells out (quote units)
    launchSupply : Nat; // total supply of a launch token (S on the curve + L to the pool)
    openingSec : Nat; // length of the same-rate opening round
    openingMaxBps : Nat; // the opening round buys at most this share of S
    creatorMaxBuyBps : Nat; // the creator buys at most this share of S, in the opening round only
    creatorFeeBps : Nat; // creator's share of the locked pool's trading fees
    launchPoolFee : Nat; // fee level of the graduation pool
    launchFee : Nat; // paid by the creator, in the quote token, to the DAO
    launchCycles : Nat; // cycles given to each new ledger
    launchController : ?Principal; // controller and ICRC-ME admin of launch ledgers (null: governance)
    // DAO fees.
    feeSplitter : ?Principal; // the MPV fee splitter the DAO's fees are sent to (null: kept in the DAO book)
    forwardSec : Nat; // at most one forward per this many seconds
    forwardMinFees : Nat; // a token is forwarded once the DAO holds at least this many of its ledger fees
  };

  public func defaults() : Settings = {
    daoFeeDen = 5;
    feeTiers = [500, 3000, 10000];
    tickCap = 200;
    largeOrderBps = 500;
    instantCapBps = 100;
    roundSec = 15;
    settingsDelaySec = 172_800;
    callTimeoutSec = 120;
    maxInFlightPerToken = 100;
    maxPositionsPerOwner = 500;
    maxOrdersPerRound = 200;
    defaultDeadlineSec = 600;
    claimAutoRetries = 8;
    curveFeeBps = 100;
    // ICP, ckUSDC, ckBTC, MENES ledgers.
    hubs = [
      Principal.fromText("ryjl3-tyaaa-aaaaa-aaaba-cai"),
      Principal.fromText("xevnm-gaaaa-aaaar-qafnq-cai"),
      Principal.fromText("mxzaz-hqaaa-aaaar-qaada-cai"),
      Principal.fromText("drgmr-ayaaa-aaaab-aereq-cai"),
    ];
    launchQuote = Principal.fromText("ryjl3-tyaaa-aaaaa-aaaba-cai");
    graduationTarget = 100_000_000_000;
    launchSupply = 100_000_000_000_000_000;
    openingSec = 60;
    openingMaxBps = 5000;
    creatorMaxBuyBps = 300;
    creatorFeeBps = 5000;
    launchPoolFee = 10000;
    launchFee = 1_000_000_000;
    launchCycles = 2_000_000_000_000;
    launchController = null;
    feeSplitter = null;
    forwardSec = 86_400;
    forwardMinFees = 100;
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
    switch (s.launchController) {
      case (?c) {
        if (Principal.isAnonymous(c)) return ?"launchController is anonymous";
        if (c == Principal.fromText("aaaaa-aa")) return ?"launchController may not be the management canister";
      };
      case null {};
    };
    switch (s.feeSplitter) {
      case (?c) { if (Principal.isAnonymous(c)) return ?"feeSplitter is anonymous" };
      case null {};
    };
    if (s.forwardSec < 3_600 or s.forwardSec > 2_592_000) return ?"forwardSec 1 hour..30 days";
    if (s.forwardMinFees < 10 or s.forwardMinFees > 1_000_000) return ?"forwardMinFees 10..1000000";
    var i = 0;
    while (i < s.hubs.size()) {
      var j = i + 1;
      while (j < s.hubs.size()) { if (s.hubs[i] == s.hubs[j]) return ?"hubs repeat"; j += 1 };
      i += 1;
    };
    null;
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
    routePlans : ?Nat; // held outside Settings (Exchange.mo, route search); a trading setting
    cyclesReserve : ?Nat; // held outside Settings (Exchange.mo, the cycles floor); a trading setting
    standingCheckBudget : ?Nat; // held outside Settings (Exchange.mo, the standing check); a trading setting
    snsRoot : ??Principal; // held outside Settings (Exchange.mo, launch control); a money setting; ?null unsets it
    maxLauncherShareBps : ?Nat; // held outside Settings (Exchange.mo, launcher shares); a money setting
    historyArchiveBytes : ?Nat; // held outside Settings (Exchange.mo, kept price history); a money setting (archives spend cycles)
    maxLaunchListingsPerDay : ?Nat; // held outside Settings (Exchange.mo, listing by launchers); a money setting
    maxReserveSec : ?Nat; // held outside Settings (Exchange.mo, reservations); a money setting
    upgradeNoticeSec : ?Nat; // held outside Settings (Exchange.mo, upgradeNotice); a money setting
    // Standing orders, held outside Settings (Standing below): standingFeeBps is a money setting, the rest trading.
    standingFeeBps : ?Nat;
    standingAvgWindowSec : ?Nat;
    maxStandingPerOwner : ?Nat;
    maxStandingPerPool : ?Nat;
    standingMinIntervalSec : ?Nat;
    standingMaxLifeSec : ?Nat;
    standingExecPerCheck : ?Nat;
    ledgerModules : ?[LedgerModule]; // held outside Settings (Exchange.mo, ledgerModules); a money setting
    // Opening a pool, held outside Settings (PoolOpen below): all money settings.
    poolFeeToken : ??Principal;
    poolOpenFeeUsd : ?Nat;
    poolFeeWindowSec : ?Nat;
    poolFeeMinDepthUsd : ?Nat;
    poolFeeMenesFallback : ?Nat;
    poolFeeMenesMin : ?Nat;
    poolFeeMenesMax : ?Nat;
    dollarCoins : ?[Principal];
    feedAssets : ?[FeedAsset];
    xrc : ??Principal;
    menesIcpPool : ??Principal;
    priceMaxAgeSec : ?Nat;
    poolOpenMinUsd : ?Nat;
    routeMinUsd : ?Nat;
    // Large orders and their rounds, held outside Settings (Rounds below): trading settings.
    roundEntryBps : ?Nat;
    maxRounds : ?Nat;
  };

  public func merge(s : Settings, c : Change) : Settings = {
    daoFeeDen = switch (c.daoFeeDen) {
      case (?v) v;
      case null s.daoFeeDen;
    };
    feeTiers = switch (c.feeTiers) {
      case (?v) v;
      case null s.feeTiers;
    };
    tickCap = switch (c.tickCap) {
      case (?v) v;
      case null s.tickCap;
    };
    largeOrderBps = switch (c.largeOrderBps) {
      case (?v) v;
      case null s.largeOrderBps;
    };
    instantCapBps = switch (c.instantCapBps) {
      case (?v) v;
      case null s.instantCapBps;
    };
    roundSec = switch (c.roundSec) {
      case (?v) v;
      case null s.roundSec;
    };
    settingsDelaySec = switch (c.settingsDelaySec) {
      case (?v) v;
      case null s.settingsDelaySec;
    };
    callTimeoutSec = switch (c.callTimeoutSec) {
      case (?v) v;
      case null s.callTimeoutSec;
    };
    maxInFlightPerToken = switch (c.maxInFlightPerToken) {
      case (?v) v;
      case null s.maxInFlightPerToken;
    };
    maxPositionsPerOwner = switch (c.maxPositionsPerOwner) {
      case (?v) v;
      case null s.maxPositionsPerOwner;
    };
    maxOrdersPerRound = switch (c.maxOrdersPerRound) {
      case (?v) v;
      case null s.maxOrdersPerRound;
    };
    defaultDeadlineSec = switch (c.defaultDeadlineSec) {
      case (?v) v;
      case null s.defaultDeadlineSec;
    };
    claimAutoRetries = switch (c.claimAutoRetries) {
      case (?v) v;
      case null s.claimAutoRetries;
    };
    curveFeeBps = switch (c.curveFeeBps) {
      case (?v) v;
      case null s.curveFeeBps;
    };
    hubs = switch (c.hubs) {
      case (?v) v;
      case null s.hubs;
    };
    launchQuote = switch (c.launchQuote) {
      case (?v) v;
      case null s.launchQuote;
    };
    graduationTarget = switch (c.graduationTarget) {
      case (?v) v;
      case null s.graduationTarget;
    };
    launchSupply = switch (c.launchSupply) {
      case (?v) v;
      case null s.launchSupply;
    };
    openingSec = switch (c.openingSec) {
      case (?v) v;
      case null s.openingSec;
    };
    openingMaxBps = switch (c.openingMaxBps) {
      case (?v) v;
      case null s.openingMaxBps;
    };
    creatorMaxBuyBps = switch (c.creatorMaxBuyBps) {
      case (?v) v;
      case null s.creatorMaxBuyBps;
    };
    creatorFeeBps = switch (c.creatorFeeBps) {
      case (?v) v;
      case null s.creatorFeeBps;
    };
    launchPoolFee = switch (c.launchPoolFee) {
      case (?v) v;
      case null s.launchPoolFee;
    };
    launchFee = switch (c.launchFee) {
      case (?v) v;
      case null s.launchFee;
    };
    launchCycles = switch (c.launchCycles) {
      case (?v) v;
      case null s.launchCycles;
    };
    launchController = switch (c.launchController) {
      case (?v) v;
      case null s.launchController;
    };
    feeSplitter = switch (c.feeSplitter) {
      case (?v) v;
      case null s.feeSplitter;
    };
    forwardSec = switch (c.forwardSec) {
      case (?v) v;
      case null s.forwardSec;
    };
    forwardMinFees = switch (c.forwardMinFees) {
      case (?v) v;
      case null s.forwardMinFees;
    };
  };

  public func isEmpty(c : Change) : Bool {
    c.daoFeeDen == null and c.feeTiers == null and c.tickCap == null and c.largeOrderBps == null and c.instantCapBps == null and c.roundSec == null and c.settingsDelaySec == null and c.callTimeoutSec == null and c.maxInFlightPerToken == null and c.maxPositionsPerOwner == null and c.maxOrdersPerRound == null and c.defaultDeadlineSec == null and c.claimAutoRetries == null and c.curveFeeBps == null and c.hubs == null and c.launchQuote == null and c.graduationTarget == null and c.launchSupply == null and c.openingSec == null and c.openingMaxBps == null and c.creatorMaxBuyBps == null and c.creatorFeeBps == null and c.launchPoolFee == null and c.launchFee == null and c.launchCycles == null and c.launchController == null and c.feeSplitter == null and c.forwardSec == null and c.forwardMinFees == null and c.retentionSec == null and c.routePlans == null and c.cyclesReserve == null and c.standingCheckBudget == null and c.snsRoot == null and c.maxLauncherShareBps == null and c.historyArchiveBytes == null and c.maxLaunchListingsPerDay == null and c.maxReserveSec == null and c.upgradeNoticeSec == null and not standingChanged(c) and not modulesChanged(c) and not poolOpenChanged(c) and not roundsChanged(c)
  };
  public func hasMoney(c : Change) : Bool {
    c.daoFeeDen != null or c.feeTiers != null or c.settingsDelaySec != null or c.curveFeeBps != null or c.launchQuote != null or c.graduationTarget != null or c.launchSupply != null or c.creatorFeeBps != null or c.launchPoolFee != null or c.launchFee != null or c.launchCycles != null or c.launchController != null or c.snsRoot != null or c.maxLauncherShareBps != null or c.historyArchiveBytes != null or c.maxLaunchListingsPerDay != null or c.maxReserveSec != null or c.upgradeNoticeSec != null or c.feeSplitter != null or c.standingFeeBps != null or modulesChanged(c) or poolOpenChanged(c);
  };
  public func hasTrading(c : Change) : Bool {
    c.tickCap != null or c.largeOrderBps != null or c.instantCapBps != null or c.roundSec != null or c.callTimeoutSec != null or c.maxInFlightPerToken != null or c.maxPositionsPerOwner != null or c.maxOrdersPerRound != null or c.defaultDeadlineSec != null or c.claimAutoRetries != null or c.hubs != null or c.openingSec != null or c.openingMaxBps != null or c.creatorMaxBuyBps != null or c.forwardSec != null or c.forwardMinFees != null or c.retentionSec != null or c.routePlans != null or c.cyclesReserve != null or c.standingCheckBudget != null or c.standingAvgWindowSec != null or c.maxStandingPerOwner != null or c.maxStandingPerPool != null or c.standingMinIntervalSec != null or c.standingMaxLifeSec != null or c.standingExecPerCheck != null or roundsChanged(c);
  };

  func natsText(a : [Nat]) : Text { Text.join(Iter.map<Nat, Text>(a.values(), Nat.toText), ", ") };
  func prinsText(a : [Principal]) : Text {
    if (a.size() == 0) "none" else Text.join(Iter.map<Principal, Text>(a.values(), Principal.toText), ", ");
  };
  func optText(p : ?Principal) : Text { switch p {
    case (?x) Principal.toText(x);
    case null "none";
  } };

  /// The change in plain words, old value to new value, for the proposal.
  public func describe(s : Settings, c : Change) : Text {
    let parts = List.empty<Text>();
    switch (c.daoFeeDen) {
      case (?v) List.add(parts, "daoFeeDen " # Nat.toText(s.daoFeeDen) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.feeTiers) {
      case (?v) List.add(parts, "feeTiers " # natsText(s.feeTiers) # " -> " # natsText(v));
      case null {};
    };
    switch (c.tickCap) {
      case (?v) List.add(parts, "tickCap " # Nat.toText(s.tickCap) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.largeOrderBps) {
      case (?v) List.add(parts, "largeOrderBps " # Nat.toText(s.largeOrderBps) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.instantCapBps) {
      case (?v) List.add(parts, "instantCapBps " # Nat.toText(s.instantCapBps) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.roundSec) {
      case (?v) List.add(parts, "roundSec " # Nat.toText(s.roundSec) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.settingsDelaySec) {
      case (?v) List.add(parts, "settingsDelaySec " # Nat.toText(s.settingsDelaySec) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.callTimeoutSec) {
      case (?v) List.add(parts, "callTimeoutSec " # Nat.toText(s.callTimeoutSec) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.maxInFlightPerToken) {
      case (?v) List.add(parts, "maxInFlightPerToken " # Nat.toText(s.maxInFlightPerToken) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.maxPositionsPerOwner) {
      case (?v) List.add(parts, "maxPositionsPerOwner " # Nat.toText(s.maxPositionsPerOwner) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.maxOrdersPerRound) {
      case (?v) List.add(parts, "maxOrdersPerRound " # Nat.toText(s.maxOrdersPerRound) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.defaultDeadlineSec) {
      case (?v) List.add(parts, "defaultDeadlineSec " # Nat.toText(s.defaultDeadlineSec) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.claimAutoRetries) {
      case (?v) List.add(parts, "claimAutoRetries " # Nat.toText(s.claimAutoRetries) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.curveFeeBps) {
      case (?v) List.add(parts, "curveFeeBps " # Nat.toText(s.curveFeeBps) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.hubs) {
      case (?v) List.add(parts, "hubs " # prinsText(s.hubs) # " -> " # prinsText(v));
      case null {}
    };
    switch (c.launchQuote) {
      case (?v) List.add(parts, "launchQuote " # Principal.toText(s.launchQuote) # " -> " # Principal.toText(v));
      case null {};
    };
    switch (c.graduationTarget) {
      case (?v) List.add(parts, "graduationTarget " # Nat.toText(s.graduationTarget) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.launchSupply) {
      case (?v) List.add(parts, "launchSupply " # Nat.toText(s.launchSupply) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.openingSec) {
      case (?v) List.add(parts, "openingSec " # Nat.toText(s.openingSec) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.openingMaxBps) {
      case (?v) List.add(parts, "openingMaxBps " # Nat.toText(s.openingMaxBps) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.creatorMaxBuyBps) {
      case (?v) List.add(parts, "creatorMaxBuyBps " # Nat.toText(s.creatorMaxBuyBps) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.creatorFeeBps) {
      case (?v) List.add(parts, "creatorFeeBps " # Nat.toText(s.creatorFeeBps) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.launchPoolFee) {
      case (?v) List.add(parts, "launchPoolFee " # Nat.toText(s.launchPoolFee) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.launchFee) {
      case (?v) List.add(parts, "launchFee " # Nat.toText(s.launchFee) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.launchCycles) {
      case (?v) List.add(parts, "launchCycles " # Nat.toText(s.launchCycles) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.launchController) {
      case (?v) List.add(parts, "launchController " # optText(s.launchController) # " -> " # optText(v));
      case null {};
    };
    switch (c.feeSplitter) {
      case (?v) List.add(parts, "feeSplitter " # optText(s.feeSplitter) # " -> " # optText(v));
      case null {};
    };
    switch (c.forwardSec) {
      case (?v) List.add(parts, "forwardSec " # Nat.toText(s.forwardSec) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.forwardMinFees) {
      case (?v) List.add(parts, "forwardMinFees " # Nat.toText(s.forwardMinFees) # " -> " # Nat.toText(v));
      case null {};
    };
    Text.join(List.values(parts), "; ");
  };

  /// Journal retention: finished rows older than this are compacted. Default 7 days, bounds 1 to 90 days.
  public let RETENTION_DEFAULT : Nat = 604_800;
  public func retentionCheck(v : Nat) : ?Text {
    if (v < 86_400 or v > 7_776_000) ?"retentionSec 1 day..90 days" else null;
  };

  /// Route search: how many of the best-ranked candidate routes an unrouted swap plans exactly. Default 8, bounds 1
  /// to 32. Kept beside Settings, as retentionSec is, so the persistent Settings type does not change.
  public let ROUTE_PLANS_DEFAULT : Nat = 8;
  public func routePlansCheck(v : Nat) : ?Text { if (v < 1 or v > 32) ?"routePlans 1..32" else null };
  /// The cycles floor (Exchange.mo): no optional spend takes the balance under it, and under it no entry is taken.
  /// 1 TC. Under it, withdrawals, cancels and claims still pay, each in its own message;
  /// the passes' retries start again from about the floor (Exchange.mo SWEEP_HEADROOM; test/py/entries_while_busy.py).
  public let CYCLES_RESERVE_DEFAULT : Nat = 1_000_000_000_000;
  /// The standing check's work budget, instructions per check: a fifth of a message's limit.
  public let STANDING_CHECK_BUDGET_DEFAULT : Nat = 8_000_000_000;
  /// The exchange's SNS root (Exchange.mo, launch control): not anonymous, not the management canister.
  public func snsRootCheck(v : ?Principal) : ?Text {
    switch v {
      case (?p) {
        if (Principal.isAnonymous(p)) return ?"snsRoot is anonymous";
        if (p == Principal.fromText("aaaaa-aa")) return ?"snsRoot may not be the management canister";
        null;
      };
      case null null;
    };
  };
  /// The cap on a launcher's share of a pool's DAO part (Exchange.mo, launcher shares): half of it by default.
  public let MAX_LAUNCHER_SHARE_BPS_DEFAULT : Nat = 5_000;
  /// The swap log's size in the exchange above which its oldest pages move to an archive canister: 4 GiB.
  public let HISTORY_ARCHIVE_BYTES_DEFAULT : Nat = 4_294_967_296;
  public func historyArchiveBytesCheck(v : Nat) : ?Text {
    if (v < 131_072 or v > 1_099_511_627_776) ?"historyArchiveBytes 131072..1099511627776" else null;
  };
  public func maxLauncherShareBpsCheck(v : Nat) : ?Text {
    if (v > 10_000) ?"maxLauncherShareBps 0..10000" else null;
  };
  /// The listings each launcher may make in any 24 hours (Exchange.mo, listing by launchers): 10 by default.
  public let MAX_LAUNCH_LISTINGS_PER_DAY_DEFAULT : Nat = 10;
  public func maxLaunchListingsPerDayCheck(v : Nat) : ?Text {
    if (v < 1 or v > 100) ?"maxLaunchListingsPerDay 1..100" else null;
  };
  /// The longest reservation of a new token's first pools (Exchange.mo, reservations): 7 days by default.
  public let MAX_RESERVE_SEC_DEFAULT : Nat = 604_800;
  public func maxReserveSecCheck(v : Nat) : ?Text {
    if (v < 3_600 or v > 2_592_000) ?"maxReserveSec 3600..2592000 (1 hour to 30 days)" else null;
  };
  /// The notice before an upgrade may be installed (Exchange.mo, upgradeNotice): 7 days by default.
  public let UPGRADE_NOTICE_SEC_DEFAULT : Nat = 604_800;
  public func upgradeNoticeSecCheck(v : Nat) : ?Text {
    if (v < 259_200 or v > 1_209_600) ?"upgradeNoticeSec 259200..1209600 (3 to 14 days)" else null;
  };
  public func standingCheckBudgetCheck(v : Nat) : ?Text {
    if (v < 1_000_000_000 or v > 20_000_000_000) ?"standingCheckBudget 1e9..20e9" else null;
  };
  public func cyclesReserveCheck(v : Nat) : ?Text {
    if (v < 1_000_000_000_000 or v > 1_000_000_000_000_000) ?"cyclesReserve 1T..1000T" else null;
  };

  /// Standing orders: kept beside Settings, as retentionSec is, so the persistent Settings type
  /// does not change. Changed through the same doors and effective after the same delay.
  public type Standing = {
    standingFeeBps : Nat; // execution fee, of the executed input, to the DAO book
    standingAvgWindowSec : Nat; // the average price's window
    maxStandingPerOwner : Nat; // open standing orders per owner
    maxStandingPerPool : Nat; // open standing orders per pool
    standingMinIntervalSec : Nat; // shortest DCA interval
    standingMaxLifeSec : Nat; // longest life of an order
    standingExecPerCheck : Nat; // executions started per check
  };

  public func standingDefaults() : Standing = {
    standingFeeBps = 10;
    standingAvgWindowSec = 300;
    maxStandingPerOwner = 50;
    maxStandingPerPool = 2_000;
    standingMinIntervalSec = 3_600;
    standingMaxLifeSec = 7_776_000;
    standingExecPerCheck = 50;
  };

  /// Hard bounds of the standing settings.
  public func standingCheck(s : Standing) : ?Text {
    if (s.standingFeeBps > 100) return ?"standingFeeBps 0..100";
    if (s.standingAvgWindowSec < 60 or s.standingAvgWindowSec > 3_600) return ?"standingAvgWindowSec 60..3600";
    if (s.maxStandingPerOwner < 1 or s.maxStandingPerOwner > 500) return ?"maxStandingPerOwner 1..500";
    if (s.maxStandingPerPool < 10 or s.maxStandingPerPool > 10_000) return ?"maxStandingPerPool 10..10000";
    if (s.standingMinIntervalSec < 300 or s.standingMinIntervalSec > 2_592_000) return ?"standingMinIntervalSec 300..2592000";
    if (s.standingMaxLifeSec < 86_400 or s.standingMaxLifeSec > 31_536_000) return ?"standingMaxLifeSec 1 day..365 days";
    if (s.standingExecPerCheck < 1 or s.standingExecPerCheck > 500) return ?"standingExecPerCheck 1..500";
    null;
  };

  public func standingChanged(c : Change) : Bool {
    c.standingFeeBps != null or c.standingAvgWindowSec != null or c.maxStandingPerOwner != null or c.maxStandingPerPool != null or c.standingMinIntervalSec != null or c.standingMaxLifeSec != null or c.standingExecPerCheck != null;
  };

  public func standingMerge(s : Standing, c : Change) : Standing = {
    standingFeeBps = switch (c.standingFeeBps) {
      case (?v) v;
      case null s.standingFeeBps;
    };
    standingAvgWindowSec = switch (c.standingAvgWindowSec) {
      case (?v) v;
      case null s.standingAvgWindowSec;
    };
    maxStandingPerOwner = switch (c.maxStandingPerOwner) {
      case (?v) v;
      case null s.maxStandingPerOwner;
    };
    maxStandingPerPool = switch (c.maxStandingPerPool) {
      case (?v) v;
      case null s.maxStandingPerPool;
    };
    standingMinIntervalSec = switch (c.standingMinIntervalSec) {
      case (?v) v;
      case null s.standingMinIntervalSec;
    };
    standingMaxLifeSec = switch (c.standingMaxLifeSec) {
      case (?v) v;
      case null s.standingMaxLifeSec;
    };
    standingExecPerCheck = switch (c.standingExecPerCheck) {
      case (?v) v;
      case null s.standingExecPerCheck;
    };
  };

  public func standingDescribe(s : Standing, c : Change) : Text {
    let parts = List.empty<Text>();
    func one(name : Text, old : Nat, v : ?Nat) {
      switch v {
        case (?x) List.add(parts, name # " " # Nat.toText(old) # " -> " # Nat.toText(x));
        case null {}
      };
    };
    one("standingFeeBps", s.standingFeeBps, c.standingFeeBps);
    one("standingAvgWindowSec", s.standingAvgWindowSec, c.standingAvgWindowSec);
    one("maxStandingPerOwner", s.maxStandingPerOwner, c.maxStandingPerOwner);
    one("maxStandingPerPool", s.maxStandingPerPool, c.maxStandingPerPool);
    one("standingMinIntervalSec", s.standingMinIntervalSec, c.standingMinIntervalSec);
    one("standingMaxLifeSec", s.standingMaxLifeSec, c.standingMaxLifeSec);
    one("standingExecPerCheck", s.standingExecPerCheck, c.standingExecPerCheck);
    Text.join(List.values(parts), "; ");
  };

  /// The ledger modules known to refuse a repeated transfer. A ledger is listed only when its
  /// module hash, read through the management canister, is on this list. Kept beside Settings, as the standing
  /// settings are; a money setting, changed through dao_fee_settings and effective after the same delay.
  public type LedgerModule = { hash : Blob; name : Text };

  /// The modules installed on 2026-11-28 on the ICP ledger, the ckBTC ledger and the ckUSDC ledger (each read from
  /// the certified state and checked against the public dashboard), and the launch ledger module.
  public func ledgerModulesDefault() : [LedgerModule] = [
    {
      hash = "\51\f4\be\01\0f\23\06\41\37\de\fa\cd\62\7f\fb\ec\02\4c\51\33\21\0c\68\ca\3b\80\ab\8f\25\71\01\d6";
      name = "ICP ledger (ryjl3, as of 2026-11-28)";
    },
    {
      hash = "\35\4d\d6\ec\fd\c7\2b\54\09\80\5b\31\de\a2\2c\9d\b1\1d\f6\e1\40\95\a5\a6\89\24\eb\63\53\5e\6d\8a";
      name = "ICRC-1 ledger (ckBTC mxzaz, as of 2026-11-28)";
    },
    {
      hash = "\39\0e\22\37\76\40\74\8f\5a\63\fc\35\d5\06\80\d2\7a\05\d3\e9\a0\5c\1c\25\c4\06\1c\ac\eb\da\4c\56";
      name = "ICRC-1 ledger (ckUSDC xevnm, as of 2026-11-28)";
    },
    {
      hash = "\06\9f\d5\50\99\aa\d8\c7\c6\50\57\df\43\52\f6\95\84\b3\91\06\9d\42\12\22\47\ea\20\1c\ff\bc\52\4e";
      name = "ICRC-ME a38c072 (launch ledgers)";
    },
  ];

  public let MODULES_MAX = 32;

  /// Hard bounds of ledgerModules: at most 32 entries, each a 32-byte hash and a name of 1 to 64 characters, no hash
  /// twice.
  public func modulesCheck(l : [LedgerModule]) : ?Text {
    if (l.size() > MODULES_MAX) return ?"ledgerModules: at most 32 entries";
    var i = 0;
    while (i < l.size()) {
      if (l[i].hash.size() != 32) return ?"ledgerModules: each hash is 32 bytes (SHA-256)";
      if (l[i].name.size() < 1 or l[i].name.size() > 64) return ?"ledgerModules: each name is 1 to 64 characters";
      var j = i + 1;
      while (j < l.size()) { if (l[i].hash == l[j].hash) return ?"ledgerModules: a hash repeats"; j += 1 };
      i += 1;
    };
    null;
  };

  public func modulesChanged(c : Change) : Bool { switch (c.ledgerModules) {
    case (?_) true;
    case null false;
  } };

  public func hexOf(b : Blob) : Text {
    let d = "0123456789abcdef".chars() |> Iter.toArray(_);
    var s = "";
    for (x in Blob.toArray(b).values()) {
      let n = Nat8.toNat(x);
      s #= Text.fromChar(d[n / 16]) # Text.fromChar(d[n % 16]);
    };
    s;
  };

  /// The whole new list in plain words, for the proposal's validation text.
  public func modulesDescribe(old : [LedgerModule], c : Change) : Text {
    switch (c.ledgerModules) {
      case null "";
      case (?v) {
        let parts = List.empty<Text>();
        for (m in v.values()) List.add(parts, m.name # " " # hexOf(m.hash));
        "ledgerModules " # Nat.toText(old.size()) # " entries -> " # Nat.toText(v.size()) # " entries: " # Text.join(List.values(parts), "; ");
      };
    };
  };

  /// Opening a pool (Exchange.mo, "Opening a pool"): the fee whoever opens a pool pays, in the fee token, and the
  /// least value a new pool with a priced coin must hold. Kept beside Settings, as the standing settings are, so the
  /// persistent Settings type does not change; every field is a money setting (dao_fee_settings), effective after the
  /// same delay. Dollar amounts are in millionths of a dollar ($1 = 1_000_000).
  ///
  /// Where a dollar price comes from: a dollar coin is $1 a whole coin; a feed asset (ICP, ckBTC, ckETH) is the IC
  /// exchange rate canister's rate against USD; the fee token (MENES) is its MENES/ICP pool's ICP per MENES times
  /// ICP's rate; any other token is the exchange's own deepest pool against a priced coin, averaged over
  /// poolFeeWindowSec. A pool prices a token only when its priced side holds poolFeeMinDepthUsd.
  public type FeedAsset = { token : Principal; symbol : Text };
  public type PoolOpen = {
    poolFeeToken : ?Principal; // the token the fee is paid in (MENES); null: no fee
    poolOpenFeeUsd : Nat; // the fee's value; 0: no fee
    poolFeeWindowSec : Nat; // the averaged price's window on the exchange's own pools
    poolFeeMinDepthUsd : Nat; // a pool prices a token only when its priced side holds at least this
    poolFeeMenesFallback : Nat; // the fee, in fee-token units, while the fee token has no price
    poolFeeMenesMin : Nat; // the fee is never below this, in fee-token units
    poolFeeMenesMax : Nat; // the fee is never above this, in fee-token units
    dollarCoins : [Principal]; // tokens counted at $1 a whole coin (ckUSDC, ckUSDT)
    feedAssets : [FeedAsset]; // tokens priced by the exchange rate canister, by its symbol (ICP, BTC, ETH)
    xrc : ?Principal; // the exchange rate canister; null: no feed prices
    menesIcpPool : ?Principal; // the MENES/ICP pool (getPoolInfo) that prices the fee token; null: none
    priceMaxAgeSec : Nat; // feed and MENES/ICP prices are read again when older than this, on a pool opening
    poolOpenMinUsd : Nat; // the least value a new pool's first deposit must hold when a coin of it is priced; 0: none
    routeMinUsd : Nat; // a priced pool holding less is left out of routes through other pools; 0: never
  };

  public let USD : Nat = 1_000_000;

  /// $20 in MENES; MENES priced on the MENES/ICP pool dwtki (ICP side at least $5,000) times ICP's feed rate; while
  /// MENES has no price, 160 MENES ($20 at $0.125), never under 80 or over 640 MENES; ckUSDC and ckUSDT at $1; ICP,
  /// ckBTC and ckETH from the exchange rate canister; a new pool with a priced coin holds at least $1,000; routes
  /// through other pools leave out priced pools under $500. The DAO's install argument
  /// sets the values it is installed with.
  public func poolOpenDefaults() : PoolOpen = {
    poolFeeToken = ?Principal.fromText("drgmr-ayaaa-aaaab-aereq-cai");
    poolOpenFeeUsd = 20 * USD;
    poolFeeWindowSec = 1_800;
    poolFeeMinDepthUsd = 5_000 * USD;
    poolFeeMenesFallback = 16_000_000_000;
    poolFeeMenesMin = 8_000_000_000;
    poolFeeMenesMax = 64_000_000_000;
    dollarCoins = [
      Principal.fromText("xevnm-gaaaa-aaaar-qafnq-cai"),
      Principal.fromText("cngnf-vqaaa-aaaar-qag4q-cai"),
    ];
    feedAssets = [
      { token = Principal.fromText("ryjl3-tyaaa-aaaaa-aaaba-cai"); symbol = "ICP" },
      { token = Principal.fromText("mxzaz-hqaaa-aaaar-qaada-cai"); symbol = "BTC" },
      { token = Principal.fromText("ss2fx-dyaaa-aaaar-qacoq-cai"); symbol = "ETH" },
    ];
    xrc = ?Principal.fromText("uf6dk-hyaaa-aaaaq-qaaaq-cai");
    menesIcpPool = ?Principal.fromText("dwtki-maaaa-aaaab-afleq-cai");
    priceMaxAgeSec = 300;
    poolOpenMinUsd = 1_000 * USD;
    routeMinUsd = 500 * USD;
  };

  /// The pool fee is never set above 10^16 fee-token units: all 100,000,000 MENES (8 decimals).
  public let POOL_FEE_UNITS_MAX : Nat = 10_000_000_000_000_000;

  /// Hard bounds of the pool-opening settings.
  public func poolOpenCheck(s : PoolOpen) : ?Text {
    if (s.poolOpenFeeUsd > 1_000 * USD) return ?"poolOpenFeeUsd 0..$1,000 (millionths of a dollar)";
    if (s.poolFeeWindowSec < 300 or s.poolFeeWindowSec > 3_600) return ?"poolFeeWindowSec 300..3600";
    if (s.poolFeeMinDepthUsd < 100 * USD or s.poolFeeMinDepthUsd > 10_000_000 * USD) return ?"poolFeeMinDepthUsd $100..$10,000,000";
    if (s.poolFeeMenesMax > POOL_FEE_UNITS_MAX) return ?"poolFeeMenesMax at most 10^16 units (100,000,000 MENES)";
    if (s.poolFeeMenesMin > s.poolFeeMenesFallback or s.poolFeeMenesFallback > s.poolFeeMenesMax) return ?"poolFeeMenesMin <= poolFeeMenesFallback <= poolFeeMenesMax";
    if (s.poolFeeToken != null and s.poolOpenFeeUsd > 0 and s.poolFeeMenesMin == 0) return ?"poolFeeMenesMin must be above 0 while the fee is on";
    if (s.dollarCoins.size() > 4) return ?"at most 4 dollarCoins";
    if (s.feedAssets.size() > 8) return ?"at most 8 feedAssets";
    let all = Array.concat(s.dollarCoins, Array.map<FeedAsset, Principal>(s.feedAssets, func(f) { f.token }));
    var i = 0;
    while (i < all.size()) {
      var j = i + 1;
      while (j < all.size()) { if (all[i] == all[j]) return ?"a token repeats in dollarCoins and feedAssets"; j += 1 };
      i += 1;
    };
    for (f in s.feedAssets.values()) {
      if (f.symbol.size() < 1 or f.symbol.size() > 10) return ?"feedAssets: each symbol is 1 to 10 characters";
    };
    if (s.priceMaxAgeSec < 60 or s.priceMaxAgeSec > 3_600) return ?"priceMaxAgeSec 60..3600";
    if (s.poolOpenMinUsd > 10_000_000 * USD) return ?"poolOpenMinUsd 0..$10,000,000";
    if (s.routeMinUsd > 10_000_000 * USD) return ?"routeMinUsd 0..$10,000,000";
    null;
  };

  /// The pool-opening settings that a change may only LOWER at once (Exchange.mo dao_ease_pool_open, function 1212):
  /// the opening fee in dollars, its MENES fallback, floor and ceiling, the least value of a new priced pool, and the
  /// least value of a priced pool that routes pass through. Each lower value makes opening a pool cheaper or easier,
  /// or lets a smaller pool take routed swaps. None raises what anyone pays, holds anyone's funds back, or changes a
  /// pool that exists. Every other change, and any raise of these, keeps the settings delay.
  public func poolOpenEaseRefusal(cur : PoolOpen, c : Change) : ?Text {
    let rest : Change = {
      c with poolOpenFeeUsd = null;
      poolFeeMenesFallback = null;
      poolFeeMenesMin = null;
      poolFeeMenesMax = null;
      poolOpenMinUsd = null;
      routeMinUsd = null;
    };
    if (not isEmpty(rest)) return ?"this door only lowers poolOpenFeeUsd, poolFeeMenesFallback, poolFeeMenesMin, poolFeeMenesMax, poolOpenMinUsd and routeMinUsd: any other setting goes through dao_settings or dao_fee_settings, with the settings delay";
    var lower = false;
    func down(name : Text, old : Nat, v : ?Nat) : ?Text {
      switch v {
        case (?x) {
          if (x > old) return ?(name # " " # Nat.toText(old) # " -> " # Nat.toText(x) # " is a raise: a raise goes through dao_fee_settings, with the settings delay");
          if (x < old) lower := true;
          null;
        };
        case null null;
      };
    };
    for (
      r in [
        down("poolOpenFeeUsd", cur.poolOpenFeeUsd, c.poolOpenFeeUsd),
        down("poolFeeMenesFallback", cur.poolFeeMenesFallback, c.poolFeeMenesFallback),
        down("poolFeeMenesMin", cur.poolFeeMenesMin, c.poolFeeMenesMin),
        down("poolFeeMenesMax", cur.poolFeeMenesMax, c.poolFeeMenesMax),
        down("poolOpenMinUsd", cur.poolOpenMinUsd, c.poolOpenMinUsd),
        down("routeMinUsd", cur.routeMinUsd, c.routeMinUsd),
      ].values()
    ) {
      switch r {
        case (?e) return ?e;
        case null {};
      };
    };
    if (not lower) return ?"nothing to change: no value is lower than the one in force";
    null;
  };

  public func poolOpenChanged(c : Change) : Bool {
    c.poolFeeToken != null or c.poolOpenFeeUsd != null or c.poolFeeWindowSec != null or c.poolFeeMinDepthUsd != null or c.poolFeeMenesFallback != null or c.poolFeeMenesMin != null or c.poolFeeMenesMax != null or c.dollarCoins != null or c.feedAssets != null or c.xrc != null or c.menesIcpPool != null or c.priceMaxAgeSec != null or c.poolOpenMinUsd != null or c.routeMinUsd != null;
  };

  public func poolOpenMerge(s : PoolOpen, c : Change) : PoolOpen {
    func n(v : ?Nat, old : Nat) : Nat { switch v { case (?x) x; case null old } };
    func p(v : ??Principal, old : ?Principal) : ?Principal { switch v { case (?x) x; case null old } };
    {
      poolFeeToken = p(c.poolFeeToken, s.poolFeeToken);
      poolOpenFeeUsd = n(c.poolOpenFeeUsd, s.poolOpenFeeUsd);
      poolFeeWindowSec = n(c.poolFeeWindowSec, s.poolFeeWindowSec);
      poolFeeMinDepthUsd = n(c.poolFeeMinDepthUsd, s.poolFeeMinDepthUsd);
      poolFeeMenesFallback = n(c.poolFeeMenesFallback, s.poolFeeMenesFallback);
      poolFeeMenesMin = n(c.poolFeeMenesMin, s.poolFeeMenesMin);
      poolFeeMenesMax = n(c.poolFeeMenesMax, s.poolFeeMenesMax);
      dollarCoins = switch (c.dollarCoins) {
        case (?v) v;
        case null s.dollarCoins;
      };
      feedAssets = switch (c.feedAssets) {
        case (?v) v;
        case null s.feedAssets;
      };
      xrc = p(c.xrc, s.xrc);
      menesIcpPool = p(c.menesIcpPool, s.menesIcpPool);
      priceMaxAgeSec = n(c.priceMaxAgeSec, s.priceMaxAgeSec);
      poolOpenMinUsd = n(c.poolOpenMinUsd, s.poolOpenMinUsd);
      routeMinUsd = n(c.routeMinUsd, s.routeMinUsd);
    };
  };

  public func poolOpenDescribe(s : PoolOpen, c : Change) : Text {
    let parts = List.empty<Text>();
    func one(name : Text, old : Nat, v : ?Nat) {
      switch v {
        case (?x) List.add(parts, name # " " # Nat.toText(old) # " -> " # Nat.toText(x));
        case null {}
      };
    };
    func show(x : ?Principal) : Text { switch x { case (?p) Principal.toText(p); case null "none" } };
    func pr(name : Text, old : ?Principal, v : ??Principal) {
      switch v {
        case (?x) List.add(parts, name # " " # show(old) # " -> " # show(x));
        case null {}
      };
    };
    func feeds(l : [FeedAsset]) : Text { Text.join(Iter.map<FeedAsset, Text>(l.values(), func(f) { f.symbol # "=" # Principal.toText(f.token) }), ", ") };
    pr("poolFeeToken", s.poolFeeToken, c.poolFeeToken);
    one("poolOpenFeeUsd", s.poolOpenFeeUsd, c.poolOpenFeeUsd);
    one("poolFeeWindowSec", s.poolFeeWindowSec, c.poolFeeWindowSec);
    one("poolFeeMinDepthUsd", s.poolFeeMinDepthUsd, c.poolFeeMinDepthUsd);
    one("poolFeeMenesFallback", s.poolFeeMenesFallback, c.poolFeeMenesFallback);
    one("poolFeeMenesMin", s.poolFeeMenesMin, c.poolFeeMenesMin);
    one("poolFeeMenesMax", s.poolFeeMenesMax, c.poolFeeMenesMax);
    switch (c.dollarCoins) {
      case (?v) List.add(parts, "dollarCoins " # prinsText(s.dollarCoins) # " -> " # prinsText(v));
      case null {};
    };
    switch (c.feedAssets) {
      case (?v) List.add(parts, "feedAssets " # feeds(s.feedAssets) # " -> " # feeds(v));
      case null {};
    };
    pr("xrc", s.xrc, c.xrc);
    pr("menesIcpPool", s.menesIcpPool, c.menesIcpPool);
    one("priceMaxAgeSec", s.priceMaxAgeSec, c.priceMaxAgeSec);
    one("poolOpenMinUsd", s.poolOpenMinUsd, c.poolOpenMinUsd);
    one("routeMinUsd", s.routeMinUsd, c.routeMinUsd);
    Text.join(List.values(parts), "; ");
  };

  /// Large orders: an
  /// order is large when its output on its first pool is at least roundEntryBps of what that pool holds of the coin
  /// taken out (its reserve: every position, not only those in range). A large order meets at most maxRounds clears:
  /// in each but its last it takes part in its pool's batch (one rate, the band of 3 x the fee, proof M9); at its
  /// last, before that round's batch, what is left of it trades as one swap of its own down to its own price limit,
  /// and the rest comes back.
  public type Rounds = {
    roundEntryBps : Nat; // share of the first pool's reserve of the coin taken out that makes an order large
    maxRounds : Nat; // the most clears a large order meets; at the last, its rest trades as its own swap
  };

  public func roundsDefaults() : Rounds = { roundEntryBps = 5_000; maxRounds = 2 };

  public func roundsCheck(s : Rounds) : ?Text {
    if (s.roundEntryBps < 10 or s.roundEntryBps > 9_000) return ?"roundEntryBps 10..9000";
    if (s.maxRounds < 1 or s.maxRounds > 50) return ?"maxRounds 1..50";
    null;
  };

  public func roundsChanged(c : Change) : Bool { c.roundEntryBps != null or c.maxRounds != null };

  public func roundsMerge(s : Rounds, c : Change) : Rounds = {
    roundEntryBps = switch (c.roundEntryBps) {
      case (?v) v;
      case null s.roundEntryBps;
    };
    maxRounds = switch (c.maxRounds) {
      case (?v) v;
      case null s.maxRounds;
    };
  };

  public func roundsDescribe(s : Rounds, c : Change) : Text {
    let parts = List.empty<Text>();
    switch (c.roundEntryBps) {
      case (?v) List.add(parts, "roundEntryBps " # Nat.toText(s.roundEntryBps) # " -> " # Nat.toText(v));
      case null {};
    };
    switch (c.maxRounds) {
      case (?v) List.add(parts, "maxRounds " # Nat.toText(s.maxRounds) # " -> " # Nat.toText(v));
      case null {};
    };
    Text.join(List.values(parts), "; ");
  };

  public func hasTier(s : Settings, fee : Nat) : Bool { Array.find<Nat>(s.feeTiers, func(f) { f == fee }) != null };
};
