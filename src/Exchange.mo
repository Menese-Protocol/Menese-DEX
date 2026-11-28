/// Exchange.mo: the Menese exchange canister.
///
/// One canister holds every pool, the journal and the two books:
///   - each pool's reserves (src/engine/Pool.mo), and
///   - what is owed to people (payout legs not yet delivered, including visible claims),
///   - plus escrow: tokens pulled in for a request that has not committed yet.
/// Per token, reserves + escrow + owed must equal the ledger balance of this canister.
///
/// Every request is a journal row. Every ledger transfer (pull in, pay out) has a fixed memo made
/// from its id and a fixed created_at_time, so a repeat is refused by the ledger as a duplicate, and
/// every reply is checked against the block the ledger recorded. A request commits in one
/// synchronous step after its last await: plan, check (minimum, price limit, deadline, reserves),
/// then write all of it or none of it.
///
/// Exits (remove liquidity, collect fees, take a claim) have no pause check and no breaker check.

import Map "mo:core/Map";
import Set "mo:core/Set";
import List "mo:core/List";
import Nat "mo:core/Nat";
import Nat8 "mo:core/Nat8";
import Nat64 "mo:core/Nat64";
import Nat32 "mo:core/Nat32";
import Int "mo:core/Int";
import Text "mo:core/Text";
import Time "mo:core/Time";
import Principal "mo:core/Principal";
import Error "mo:core/Error";
import Timer "mo:core/Timer";
import Array "mo:core/Array";
import Blob "mo:core/Blob";
import Iter "mo:core/Iter";
import Runtime "mo:core/Runtime";
import Prim "mo:⛔";

import P "engine/Pool";
import TM "math/TickMath";
import SP "math/SqrtPriceMath";
import U "math/U256";
import L "Ledger";
import I "IcpBlocks";
import S "Settings";
import R "engine/Round";
import C "engine/Curve";
import B "engine/Bounds";
import Sha256 "mo:sha2/Sha256";

persistent actor class Exchange(init : { governance : Principal; paused : ?Bool }) = self {

  // ── Types ──────────────────────────────────────────────────────────────────────────

  public type Account = L.Account;

  public type TokenInfo = {
    ledger : Principal;
    var fee : Nat;
    var decimals : Nat8;
    var symbol : Text;
    var minPosition : Nat; // smallest amount of this token a new position must hold (griefing floor)
    var breaker : Bool; // true: no new swaps or deposits in this token; exits keep working
    var breakerReason : Text;
    var delisted : Bool; // no new pools or deposits; exits keep working
    var inFlight : Nat; // ledger calls in flight
  };

  public type PoolRec = { pool : P.Pool; token0 : Principal; token1 : Principal };

  public type PullState = { #queued; #sending; #unknown; #credited : Nat; #failed : Text };
  public type Pull = {
    id : Nat; row : Nat; token : Principal; from : Account; amount : Nat; created : Nat64;
    var state : PullState; var attempts : Nat; var definitive : ?Text;
    var doubt : Bool; // an attempt timed out: the ledger may still apply it
  };

  public type LegState = { #queued; #sending; #unknown; #paid : Nat; #claim : Text; #merged : Nat; #returned };
  public type Leg = {
    id : Nat; row : Nat; token : Principal; owner : Principal; amount : Nat;
    var to : Account; var created : Nat64; var fee : Nat; var state : LegState; var attempts : Nat;
    var definitive : ?Text; why : Text;
    var doubt : Bool; // an attempt with the current arguments timed out: the ledger may still apply it
  };

  public type SwapReq = {
    tokenIn : Principal; amountIn : Nat; route : [Nat]; tokenOut : Principal; minOut : Nat;
    sqrtPriceLimitX96 : ?Nat; deadline : Nat64; to : Account;
  };
  public type AddReq = {
    pool : ?Nat; open : ?{ token0 : Principal; token1 : Principal; fee : Nat; sqrtPriceX96 : Nat };
    lower : Int; upper : Int; amount0 : Nat; amount1 : Nat; minLiquidity : Nat; deadline : Nat64;
  };
  public type LaunchBuyReq = { launch : Nat; amountIn : Nat; minOut : Nat; deadline : Nat64; to : Account };
  public type LaunchSellReq = { launch : Nat; amount : Nat; minOut : Nat; deadline : Nat64; to : Account };
  public type RowKind = {
    #swap : SwapReq; #add : AddReq; #exit : { position : Nat; what : Text };
    #launchFee : Nat; #launchBuy : LaunchBuyReq; #launchSell : LaunchSellReq;
  };
  public type Stage = { #pulling; #inRound : Nat; #inOpening : Nat; #committed; #refused : Text; #done };
  public type Row = {
    id : Nat; caller : Principal; created : Nat64; kind : RowKind;
    var stage : Stage; var pulls : [Nat]; var legs : [Nat]; var busyUntil : Nat64; var result : Text;
  };

  public type PositionRec = { owner : Principal; pool : Nat; locked : Bool };

  /// A pool's open batch round: the price when it opened (for the instant-lane cap), when it clears,
  /// and its orders (row ids, in arrival order).
  public type RoundRec = { pool : Nat; openSqrt : Nat; dueAt : Nat64; orders : List.List<Nat> };

  // ── State ──────────────────────────────────────────────────────────────────────────

  var settings : S.Settings = S.defaults();
  var paused = switch (init.paused) { case (?p) p; case null false };
  var nextId : Nat = 1;
  let tokens = Map.empty<Principal, TokenInfo>();
  let pools = Map.empty<Nat, PoolRec>();
  let pairs = Map.empty<Text, Nat>();
  let positions = Map.empty<Nat, PositionRec>();
  // no longer used: the count is the size of the owner's set in ownerPositions, which empties this map at the
  // upgrade that adds it (the field stays declared; dropping it needs a migration function)
  let positionCount = Map.empty<Principal, Nat>();
  /// The position ids of each owner. Built from `positions` once, at the upgrade that adds this
  /// field; kept at the add commit, at graduation and at the remove that drops a position.
  let ownerPositions : Map.Map<Principal, Set.Set<Nat>> = do {
    let m = Map.empty<Principal, Set.Set<Nat>>();
    for ((id, pr) in Map.entries(positions)) {
      let s = switch (Map.get(m, Principal.compare, pr.owner)) { case (?s) s; case null { let s = Set.empty<Nat>(); Map.add(m, Principal.compare, pr.owner, s); s } };
      Set.add(s, Nat.compare, id);
    };
    Map.clear(positionCount);
    m
  };
  /// What a position took in and gave back, in token units: put = what its mint used, back =
  /// principal returned by burns, feesPaid = what collects and removes paid, less principal. Positions made before
  /// the upgrade that adds this field have no entry.
  type Basis = { var put0 : Nat; var put1 : Nat; var back0 : Nat; var back1 : Nat; var fees0Paid : Nat; var fees1Paid : Nat };
  let positionBasis = Map.empty<Nat, Basis>();
  /// Per pool, what its swap steps took in and the fees they credited to its owners, in 24 hourly and 30 daily
  /// buckets. `since` is the start of the first hour recorded.
  type Bucket = { var start : Nat64; var in0 : Nat; var in1 : Nat; var lpFee0 : Nat; var lpFee1 : Nat };
  type Rings = { hours : [Bucket]; days : [Bucket]; since : Nat64 };
  let HOUR_NS : Nat64 = 3_600_000_000_000;
  let DAY_NS : Nat64 = 86_400_000_000_000;
  func newRings(t : Nat64) : Rings {
    func b(_ : Nat) : Bucket { { var start = 0; var in0 = 0; var in1 = 0; var lpFee0 = 0; var lpFee1 = 0 } };
    { hours = Array.tabulate<Bucket>(24, b); days = Array.tabulate<Bucket>(30, b); since = (t / HOUR_NS) * HOUR_NS }
  };
  let activity : Map.Map<Nat, Rings> = do {
    let m = Map.empty<Nat, Rings>();
    let t = Nat64.fromIntWrap(Time.now());
    for (id in Map.keys(pools)) Map.add(m, Nat.compare, id, newRings(t));
    m
  };
  let rows = Map.empty<Nat, Row>();
  let pulls = Map.empty<Nat, Pull>();
  let legs = Map.empty<Nat, Leg>();
  let escrow = Map.empty<Principal, Nat>();
  let owed = Map.empty<Principal, Nat>();
  let openPulls = Map.empty<Nat, ()>(); // pull ids not yet credited/failed
  let openLegs = Map.empty<Nat, ()>(); // leg ids not yet paid
  let legsByOwner = Map.empty<Principal, List.List<Nat>>();
  let rounds = Map.empty<Nat, RoundRec>();
  /// Option B: per pool, the orders waiting for the round after the open one (row ids, in arrival order).
  let waiting = Map.empty<Nat, List.List<Nat>>();
  /// Per order that a round filled in part: what is left of its input (held in escrow), the
  /// output it has had, and the rounds it was filled in. The order waits for its first pool's next round.
  type Carry = { var left : Nat; var out : Nat; var rounds : Nat };
  let carries = Map.empty<Nat, Carry>();
  /// The input an order takes into its next round: what is left of it after earlier fills, or all of it.
  func grossOf(r : Row, q : SwapReq) : Nat { switch (Map.get(carries, Nat.compare, r.id)) { case (?c) c.left; case null q.amountIn } };
  func carryText(c : Carry) : Text { "filled in " # Nat.toText(c.rounds) # " round" # (if (c.rounds == 1) "" else "s") # ", out " # Nat.toText(c.out) };
  /// Per open round: its orders' net input per side, and each way the round has had since it opened.
  public type RoundFlow = { var n0 : Nat; var n1 : Nat; var way0 : Bool; var way1 : Bool };
  let flows = Map.empty<Nat, RoundFlow>();

  // launches
  public type LaunchStage = { #paying; #creating; #installing : Principal; #verifying : Principal; #handing : Principal; #opening; #live; #graduated; #failed : Text };
  public type LaunchRec = {
    id : Nat; creator : Principal; name : Text; symbol : Text; tokenFee : Nat; quote : Principal; curve : C.Curve;
    var stage : LaunchStage; var ledger : ?Principal; var openingEnds : Nat64; opening : List.List<Nat>; var openingNet : Nat;
    var creatorNet : Nat; var pool : ?Nat; var position : ?Nat; created : Nat64; var busyUntil : Nat64; var attempts : Nat;
    openingCapNet : Nat; creatorCapNet : Nat; feeRow : Nat; feePaid : Nat;
  };
  let launches = Map.empty<Nat, LaunchRec>();
  /// Per launch being built: the account its launch fee was pulled from, where a failed launch refunds it.
  let launchFeeFrom = Map.empty<Nat, Account>();
  let launchByLedger = Map.empty<Principal, Nat>();
  /// Per launch: the launch tokens its opening round moved off the curve but did not deliver,
  /// held for the graduation pool.
  let openingPricedOut = Map.empty<Nat, Nat>();
  /// Per launch: the graduation pool's second locked position, which holds those tokens.
  let sidePositions = Map.empty<Nat, Nat>();
  func pricedOut(l : LaunchRec) : Nat { switch (Map.get(openingPricedOut, Nat.compare, l.id)) { case (?n) n; case null 0 } };
  let daoBook = Map.empty<Principal, Nat>(); // the DAO's funds outside pools: launch fees, curve fees, its share of launch-pool fees
  var launchWasm : ?Blob = null;
  var launchWasmHash : ?Blob = null;
  var pendingSettings : ?{ settings : S.Settings; at : Nat64 } = null;
  // journal retention: the setting and its pending value (effective with the pending settings), the chain of
  // compacted rows, the compacted ids by batch (for getRow), the rows passed by the scan before they were
  // finished, and the scan position
  var retentionSec : Nat = S.RETENTION_DEFAULT;
  var pendingRetentionSec : ?Nat = null;
  var compactedCount : Nat = 0;
  var compactedChain : Blob = "\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00";
  public type CompactedBatch = { lo : Nat; hi : Nat; first : Nat; ids : [Nat] };
  let compactedBatches = List.empty<CompactedBatch>();
  let retentionHeld = Map.empty<Nat, ()>();
  var retentionCursor : Nat = 0;
  var heldCursor : Nat = 0;
  var forgottenCount : Nat = 0; // requests that moved no money, removed whole
  // instructions of the last message of each kind (gate 5 and gate 11 read these)
  var meterEntry : Nat64 = 0;
  var meterCommit : Nat64 = 0;
  var meterClear : Nat64 = 0;
  var meterClearMax : Nat64 = 0;
  var meterEntryMax : Nat64 = 0;
  var meterCommitMax : Nat64 = 0;
  var meterLastClear : Nat64 = 0;
  // the clearing pass: clears made, re-checks that found a round no longer due, passes at once
  var meterClears : Nat = 0;
  var meterClearSkips : Nat = 0;
  transient var passesNow : Nat = 0;
  var meterPassesMax : Nat = 0;
  /// Pools whose round clear trapped, or that the DAO stopped, with the reason: no new order
  /// joins or trades through such a pool and its round is not cleared until the DAO's breaker door clears it.
  let poolBreakers = Map.empty<Nat, Text>();
  /// Launches whose opening settle trapped, or that the DAO stopped, the same way.
  let openingBreakers = Map.empty<Nat, Text>();
  /// Set while a clearing pass runs: a second pass returns at once, so two passes never interleave their clears.
  transient var clearing = false;
  /// The round (or opening) whose clear has started: set past a first await in clearOne (settleOne), so a trap in the
  /// clear leaves it set, while a call the system refused before it ran (a stopping canister, a full queue) does not.
  transient var clearStarted : ?Nat = null;
  transient var settleStarted : ?Nat = null;

  func self_() : Principal { Principal.fromActor(self) };
  func main() : Account { { owner = self_(); subaccount = null } };
  func now() : Nat64 { Nat64.fromIntWrap(Time.now()) };
  func newId() : Nat { let i = nextId; nextId += 1; i };
  func get(m : Map.Map<Principal, Nat>, t : Principal) : Nat { switch (Map.get(m, Principal.compare, t)) { case (?v) v; case null 0 } };
  func addTo(m : Map.Map<Principal, Nat>, t : Principal, v : Nat) { Map.add(m, Principal.compare, t, get(m, t) + v) };
  func subFrom(m : Map.Map<Principal, Nat>, t : Principal, v : Nat) {
    let c = get(m, t);
    if (v > c) Runtime.trap("book underflow");
    Map.add(m, Principal.compare, t, c - v : Nat)
  };
  func timeoutSec() : Nat32 { Nat32.fromNat(settings.callTimeoutSec) };

  func isGov(p : Principal) : Bool { p == init.governance };

  // ── Listing (governance) ───────────────────────────────────────────────────────────

  /// Lists a token by its ledger canister id (never by ticker), for dao_list_token. Reads fee, decimals and symbol
  /// from the ledger.
  /// The ledgers whose blocks are read through the ICP ledger's own interface. Every other
  /// listed ledger is read through ICRC-3.
  let icpRead = Map.empty<Principal, ()>();
  func isIcp(t : Principal) : Bool { Map.get(icpRead, Principal.compare, t) != null };

  /// Which block log a ledger serves, read as listing reads it: ICRC-3 when its standards list it (and its tip
  /// answers), else the ICP ledger's query_blocks when that answers, else none. Writes nothing.
  func blockLog(ledger : Principal) : async* { #icrc3; #icp; #none : Text } {
    let std = try { await (with timeout = timeoutSec()) I.standardsOf(ledger).icrc1_supported_standards() } catch (e) { return #none("the ledger did not list its standards: " # Error.message(e)) };
    if (Array.find<{ name : Text; url : Text }>(std, func(x) { x.name == "ICRC-3" }) != null) {
      try { ignore await (with timeout = timeoutSec()) L.actorOf(ledger).icrc3_get_blocks([{ start = 0; length = 0 }]); return #icrc3 }
      catch (e) { return #none("the ledger lists ICRC-3 but its block log did not answer: " # Error.message(e)) };
    };
    try { ignore await (with timeout = timeoutSec()) I.actorOf(ledger).query_blocks({ start = 0; length = 0 }); #icp }
    catch (_) { #none("the ledger serves no block log the exchange can read (neither ICRC-3 nor the ICP ledger's query_blocks)") }
  };

  func listTokenDo(ledger : Principal, minPosition : Nat) : async* { #ok; #err : Text } {
    let l = L.actorOf(ledger);
    let (fee, dec, sym) = try {
      let f = await (with timeout = timeoutSec()) l.icrc1_fee();
      let d = await (with timeout = timeoutSec()) l.icrc1_decimals();
      let s = await (with timeout = timeoutSec()) l.icrc1_symbol();
      (f, d, s)
    } catch (e) { return #err("ledger did not answer: " # Error.message(e)) };
    switch (await* blockLog(ledger)) {
      case (#icrc3) Map.remove(icpRead, Principal.compare, ledger);
      case (#icp) Map.add(icpRead, Principal.compare, ledger, ());
      case (#none e) return #err(e);
    };
    switch (Map.get(tokens, Principal.compare, ledger)) {
      case (?t) { t.fee := fee; t.decimals := dec; t.symbol := sym; t.minPosition := minPosition; t.delisted := false };
      case null {
        Map.add(tokens, Principal.compare, ledger, {
          ledger; var fee = fee; var decimals = dec; var symbol = sym; var minPosition = minPosition;
          var breaker = false; var breakerReason = ""; var delisted = false; var inFlight = 0;
        });
      };
    };
    #ok
  };

  func trip(t : TokenInfo, why : Text) { t.breaker := true; t.breakerReason := why };
  func feeOf(t : Principal) : Nat { switch (Map.get(tokens, Principal.compare, t)) { case (?i) i.fee; case null 0 } };

  // ── Settings: set by governance, checked against the hard bounds, effective after the delay ──

  func activateDue() : Bool {
    switch (pendingSettings) {
      case (?ps) {
        if (now() < ps.at) return false;
        settings := ps.settings;
        pendingSettings := null;
        switch (pendingRetentionSec) { case (?v) { retentionSec := v; pendingRetentionSec := null }; case null {} };
        for (x in Map.values(pools)) x.pool.daoDen := settings.daoFeeDen;
        true
      };
      case null false;
    }
  };

  /// Anyone may call this once the delay has passed; the sweeper also does it.
  public func activateSettings() : async Bool { activateDue() };
  public query func getPendingSettings() : async ?{ settings : S.Settings; at : Nat64 } { pendingSettings };

  // ── Ledger calls with checked replies ─────────────────────────────────────────────

  type Check = { #match; #mismatch; #unknown };

  /// A block of either form.
  type Blk = { #icrc : L.Value; #icp : I.Block };
  func blkMatches(b : Blk, e : L.Expect) : Bool { switch b { case (#icrc v) L.blockMatches(v, e); case (#icp x) I.blockMatches(x, e) } };
  func blkTs(b : Blk) : ?Nat { switch b { case (#icrc v) L.blockTs(v); case (#icp x) ?I.blockTs(x) } };

  /// The blocks [lo, lo + len) of `token` that the ledger and the archives it names returned, as (index, block), with
  /// the log length. Read through ICRC-3, or through query_blocks for a ledger in icpRead. An archive that answers
  /// with an error adds nothing, so the range is then not whole.
  func getBlocks(token : Principal, lo : Nat, len : Nat) : async* { tip : Nat; blocks : [(Nat, Blk)] } {
    let out = List.empty<(Nat, Blk)>();
    if (isIcp(token)) {
      let r = await (with timeout = timeoutSec()) I.actorOf(token).query_blocks({ start = Nat64.fromNat(lo); length = Nat64.fromNat(len) });
      var i = Nat64.toNat(r.first_block_index);
      for (b in r.blocks.values()) { List.add(out, (i, #icp b)); i += 1 };
      for (a in r.archived_blocks.values()) {
        switch (await (with timeout = timeoutSec()) a.callback({ start = a.start; length = a.length })) {
          case (#Ok rr) { var j = Nat64.toNat(a.start); for (b in rr.blocks.values()) { List.add(out, (j, #icp b)); j += 1 } };
          case (#Err _) {};
        };
      };
      return { tip = Nat64.toNat(r.chain_length); blocks = List.toArray(out) };
    };
    let r = await (with timeout = timeoutSec()) L.actorOf(token).icrc3_get_blocks([{ start = lo; length = len }]);
    for (b in r.blocks.values()) List.add(out, (b.id, #icrc(b.block)));
    for (a in L.archived(r).values()) {
      let r2 = await (with timeout = timeoutSec()) a.callback(a.args);
      for (b in r2.blocks.values()) List.add(out, (b.id, #icrc(b.block)));
    };
    { tip = r.log_length; blocks = List.toArray(out) }
  };

  func verifyBlock(token : Principal, index : Nat, e : L.Expect) : async* Check {
    try {
      let g = await* getBlocks(token, index, 1);
      for ((i, b) in g.blocks.values()) { if (i == index) return if (blkMatches(b, e)) #match else #mismatch };
      if (index >= g.tip) #mismatch else #unknown
    } catch (_) { #unknown }
  };

  /// Where the block search of one pull or leg stands: blocks in [low, top) are proven not to
  /// hold its transfer, and `bottom` is set once that range reaches `created` less the margin. Kept between sweeps
  /// for the item's arguments of `created`; an entry for other arguments starts over.
  type Search = { created : Nat64; var low : Nat; var top : Nat; var bottom : Bool };
  let searches = Map.empty<Nat, Search>();
  let SEARCH_CHUNK = 100; // blocks a call
  let SEARCH_SWEEP = 20_000; // blocks for one item in one sweep

  /// One chunk [lo, hi) of the ledger's blocks: the matching block if it holds one, else, when every block of the
  /// chunk came back (archived blocks included), the oldest timestamp in it; else #unknown.
  func searchChunk(token : Principal, e : L.Expect, lo : Nat, hi : Nat) : async* { #found : Nat; #clear : Nat; #unknown } {
    let g = await* getBlocks(token, lo, hi - lo : Nat);
    var oldest : Nat = 2 ** 64;
    let seen = Map.empty<Nat, ()>();
    for ((i, b) in g.blocks.values()) {
      if (blkMatches(b, e)) return #found(i);
      switch (blkTs(b)) { case (?t) { if (t < oldest) oldest := t }; case null {} };
      if (i >= lo and i < hi) Map.add(seen, Nat.compare, i, ());
    };
    // absence is proven only over a range the ledger returned in full (archived blocks included)
    if (Map.size(seen) < (hi - lo : Nat)) #unknown else #clear(oldest)
  };

  /// Looks for the exchange's transfer for item `id` by memo, back to `since` (ns), resuming where the last sweep
  /// left off. Used once a transfer's dedupe window has passed, when the ledger no longer reports a repeat as a
  /// duplicate. #absent only when the proven range spans `since` less 120 s up to the current tip.
  func findByMemo(id : Nat, token : Principal, e : L.Expect, since : Nat64) : async* { #found : Nat; #absent; #unknown } {
    try {
      let tip = (await* getBlocks(token, 0, 0)).tip;
      let s = switch (Map.get(searches, Nat.compare, id)) {
        case (?s) { if (s.created == since) s else newSearch(id, since, tip) };
        case null newSearch(id, since, tip);
      };
      // a log shorter than the range already proven: nothing is proven from this answer
      if (tip < s.top) return #unknown;
      var budget = SEARCH_SWEEP;
      // the blocks that arrived above the range since the last sweep, oldest first, so the range stays whole
      while (s.top < tip and budget > 0) {
        let lo = s.top;
        let hi = Nat.min(tip, lo + Nat.min(SEARCH_CHUNK, budget));
        switch (await* searchChunk(token, e, lo, hi)) {
          case (#found b) { Map.remove(searches, Nat.compare, id); return #found(b) };
          case (#unknown) return #unknown;
          case (#clear _) { if (lo <= s.top and hi > s.top) s.top := hi };
        };
        budget -= (hi - lo : Nat);
      };
      // then on down from the bottom of the range, newest first
      while (not s.bottom and s.low > 0 and budget > 0) {
        let hi = s.low;
        let lo = if (hi > Nat.min(SEARCH_CHUNK, budget)) hi - Nat.min(SEARCH_CHUNK, budget) : Nat else 0;
        switch (await* searchChunk(token, e, lo, hi)) {
          case (#found b) { Map.remove(searches, Nat.compare, id); return #found(b) };
          case (#unknown) return #unknown;
          case (#clear oldest) {
            if (hi >= s.low and lo < s.low) s.low := lo;
            if (oldest + 120_000_000_000 < Nat64.toNat(since)) s.bottom := true;
          };
        };
        budget -= (hi - lo : Nat);
      };
      if (s.low == 0) s.bottom := true;
      if (s.bottom and s.top == tip) { Map.remove(searches, Nat.compare, id); #absent } else #unknown
    } catch (_) { #unknown }
  };

  func newSearch(id : Nat, created : Nat64, tip : Nat) : Search {
    let s : Search = { created; var low = tip; var top = tip; var bottom = false };
    Map.add(searches, Nat.compare, id, s);
    s
  };

  /// True while the search entry `id` belongs to an open pull or leg, with the same arguments, still unresolved.
  func searchLive(id : Nat, s : Search) : Bool {
    switch (Map.get(pulls, Nat.compare, id)) {
      case (?p) {
        return Map.get(openPulls, Nat.compare, id) != null and p.created == s.created
          and (switch (p.state) { case (#queued or #unknown or #sending) true; case _ false })
      };
      case null {};
    };
    switch (Map.get(legs, Nat.compare, id)) {
      case (?g) {
        Map.get(openLegs, Nat.compare, id) != null and g.created == s.created
          and (switch (g.state) { case (#queued or #unknown or #sending) true; case _ false })
      };
      case null false;
    }
  };

  /// Drops the search entries of items that have ended or were sent again with new arguments (each sweep).
  func pruneSearches() {
    let gone = List.empty<Nat>();
    for ((id, s) in Map.entries(searches)) { if (not searchLive(id, s)) List.add(gone, id) };
    for (id in List.values(gone)) Map.remove(searches, Nat.compare, id);
  };

  let WINDOW : Nat64 = 86_400_000_000_000; // ICRC-1 dedupe window
  let MARGIN : Nat64 = 600_000_000_000; // stop repeating 10 minutes before it closes

  func pullExpect(p : Pull) : L.Expect { { from = p.from; to = main(); amount = p.amount; memo = L.memo(0x50, p.id); viaAllowance = true } };

  func creditPull(p : Pull, block : Nat) {
    p.state := #credited(block);
    Map.remove(openPulls, Nat.compare, p.id);
    addTo(escrow, p.token, p.amount);
  };

  func failPull(p : Pull, why : Text) { p.state := #failed(why); Map.remove(openPulls, Nat.compare, p.id) };

  /// One attempt to pull. Repeats always send identical arguments.
  func pullOnce(p : Pull) : async* () {
    switch (p.state) { case (#queued or #unknown) {}; case _ return };
    let ?t = Map.get(tokens, Principal.compare, p.token) else { failPull(p, "token not listed"); return };
    if (now() > p.created + WINDOW - MARGIN) {
      // the ledger can no longer dedupe a repeat: find out from its blocks instead
      switch (await* findByMemo(p.id, p.token, pullExpect(p), p.created)) {
        case (#found b) creditPull(p, b);
        case (#absent) failPull(p, "not applied within the dedupe window");
        case (#unknown) {};
      };
      return;
    };
    p.state := #sending; p.attempts += 1; t.inFlight += 1;
    // the outer finally runs on every exit from this attempt, and in the cleanup when any continuation in it
    // traps: an item still #sending then has no call outstanding, so it is released to #unknown with doubt
    // (the reply it saw is lost) and the next attempt repeats the identical arguments
    try {
      let l = L.actorOf(p.token);
      let args : L.TransferFromArgs = {
        spender_subaccount = null; from = p.from; to = main(); amount = p.amount; fee = null;
        memo = ?L.memo(0x50, p.id); created_at_time = ?p.created;
      };
      // released in `finally`: it runs on every path, and in the cleanup when the continuation traps
      let reply = try { #r(await (with timeout = timeoutSec()) l.icrc2_transfer_from(args)) } catch (e) { #x(Error.message(e)) } finally { t.inFlight -= 1 };
      switch reply {
        case (#x _) { p.doubt := true; p.state := #unknown };
        case (#r(#Ok b) or #r(#Err(#Duplicate({ duplicate_of = b })))) {
          switch (await* verifyBlock(p.token, b, pullExpect(p))) {
            case (#match) creditPull(p, b);
            case (#mismatch) { p.state := #unknown };
            case (#unknown) { p.state := #unknown };
          };
        };
        case (#r(#Err(#TemporarilyUnavailable or #CreatedInFuture _))) { p.state := #unknown };
        case (#r(#Err(#TooOld))) { p.state := #unknown; p.definitive := ?"too old" };
        case (#r(#Err(e))) {
          // looks definitive: believed when it repeats for the identical request and the ledger's blocks
          // show no transfer with this memo, while no earlier attempt can still be applied
          let why = debug_show e;
          switch (p.definitive) {
            case (?prev) {
              if (prev != why) { p.definitive := ?why; p.state := #unknown }
              else if (p.doubt) { p.state := #unknown } // the dedupe-window path decides
              else {
                switch (await* findByMemo(p.id, p.token, pullExpect(p), p.created)) {
                  case (#found b) creditPull(p, b);
                  case (#absent) failPull(p, why);
                  case (#unknown) { p.state := #unknown };
                };
              };
            };
            case null { p.definitive := ?why; p.state := #unknown };
          };
        };
      };
    } finally {
      if (p.state == #sending) { p.doubt := true; p.state := #unknown };
    };
  };

  func legExpect(g : Leg) : L.Expect { { from = main(); to = g.to; amount = g.amount - g.fee : Nat; memo = L.memo(0x4C, g.id); viaAllowance = false } };

  func paidLeg(g : Leg, block : Nat) {
    g.state := #paid(block);
    Map.remove(openLegs, Nat.compare, g.id);
    subFrom(owed, g.token, g.amount);
  };

  func newLeg(row : Nat, token : Principal, owner : Principal, to : Account, amount : Nat, why : Text) : Nat {
    let id = newId();
    let fee = switch (Map.get(tokens, Principal.compare, token)) { case (?t) t.fee; case null 0 };
    let g : Leg = {
      id; row; token; owner; amount; var to = to; var created = now(); var fee = fee; var state = #queued;
      var attempts = 0; var definitive = null; why; var doubt = false;
    };
    Map.add(legs, Nat.compare, id, g);
    Map.add(openLegs, Nat.compare, id, ());
    addTo(owed, token, amount);
    let l = switch (Map.get(legsByOwner, Principal.compare, owner)) { case (?l) l; case null { let n = List.empty<Nat>(); Map.add(legsByOwner, Principal.compare, owner, n); n } };
    List.add(l, id);
    id
  };

  /// One attempt to pay a leg. Repeats send identical arguments; arguments change only after the
  /// earlier ones are proven not applied.
  func payOnce(g : Leg) : async* () {
    switch (g.state) { case (#queued or #unknown) {}; case _ return };
    let ?t = Map.get(tokens, Principal.compare, g.token) else { g.state := #claim("token not listed"); return };
    if (g.amount <= g.fee) { g.state := #claim("below the ledger fee"); return };
    if (now() > g.created + WINDOW - MARGIN) {
      switch (await* findByMemo(g.id, g.token, legExpect(g), g.created)) {
        case (#found b) paidLeg(g, b);
        case (#absent) { g.created := now(); g.fee := t.fee; g.definitive := null; g.doubt := false; g.state := #queued };
        case (#unknown) {};
      };
      return;
    };
    if (t.inFlight >= settings.maxInFlightPerToken) return;
    g.state := #sending; g.attempts += 1; t.inFlight += 1;
    // the outer finally runs on every exit from this attempt, and in the cleanup when any continuation in it
    // traps: an item still #sending then has no call outstanding, so it is released to #unknown with doubt
    // (the reply it saw is lost) and the next attempt repeats the identical arguments
    try {
      let l = L.actorOf(g.token);
      let args : L.TransferArgs = {
        from_subaccount = null; to = g.to; amount = g.amount - g.fee : Nat; fee = ?g.fee;
        memo = ?L.memo(0x4C, g.id); created_at_time = ?g.created;
      };
      let reply = try { #r(await (with timeout = timeoutSec()) l.icrc1_transfer(args)) } catch (e) { #x(Error.message(e)) } finally { t.inFlight -= 1 };
      switch reply {
        case (#x _) { g.doubt := true; g.state := #unknown };
        case (#r(#Ok b) or #r(#Err(#Duplicate({ duplicate_of = b })))) {
          switch (await* verifyBlock(g.token, b, legExpect(g))) {
            case (#match) paidLeg(g, b);
            case (_) { g.state := #unknown };
          };
        };
        case (#r(#Err(#TemporarilyUnavailable or #CreatedInFuture _))) { g.state := #unknown };
        case (#r(#Err(e))) {
          let why = debug_show e;
          switch (g.definitive) {
            case (?prev) {
              if (prev != why) { g.definitive := ?why; g.state := #unknown }
              else if (g.doubt) { g.state := #unknown } // the dedupe-window path decides
              else {
                // the same refusal twice: believed only if the ledger's blocks show no transfer with this memo
                switch (await* findByMemo(g.id, g.token, legExpect(g), g.created)) {
                  case (#found b) paidLeg(g, b);
                  case (#unknown) { g.state := #unknown };
                  case (#absent) {
                    // proven: these exact arguments were not applied, and no attempt can still apply them
                    switch e {
                      case (#BadFee({ expected_fee })) { t.fee := expected_fee; g.fee := expected_fee; g.created := now(); g.definitive := null; g.state := #queued };
                      case (#TooOld) { g.created := now(); g.definitive := null; g.state := #queued };
                      case (#InsufficientFunds _) { trip(t, "ledger says the exchange lacks funds the books hold"); g.state := #claim(why) };
                      case _ { g.state := #claim(why) };
                    };
                  };
                };
              }
            };
            case null { g.definitive := ?why; g.state := #unknown };
          };
        };
      };
    } finally {
      if (g.state == #sending) { g.doubt := true; g.state := #unknown };
    };
  };

  // ── Rows ───────────────────────────────────────────────────────────────────────────

  func newRow(caller : Principal, kind : RowKind) : Row {
    let r : Row = { id = newId(); caller; created = now(); kind; var stage = #pulling; var pulls = []; var legs = []; var busyUntil = 0; var result = "" };
    Map.add(rows, Nat.compare, r.id, r);
    r
  };

  func newPull(r : Row, token : Principal, from : Account, amount : Nat) : Pull {
    let p : Pull = { id = newId(); row = r.id; token; from; amount; created = now(); var state = #queued; var attempts = 0; var definitive = null; var doubt = false };
    Map.add(pulls, Nat.compare, p.id, p);
    Map.add(openPulls, Nat.compare, p.id, ());
    r.pulls := Array.concat(r.pulls, [p.id]);
    p
  };

  func pullOf(id : Nat) : Pull { switch (Map.get(pulls, Nat.compare, id)) { case (?p) p; case null Runtime.trap("pull") } };

  /// Where money a row returns to its caller goes: the `from` of the row's pull in that token, else
  /// (a leftover in an intermediate token of a route) the `from` of the row's first pull. A row with no pull record
  /// returns to the caller's default account.
  func backTo(r : Row, token : Principal) : Account {
    var first : ?Account = null;
    for (pid in r.pulls.values()) {
      switch (Map.get(pulls, Nat.compare, pid)) {
        case (?p) { if (p.token == token) return p.from; if (first == null) first := ?p.from };
        case null {};
      };
    };
    switch first { case (?a) a; case null { { owner = r.caller; subaccount = null } } }
  };

  func addLeg(r : Row, token : Principal, owner : Principal, to : Account, amount : Nat, why : Text) {
    if (amount == 0) return;
    r.legs := Array.concat(r.legs, [newLeg(r.id, token, owner, to, amount, why)]);
  };

  /// Moves a row forward as far as it can: pulls, commit, payouts. Safe to call again at any time.
  func advance(r : Row) : async* () {
    // a row is worked on by one caller at a time; the mark expires so a trapped attempt cannot block it
    if (r.busyUntil > now()) return;
    r.busyUntil := now() + 900_000_000_000;
    try {
      if (r.stage == #pulling) {
        for (pid in r.pulls.values()) {
          let p = pullOf(pid);
          if (p.state == #queued or p.state == #unknown) {
            let seen = p.definitive;
            await* pullOnce(p);
            // a first refusal that looks definitive, from an attempt not in doubt, is repeated now with the
            // identical arguments; the doubt rule (the same refusal twice and no block with the memo) is unchanged,
            // only where its second half runs is
            if (seen == null and p.state == #unknown and not p.doubt) {
              switch (p.definitive) { case (?w) { if (w != "too old") await* pullOnce(p) }; case null {} };
            };
          };
        };
        var waiting = false;
        for (pid in r.pulls.values()) { switch (pullOf(pid).state) { case (#credited _ or #failed _) {}; case _ waiting := true } };
        if (not waiting) commit(r); // synchronous, after the last await
      };
      if (r.stage != #pulling) {
        for (lid in r.legs.values()) {
          switch (Map.get(legs, Nat.compare, lid)) { case (?g) { if (g.state == #queued or g.state == #unknown) await* payOnce(g) }; case null {} };
        };
        var open = false;
        for (lid in r.legs.values()) { switch (Map.get(legs, Nat.compare, lid)) { case (?g) { switch (g.state) { case (#paid _ or #claim _ or #returned) {}; case _ open := true } }; case null {} } };
        if (not open and r.stage == #committed) r.stage := #done;
      };
    } catch (e) { r.result := "advance: " # Error.message(e) };
    r.busyUntil := 0;
  };

  /// The reply to an entry whose row was refused because its payment did not arrive, when nothing is held for the
  /// caller (no leg): an error with the ledger's reason. A row with a refund leg keeps its receipt, which says where.
  func notPaid(r : Row) : ?Text {
    switch (r.stage) { case (#refused _) {}; case _ return null };
    if (r.legs.size() > 0) return null;
    for (pid in r.pulls.values()) { switch (pullOf(pid).state) { case (#failed why) return ?("payment did not arrive: " # why); case _ {} } };
    null
  };
  func entryReply(r : Row) : { #ok : Receipt; #err : Text } { switch (notPaid(r)) { case (?e) #err(e); case null #ok(receipt(r)) } };

  /// Option 3b: before anything is written, the caller's allowance to the exchange and balance are read on each
  /// ledger the entry pulls from, all calls started at once, and the request is refused when either is below the
  /// amount plus the ledger fee, or cannot be read. An expired allowance counts as none.
  func payable(needs : [(Principal, Account, Nat)]) : async* ?Text {
    let reads = List.empty<(Text, Nat, async { allowance : Nat; expires_at : ?Nat64 }, async Nat)>();
    for ((tok, from, amount) in needs.values()) {
      let ?t = Map.get(tokens, Principal.compare, tok) else return ?"token not listed";
      let l = L.actorOf(tok);
      try {
        let fa = (with timeout = timeoutSec()) l.icrc2_allowance({ account = from; spender = main() });
        let fb = (with timeout = timeoutSec()) l.icrc1_balance_of(from);
        List.add(reads, (t.symbol, amount + t.fee, fa, fb));
      } catch (_) { return ?"token busy, try again" };
    };
    for ((sym, need, fa, fb) in List.values(reads)) {
      let a = try { await fa } catch (e) { return ?("could not read the allowance on " # sym # ": " # Error.message(e)) };
      let b = try { await fb } catch (e) { return ?("could not read the balance on " # sym # ": " # Error.message(e)) };
      let have = switch (a.expires_at) { case (?x) { if (x <= now()) 0 else a.allowance }; case null a.allowance };
      if (have < need) return ?("allowance on " # sym # " is " # Nat.toText(have) # ", below amount + fee " # Nat.toText(need));
      if (b < need) return ?("balance on " # sym # " is " # Nat.toText(b) # ", below amount + fee " # Nat.toText(need));
    };
    null
  };

  /// Removes a row that moved no money, with its pulls (all final and failed). Its ids are not reused.
  func forget(r : Row) {
    for (pid in r.pulls.values()) { Map.remove(pulls, Nat.compare, pid); Map.remove(openPulls, Nat.compare, pid) };
    Map.remove(rows, Nat.compare, r.id);
    forgottenCount += 1;
  };

  /// Commit: one synchronous step. Every check is here, after the last await.
  func commit(r : Row) {
    let cl = List.empty<(Principal, Nat)>();
    var allOk = true;
    for (pid in r.pulls.values()) {
      let p = pullOf(pid);
      switch (p.state) { case (#credited _) List.add(cl, (p.token, p.amount)); case _ allOk := false };
    };
    let credited = List.toArray(cl);
    // refund helper: everything credited goes back to the caller
    func refundAll(why : Text) {
      for ((tok, amt) in credited.values()) { subFrom(escrow, tok, amt); addLeg(r, tok, r.caller, backTo(r, tok), amt, "refund") };
      r.stage := #refused(why);
    };
    if (not allOk) {
      refundAll("payment did not arrive");
      launchFeeRefused(r);
      // a request that moved no money leaves nothing: every pull failed on the doubt rule's proof that it
      // moved nothing, none was credited, no leg was written (a launch-fee row stays: its launch names it)
      if (credited.size() == 0 and r.legs.size() == 0 and (switch (r.kind) { case (#launchFee _) false; case _ true })) forget(r);
      return;
    };
    switch (r.kind) {
      case (#swap(q)) commitSwap(r, q, refundAll);
      case (#add(q)) commitAdd(r, q, refundAll);
      case (#exit _) { r.stage := #committed };
      case (#launchFee id) commitLaunchFee(r, id, refundAll);
      case (#launchBuy q) commitLaunchBuy(r, q, refundAll);
      case (#launchSell q) commitLaunchSell(r, q, refundAll);
    };
  };

  // ── Swaps ──────────────────────────────────────────────────────────────────────────

  type Hop = { rec : PoolRec; plan : P.Plan; tokenIn : Principal; tokenOut : Principal };

  /// Plans a route against current state. Pure: writes nothing.
  func planRoute(tokenIn : Principal, amountIn : Nat, route : [Nat], limit : ?Nat) : { #ok : ([Hop], Nat, [(Principal, Nat)]); #err : Text } {
    if (route.size() == 0 or route.size() > 3) return #err("route: 1 to 3 pools");
    var tok = tokenIn;
    var amt = amountIn;
    var hops : [Hop] = [];
    var leftovers : [(Principal, Nat)] = [];
    var i = 0;
    for (pid in route.values()) {
      for (h in hops.values()) { if (h.rec.pool.id == pid) return #err("route repeats a pool") };
      let ?rec = Map.get(pools, Nat.compare, pid) else return #err(if (pid < nextId) "no pool " # Nat.toText(pid) else "no pool with that id");
      let z = if (tok == rec.token0) true else if (tok == rec.token1) false else return #err("route does not connect");
      let lim = switch (limit) { case (?l) { if (i == 0) l else extreme(z) }; case null extreme(z) };
      switch (P.planSwap(rec.pool, z, amt, lim, settings.tickCap)) {
        case (#err e) return #err("pool " # Nat.toText(pid) # ": " # e);
        case (#ok pl) {
          let used = P.planIn(pl);
          if (used < amt) leftovers := Array.concat(leftovers, [(tok, amt - used : Nat)]);
          let out = P.planOut(pl);
          let tOut = if (z) rec.token1 else rec.token0;
          hops := Array.concat(hops, [{ rec; plan = pl; tokenIn = tok; tokenOut = tOut }]);
          tok := tOut; amt := out;
        };
      };
      i += 1;
    };
    #ok((hops, amt, leftovers))
  };

  func extreme(z : Bool) : Nat { if (z) TM.MIN_SQRT_RATIO + 1 else TM.MAX_SQRT_RATIO - 1 };

  func tokenOpen(t : Principal) : ?Text {
    switch (Map.get(tokens, Principal.compare, t)) {
      case null ?"token not listed";
      case (?i) { if (i.delisted) ?"token delisted" else if (i.breaker) ?("token stopped: " # i.breakerReason) else null };
    }
  };

  func poolStopped(pid : Nat) : ?Text { switch (Map.get(poolBreakers, Nat.compare, pid)) { case (?w) ?("pool stopped: " # w); case null null } };

  func commitSwap(r : Row, q : SwapReq, refundAll : Text -> ()) {
    if (paused) return refundAll("trading paused");
    if (now() > q.deadline) return refundAll("deadline passed");
    for (pid in q.route.values()) {
      switch (Map.get(pools, Nat.compare, pid)) {
        case (?rec) {
          switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) { case (null, null) {}; case (?e, _) return refundAll(e); case (_, ?e) return refundAll(e) };
          switch (poolStopped(pid)) { case (?e) return refundAll(e); case null {} };
        };
        case null return refundAll("no pool");
      };
    };
    switch (planRoute(q.tokenIn, q.amountIn, q.route, q.sqrtPriceLimitX96)) {
      case (#err e) refundAll(e);
      case (#ok((hops, out, leftovers))) {
        if (hops[hops.size() - 1].tokenOut != q.tokenOut) return refundAll("route ends in another token");
        // nothing to fill: refuse and write nothing (a swap through a price range with no liquidity
        // would otherwise move the price for free and get all its input back)
        if (out == 0) return refundAll("nothing to fill at this price");
        // a large order, or an instant swap past the open round's band, joins its first pool's round; a small
        // swap going an open round's way waits for the round after it
        switch (lane(hops)) {
          case (#instant) {};
          case (#round) {
            switch (joinRound(r, hops[0].rec.pool, hops[0].plan.zeroForOne, q.amountIn, routeDue(q.route) + 1)) { case (?e) return refundAll(e); case null {} };
            meterCommit := Prim.performanceCounter(0); if (meterCommit > meterCommitMax) meterCommitMax := meterCommit;
            return;
          };
          case (#wait) {
            switch (waitRound(r, q, hops[0].rec.pool, hops[0].plan.zeroForOne)) { case (?e) return refundAll(e); case null {} };
            meterCommit := Prim.performanceCounter(0); if (meterCommit > meterCommitMax) meterCommitMax := meterCommit;
            return;
          };
        };
        if (out < q.minOut) return refundAll("output below your minimum");
        for (h in hops.values()) {
          let reserveOut = if (h.plan.zeroForOne) h.rec.pool.reserve1 else h.rec.pool.reserve0;
          if (P.planOut(h.plan) > reserveOut) return refundAll("pool reserves short");
          let reserveIn = if (h.plan.zeroForOne) h.rec.pool.reserve0 else h.rec.pool.reserve1;
          if (reserveIn + P.planIn(h.plan) >= P.RESERVE_CAP) return refundAll("pool at its reserve cap");
        };
        // all checks passed: write everything
        for (h in hops.values()) { if (not applyCounted(h.rec.pool, h.plan)) Runtime.trap("apply after check") };
        subFrom(escrow, q.tokenIn, q.amountIn);
        addLeg(r, q.tokenOut, r.caller, q.to, out, "swap output");
        for ((tok, amt) in leftovers.values()) {
          // unused input of the first hop is still escrow; unused intermediate output came out of a pool
          addLeg(r, tok, r.caller, backTo(r, tok), amt, "unfilled part");
        };
        r.result := "out " # Nat.toText(out) # unfilledText(leftovers);
        r.stage := #committed;
        meterCommit := Prim.performanceCounter(0); if (meterCommit > meterCommitMax) meterCommitMax := meterCommit;
      };
    };
  };

  func ownedCount(owner : Principal) : Nat { switch (Map.get(ownerPositions, Principal.compare, owner)) { case (?s) Set.size(s); case null 0 } };

  /// A new position: filed under its owner, with what its mint used.
  func own(owner : Principal, id : Nat, put0 : Nat, put1 : Nat) {
    let s = switch (Map.get(ownerPositions, Principal.compare, owner)) { case (?s) s; case null { let s = Set.empty<Nat>(); Map.add(ownerPositions, Principal.compare, owner, s); s } };
    Set.add(s, Nat.compare, id);
    Map.add(positionBasis, Nat.compare, id, { var put0; var put1; var back0 = 0; var back1 = 0; var fees0Paid = 0; var fees1Paid = 0 });
  };

  /// A position dropped by its last remove.
  func disown(owner : Principal, id : Nat) {
    switch (Map.get(ownerPositions, Principal.compare, owner)) {
      case (?s) { Set.remove(s, Nat.compare, id); if (Set.size(s) == 0) Map.remove(ownerPositions, Principal.compare, owner) };
      case null {};
    };
    Map.remove(positionBasis, Nat.compare, id);
  };

  /// Principal a burn returned, and fees a collect paid, for a position with recorded basis.
  func paid(id : Nat, back0 : Nat, back1 : Nat, fees0 : Nat, fees1 : Nat) {
    switch (Map.get(positionBasis, Nat.compare, id)) {
      case (?b) { b.back0 += back0; b.back1 += back1; b.fees0Paid += fees0; b.fees1Paid += fees1 };
      case null {};
    };
  };

  /// One swap step committed on a pool: what it took in (its fee included) and the fees it credited to the owners.
  func noteSwap(pid : Nat, in0 : Nat, in1 : Nat, fee0 : Nat, fee1 : Nat) {
    let t = now();
    let g = switch (Map.get(activity, Nat.compare, pid)) { case (?g) g; case null { let g = newRings(t); Map.add(activity, Nat.compare, pid, g); g } };
    func put(b : Bucket, start : Nat64) {
      if (b.start != start) { b.start := start; b.in0 := 0; b.in1 := 0; b.lpFee0 := 0; b.lpFee1 := 0 };
      b.in0 += in0; b.in1 += in1; b.lpFee0 += fee0; b.lpFee1 += fee1;
    };
    let h = t / HOUR_NS; let d = t / DAY_NS;
    put(g.hours[Nat64.toNat(h % 24)], h * HOUR_NS);
    put(g.days[Nat64.toNat(d % 30)], d * DAY_NS);
  };

  /// P.applySwap, with the step noted in the pool's activity.
  func applyCounted(p : P.Pool, pl : P.Plan) : Bool {
    let (l0, l1) = (p.lpFeesPaid0, p.lpFeesPaid1);
    if (not P.applySwap(p, pl)) return false;
    let n = P.planIn(pl);
    noteSwap(p.id, if (pl.zeroForOne) n else 0, if (pl.zeroForOne) 0 else n, p.lpFeesPaid0 - l0 : Nat, p.lpFeesPaid1 - l1 : Nat);
    true
  };

  /// Price move in basis points between two sqrt prices (price = sqrt^2).
  func moveBps(a : Nat, b : Nat) : Nat {
    let pa = a * a;
    let pb = b * b;
    if (pa == 0) return 10_000;
    ((if (pb > pa) pb - pa else pa - pb : Nat) * 10_000) / pa
  };

  type Lane = { #instant; #round; #wait };

  /// Which lane a swap takes. Large (the first pool's price moves more than largeOrderBps): the first
  /// pool's open round. Otherwise, for every pool on the route with an open round: a swap going a way that
  /// round has had waits for the round after it; a swap the other way that would take the pool further than
  /// instantCapBps from the round's opening price joins the first pool's open round. Otherwise instant.
  /// Pure: reads only.
  func lane(hops : [Hop]) : Lane {
    let h0 = hops[0];
    if (moveBps(h0.rec.pool.sqrtPriceX96, h0.plan.sqrtPriceX96) > settings.largeOrderBps) return #round;
    var past = false;
    for (h in hops.values()) {
      switch (Map.get(rounds, Nat.compare, h.rec.pool.id)) {
        case (?rd) {
          let fl = flowView(rd);
          if ((h.plan.zeroForOne and fl.way0) or (not h.plan.zeroForOne and fl.way1)) return #wait;
          if (moveBps(rd.openSqrt, h.plan.sqrtPriceX96) > settings.instantCapBps) past := true;
        };
        case null {};
      };
    };
    if (past) #round else #instant
  };

  /// An order's net input in its round: the pool fee comes off first, as in Round.solve.
  func roundNet(fee : Nat, gross : Nat) : Nat { gross - Nat.min(R.feeOf(gross, fee), gross) : Nat };

  /// Marks the round's current way: the side whose net value is the larger at the opening price (Round.solve's
  /// side test). Marks accumulate until the round clears; a cancel rebuilds them from the orders left.
  func markWay(rd : RoundRec, fl : RoundFlow) {
    if (fl.n0 + fl.n1 == 0) return;
    if (fl.n0 * rd.openSqrt * rd.openSqrt >= fl.n1 * U.Q96 * U.Q96) fl.way0 := true else fl.way1 := true;
  };

  /// The round's flow from its orders (for a round opened by a build that kept no flow), not stored.
  func flowFromOrders(rd : RoundRec) : RoundFlow {
    let fl : RoundFlow = { var n0 = 0; var n1 = 0; var way0 = false; var way1 = false };
    let ?rec = Map.get(pools, Nat.compare, rd.pool) else return fl;
    for (id in List.values(rd.orders)) {
      switch (Map.get(rows, Nat.compare, id)) {
        case (?r) {
          switch (r.stage, r.kind) {
            case (#inRound x, #swap q) {
              if (x == rd.pool) { let n = roundNet(rec.pool.fee, grossOf(r, q)); if (q.tokenIn == rec.token0) fl.n0 += n else fl.n1 += n };
            };
            case _ {};
          };
        };
        case null {};
      };
    };
    markWay(rd, fl);
    fl
  };

  func flowView(rd : RoundRec) : RoundFlow {
    switch (Map.get(flows, Nat.compare, rd.pool)) { case (?fl) fl; case null flowFromOrders(rd) }
  };

  func flowStored(rd : RoundRec) : RoundFlow {
    switch (Map.get(flows, Nat.compare, rd.pool)) {
      case (?fl) fl;
      case null { let fl = flowFromOrders(rd); Map.add(flows, Nat.compare, rd.pool, fl); fl };
    }
  };

  /// The latest due time of the open rounds on a route's pools after the first (0 when none).
  func routeDue(route : [Nat]) : Nat64 {
    var due : Nat64 = 0;
    var i = 1;
    while (i < route.size()) {
      switch (Map.get(rounds, Nat.compare, route[i])) { case (?rd) { if (rd.dueAt > due) due := rd.dueAt }; case null {} };
      i += 1;
    };
    due
  };

  /// Joins the open round of pool p, opening it when there is none, due no earlier than dueMin.
  func joinRound(r : Row, p : P.Pool, z : Bool, gross : Nat, dueMin : Nat64) : ?Text {
    let rd = switch (Map.get(rounds, Nat.compare, p.id)) {
      case (?x) x;
      case null {
        let x : RoundRec = { pool = p.id; openSqrt = p.sqrtPriceX96; dueAt = Nat64.max(now() + Nat64.fromNat(settings.roundSec * 1_000_000_000), dueMin); orders = List.empty<Nat>() };
        Map.add(rounds, Nat.compare, p.id, x);
        Map.add(flows, Nat.compare, p.id, { var n0 = 0; var n1 = 0; var way0 = false; var way1 = false });
        x
      };
    };
    if (List.size(rd.orders) >= settings.maxOrdersPerRound) return ?"the next round is full, try again after it clears";
    let fl = flowStored(rd);
    List.add(rd.orders, r.id);
    if (z) fl.n0 += roundNet(p.fee, gross) else fl.n1 += roundNet(p.fee, gross);
    markWay(rd, fl);
    r.stage := #inRound(p.id);
    r.result := "in the round of pool " # Nat.toText(p.id) # ", clears at " # Nat64.toText(rd.dueAt);
    null
  };

  /// A small swap going an open round's way: it waits for the round after the open one on its first pool.
  /// When the first pool has no open round (the open round is on a further pool of the route), it opens the
  /// first pool's round, due after every open round on its route.
  func waitRound(r : Row, q : SwapReq, p : P.Pool, z : Bool) : ?Text {
    switch (Map.get(rounds, Nat.compare, p.id)) {
      case (?_) {
        let w = switch (Map.get(waiting, Nat.compare, p.id)) {
          case (?x) x;
          case null { let x = List.empty<Nat>(); Map.add(waiting, Nat.compare, p.id, x); x };
        };
        if (List.size(w) >= settings.maxOrdersPerRound) return ?"the next round is full, try again after it clears";
        List.add(w, r.id);
        r.stage := #inRound(p.id);
        r.result := "a large order is settling on pool " # Nat.toText(p.id) # "; yours settles in the round right after it, at one price for everyone in that round";
        null
      };
      case null joinRound(r, p, z, q.amountIn, routeDue(q.route) + 1);
    }
  };

  /// Opens the round after the one that just cleared on pool pid, from the orders waiting for it, at the
  /// cleared price. Due a full round length from now, and after every open round on its orders' routes.
  func openWaiting(pid : Nat, rec : PoolRec) {
    let ?all = Map.take(waiting, Nat.compare, pid) else return;
    if (List.size(all) == 0) return;
    let ids = List.toArray(all);
    let m = Nat.min(ids.size(), settings.maxOrdersPerRound);
    let w = List.fromArray<Nat>(Array.sliceToArray<Nat>(ids, 0, m));
    if (ids.size() > m) Map.add(waiting, Nat.compare, pid, List.fromArray<Nat>(Array.sliceToArray<Nat>(ids, m, ids.size())));
    var due = now() + Nat64.fromNat(settings.roundSec * 1_000_000_000);
    for (id in List.values(w)) {
      switch (Map.get(rows, Nat.compare, id)) {
        case (?r) { switch (r.kind) { case (#swap q) { let d = routeDue(q.route); if (d >= due) due := d + 1 }; case _ {} } };
        case null {};
      };
    };
    let rd : RoundRec = { pool = pid; openSqrt = rec.pool.sqrtPriceX96; dueAt = due; orders = w };
    Map.add(rounds, Nat.compare, pid, rd);
    Map.add(flows, Nat.compare, pid, flowFromOrders(rd));
    for (id in List.values(w)) {
      switch (Map.get(rows, Nat.compare, id)) {
        case (?r) { switch (r.stage) { case (#inRound x) { if (x == pid) r.result := "in the round of pool " # Nat.toText(pid) # ", clears at " # Nat64.toText(due) }; case _ {} } };
        case null {};
      };
    };
  };

  public type SwapArgs = {
    tokenIn : Principal; amountIn : Nat; route : [Nat]; tokenOut : Principal; minOut : Nat;
    sqrtPriceLimitX96 : ?Nat; deadlineSec : ?Nat; to : ?Account; fromSubaccount : ?Blob;
  };
  public type Receipt = { row : Nat; stage : Text; result : Text; legs : [LegView]; compacted : ?{ chainIndex : Nat } };
  public type LegView = { id : Nat; token : Principal; amount : Nat; to : Account; state : Text; why : Text };

  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {
    switch (B.first([(B.amount(a.amountIn), B.AMOUNT_MSG), (B.amount(a.minOut), B.AMOUNT_MSG), (B.ids(a.route), B.ID_MSG), (B.optSqrtPrice(a.sqrtPriceLimitX96), B.PRICE_MSG), (B.deadline(a.deadlineSec), B.DEADLINE_MSG)])) { case (?e) return #err(e); case null {} };
    if (not subOk(a.fromSubaccount) or not acctOk(a.to)) return #err(SUB_MSG);
    if (paused) return #err("trading paused");
    if (a.amountIn == 0) return #err("amount is zero");
    switch (tokenOpen(a.tokenIn)) { case (?e) return #err(e); case null {} };
    switch (tokenOpen(a.tokenOut)) { case (?e) return #err(e); case null {} };
    // the route: the one given, or the best one found now (fixed in the row; re-planned at commit)
    let route = if (a.route.size() > 0) a.route else {
      switch (best(a.tokenIn, a.amountIn, a.tokenOut)) { case (?(rt, _)) rt; case null return #err("no route") }
    };
    for (pid in route.values()) { switch (poolStopped(pid)) { case (?e) return #err(e); case null {} } };
    // plan first (pure), so a request that cannot work never pulls anything
    switch (planRoute(a.tokenIn, a.amountIn, route, a.sqrtPriceLimitX96)) {
      case (#err e) return #err(e);
      case (#ok((hops, out, _))) {
        if (hops[hops.size() - 1].tokenOut != a.tokenOut) return #err("route ends in another token");
        if (out == 0) return #err("nothing to fill at this price");
        let instant = switch (lane(hops)) { case (#instant) true; case _ false };
        if (out < a.minOut and instant) return #err("output below your minimum (quote " # Nat.toText(out) # ")");
      };
    };
    meterEntry := Prim.performanceCounter(0); if (meterEntry > meterEntryMax) meterEntryMax := meterEntry;
    let ?t = Map.get(tokens, Principal.compare, a.tokenIn) else return #err("token not listed");
    if (t.inFlight >= settings.maxInFlightPerToken) return #err("token busy, try again");
    switch (await* payable([(a.tokenIn, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn)])) { case (?e) return #err(e); case null {} };
    // the checks that guard writing, again after the reads
    if (paused) return #err("trading paused");
    switch (tokenOpen(a.tokenIn)) { case (?e) return #err(e); case null {} };
    switch (tokenOpen(a.tokenOut)) { case (?e) return #err(e); case null {} };
    if (t.inFlight >= settings.maxInFlightPerToken) return #err("token busy, try again");
    let deadline = now() + Nat64.fromNat(Nat.min(switch (a.deadlineSec) { case (?d) d; case null settings.defaultDeadlineSec }, 86_400) * 1_000_000_000);
    let r = newRow(caller, #swap({
      tokenIn = a.tokenIn; amountIn = a.amountIn; route; tokenOut = a.tokenOut; minOut = a.minOut;
      sqrtPriceLimitX96 = a.sqrtPriceLimitX96; deadline; to = switch (a.to) { case (?x) x; case null { { owner = caller; subaccount = null } } };
    }));
    ignore newPull(r, a.tokenIn, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn);
    await* advance(r);
    entryReply(r)
  };

  // ── Routing: every path of at most three pools through the hub tokens ────────────

  let ALL_FEES : [Nat] = [500, 3000, 10000];

  func pairPools(a : Principal, b : Principal) : [Nat] { poolsBetween(a, b) };

  func poolsBetween(a : Principal, b : Principal) : [Nat] {
    let (x, y) = if (Principal.compare(a, b) == #less) (a, b) else (b, a);
    Array.filterMap<Nat, Nat>(ALL_FEES, func(f) { Map.get(pairs, Text.compare, pairKey(x, y, f)) })
  };

  /// Candidate routes in a fixed order: direct, one hub, two hubs.
  func candidates(tin : Principal, tout : Principal) : [[Nat]] {
    // a stopped pool is never a candidate
    func poolsBetween(a : Principal, b : Principal) : [Nat] { Array.filter<Nat>(pairPools(a, b), func(id) { poolStopped(id) == null }) };
    let out = List.empty<[Nat]>();
    for (p in poolsBetween(tin, tout).values()) List.add(out, [p]);
    let hubs = Array.filter<Principal>(settings.hubs, func(h) { h != tin and h != tout });
    for (h in hubs.values()) {
      for (p1 in poolsBetween(tin, h).values()) { for (p2 in poolsBetween(h, tout).values()) List.add(out, [p1, p2]) };
    };
    for (h1 in hubs.values()) {
      for (h2 in hubs.values()) {
        if (h1 != h2) {
          for (p1 in poolsBetween(tin, h1).values()) {
            for (p2 in poolsBetween(h1, h2).values()) {
              for (p3 in poolsBetween(h2, tout).values()) List.add(out, [p1, p2, p3]);
            };
          };
        };
      };
    };
    List.toArray(out)
  };

  /// The route with the most output (ties: fewer pools, then the earlier candidate). Quotes walk the
  /// real ticks under the same tick cap as a swap.
  func best(tin : Principal, amt : Nat, tout : Principal) : ?([Nat], Nat) {
    var top : ?([Nat], Nat) = null;
    for (rt in candidates(tin, tout).values()) {
      switch (planRoute(tin, amt, rt, null)) {
        case (#ok((hops, o, _))) {
          if (hops[hops.size() - 1].tokenOut == tout) {
            switch top {
              case null top := ?(rt, o);
              case (?(brt, bo)) { if (o > bo or (o == bo and rt.size() < brt.size())) top := ?(rt, o) };
            };
          };
        };
        case (#err _) {};
      };
    };
    top
  };

  public query func bestRoute(tokenIn : Principal, amountIn : Nat, tokenOut : Principal) : async ?{ route : [Nat]; out : Nat } {
    if (not B.amount(amountIn)) return null;
    switch (best(tokenIn, amountIn, tokenOut)) { case (?(rt, o)) ?{ route = rt; out = o }; case null null }
  };
  public query func routeCandidates(tokenIn : Principal, tokenOut : Principal) : async [[Nat]] { candidates(tokenIn, tokenOut) };

  // ── Batch rounds ────────────────────────────────────────────────────────────────────

  /// Cancel a large order before its round clears; the input comes back through the journal.
  /// An exit: no pause check.
  public shared ({ caller }) func cancelOrder(row : Nat) : async { #ok : Receipt; #err : Text } {
    if (not B.id(row)) return #err(B.ID_MSG);
    let ?r = Map.get(rows, Nat.compare, row) else return #err("no order");
    if (r.caller != caller) return #err("not your order");
    switch (r.stage) {
      case (#inOpening lid) {
        switch (Map.get(launches, Nat.compare, lid)) {
          case (?l) {
            let rest = List.filter<Nat>(l.opening, func(id) { id != row });
            List.clear(l.opening);
            for (id in List.values(rest)) List.add(l.opening, id);
          };
          case null {};
        };
        refundRow(r, "cancelled");
        await* advance(r);
        return #ok(receipt(r));
      };
      case _ {};
    };
    let pid = switch (r.stage) { case (#inRound p) p; case _ return #err("not waiting in a round") };
    let #swap(q) = r.kind else return #err("not a swap");
    switch (Map.get(rounds, Nat.compare, pid)) {
      case (?rd) {
        if (List.find<Nat>(rd.orders, func(id) { id == row }) != null) {
          let rest = List.filter<Nat>(rd.orders, func(id) { id != row });
          List.clear(rd.orders);
          for (id in List.values(rest)) List.add(rd.orders, id);
          // the flow and both marks again from the orders left: a cancelled order marks no way
          Map.add(flows, Nat.compare, pid, flowFromOrders(rd));
        };
      };
      case null {};
    };
    switch (Map.get(waiting, Nat.compare, pid)) {
      case (?w) {
        let rest = List.filter<Nat>(w, func(id) { id != row });
        List.clear(w);
        for (id in List.values(rest)) List.add(w, id);
      };
      case null {};
    };
    returnRest(r, q, "cancelled");
    await* advance(r);
    #ok(receipt(r))
  };

  /// The smallest output a fill accepts in a round: at least 1, and, when the order gave a price limit, the
  /// amount the fill's input (`input`: what the round takes, its fee included) buys at that price (checked on the
  /// first pool's output). The order's minOut is checked on its output separately.
  func roundFloor(q : SwapReq, zeroForOne : Bool, input : Nat) : Nat {
    switch (q.sqrtPriceLimitX96) {
      case (?l) {
        let lim = if (zeroForOne) (input * l * l) / (U.Q96 * U.Q96) else (input * U.Q96 * U.Q96) / (l * l);
        Nat.max(1, lim)
      };
      case null 1;
    }
  };

  /// Continues a route after its first pool. `view` gives the pool to plan on (a scratch view while
  /// solving, the real pool when applying) and `apply` writes the plan to it. The same function runs
  /// in both phases, in the same order from the same state, so both give the same numbers.
  func tail(tok0 : Principal, amt0 : Nat, rest : [Nat], view : Nat -> ?P.Pool, apply : (P.Pool, P.Plan) -> Bool) : ?(Nat, [(Principal, Nat)]) {
    var tok = tok0;
    var amt = amt0;
    let left = List.empty<(Principal, Nat)>();
    for (pid in rest.values()) {
      let ?rec = Map.get(pools, Nat.compare, pid) else return null;
      switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) { case (null, null) {}; case _ return null };
      if (poolStopped(pid) != null) return null;
      let ?p = view(pid) else return null;
      let z = if (tok == rec.token0) true else if (tok == rec.token1) false else return null;
      if (amt == 0) return ?(0, List.toArray(left));
      switch (P.planSwap(p, z, amt, extreme(z), settings.tickCap)) {
        case (#err _) return null;
        case (#ok pl) {
          let resIn = if (z) p.reserve0 else p.reserve1;
          if (resIn + P.planIn(pl) >= P.RESERVE_CAP) return null;
          if (not apply(p, pl)) return null;
          if (P.planIn(pl) < amt) List.add(left, (tok, amt - P.planIn(pl) : Nat));
          tok := if (z) rec.token1 else rec.token0;
          amt := P.planOut(pl);
        };
      };
    };
    ?(amt, List.toArray(left))
  };

  type Live = { r : Row; q : SwapReq; z : Bool; g : Nat };

  /// An order leaves its round: what is left of its input comes back whole. An order with earlier fills ends
  /// committed (its outputs are paid); one with none ends refused.
  func returnRest(r : Row, q : SwapReq, why : Text) {
    let left = grossOf(r, q);
    subFrom(escrow, q.tokenIn, left);
    switch (Map.take(carries, Nat.compare, r.id)) {
      case (?c) {
        addLeg(r, q.tokenIn, r.caller, backTo(r, q.tokenIn), left, "unfilled part");
        r.result := carryText(c) # "; " # why # ", the rest returned";
        r.stage := #committed;
      };
      case null {
        addLeg(r, q.tokenIn, r.caller, backTo(r, q.tokenIn), left, "refund");
        r.stage := #refused(why);
      };
    };
  };

  /// The order's minOut, prorated to the input a fill uses (rounded up): ceil(minOut * input / amountIn).
  func minShare(q : SwapReq, input : Nat) : Nat { if (q.amountIn == 0) q.minOut else (q.minOut * input + q.amountIn - 1) / q.amountIn };

  /// Clears one pool's round in one synchronous step.
  func clearRound(pid : Nat) {
    let ?rd = Map.get(rounds, Nat.compare, pid) else return;
    if (paused) return; // orders wait; cancelling stays open
    Map.remove(rounds, Nat.compare, pid);
    Map.remove(flows, Nat.compare, pid);
    let ?rec = Map.get(pools, Nat.compare, pid) else return;
    let p = rec.pool;
    let refunds = List.empty<(Row, SwapReq, Text)>();
    var live = List.empty<Live>();
    for (id in List.values(rd.orders)) {
      switch (Map.get(rows, Nat.compare, id)) {
        case (?r) {
          switch (r.stage, r.kind) {
            case (#inRound x, #swap q) {
              if (x == pid) {
                let z = q.tokenIn == rec.token0;
                let closed = switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) { case (null, null) null; case (?e, _) ?e; case (_, ?e) ?e };
                switch closed {
                  case (?e) List.add(refunds, (r, q, e));
                  case null { if (now() > q.deadline) List.add(refunds, (r, q, "deadline passed")) else List.add(live, { r; q; z; g = grossOf(r, q) }) };
                };
              };
            };
            case _ {};
          };
        };
        case null {};
      };
    };
    // solve; while some order misses its minimum, the newest such order leaves and the round is solved
    // again (Tachyon's rule). Past the instruction budget, all such orders leave at once.
    var result : ?(R.Result, [(Nat, [(Principal, Nat)])], RoundLeg) = null;
    label fix while (List.size(live) > 0) {
      let arr = List.toArray(live);
      let res = R.solve(p, Array.map<Live, R.Order>(arr, func(o) { { id = o.r.id; zeroForOne = o.z; gross = o.g } }), settings.tickCap);
      let overlay = Map.empty<Nat, P.Pool>();
      func view(id : Nat) : ?P.Pool {
        switch (Map.get(overlay, Nat.compare, id)) {
          case (?s) ?s;
          case null { switch (Map.get(pools, Nat.compare, id)) { case (?x) { let s = P.scratch(x.pool); Map.add(overlay, Nat.compare, id, s); ?s }; case null null } };
        }
      };
      let finals = List.empty<(Nat, [(Principal, Nat)])>();
      let failing = List.empty<Nat>();
      var k = 0;
      for (o in arr.values()) {
        let fl = res.fills[k];
        let floor = roundFloor(o.q, o.z, o.g - fl.refund : Nat);
        var fin = fl.out;
        var left : [(Principal, Nat)] = [];
        var ok = fl.out >= floor;
        if (ok and o.q.route.size() > 1) {
          let mid = if (o.z) rec.token1 else rec.token0;
          switch (tail(mid, fl.out, Array.sliceToArray<Nat>(o.q.route, 1, o.q.route.size()), view, P.applyScratch)) {
            case (?(f, l)) { fin := f; left := l };
            case null ok := false;
          };
        };
        if (not ok or fin < Nat.max(minShare(o.q, o.g - fl.refund : Nat), 1)) List.add(failing, o.r.id);
        List.add(finals, (fin, left));
        k += 1;
      };
      // the leg as it applies: planned on the pool after the round's fees are credited, since crediting moves
      // the fee growth that the leg carries and records at each tick it crosses
      let leg = roundLeg(p, res);
      if (not res.consistent or (switch leg { case (#bad) true; case _ false })) {
        // the engine's plan disagrees with the quotes it was solved on: apply nothing, return every order
        for (o in arr.values()) List.add(refunds, (o.r, o.q, "the round could not be priced"));
        live := List.empty<Live>();
        break fix;
      };
      if (List.size(failing) == 0) { result := ?(res, List.toArray(finals), leg); break fix };
      let all = Prim.performanceCounter(0) > 20_000_000_000;
      var victim = 0;
      for (id in List.values(failing)) { if (id > victim) victim := id };
      let keep = List.empty<Live>();
      for (o in arr.values()) {
        let out = if (all) List.find<Nat>(failing, func(x) { x == o.r.id }) != null else o.r.id == victim;
        if (out) List.add(refunds, (o.r, o.q, "minimum not met in the round")) else List.add(keep, o);
      };
      live := keep;
    };
    // apply: refunds, fees, the pool leg, dust, payouts
    for ((r, q, why) in List.values(refunds)) returnRest(r, q, why);
    let carried = List.empty<Nat>();
    switch result {
      case null {};
      case (?(res, finals, leg)) {
        let arr = List.toArray(live);
        // what each order uses leaves escrow; its unfilled part stays there for its next round
        var k0 = 0;
        for (o in arr.values()) { subFrom(escrow, o.q.tokenIn, o.g - res.fills[k0].refund : Nat); k0 += 1 };
        let (lp0, lp1) = (p.lpFeesPaid0, p.lpFeesPaid1);
        P.addFees(p, res.zeroIn, res.feeA);
        P.addFees(p, not res.zeroIn, res.feeB);
        switch (leg) { case (#leg pl) { if (not P.applySwap(p, pl)) Runtime.trap("round leg after check") }; case (#none or #bad) {} };
        P.addFees(p, res.zeroIn, res.dustA);
        P.addFees(p, not res.zeroIn, res.dustB);
        do {
          var in0 = 0; var in1 = 0; var kk = 0;
          for (o in arr.values()) { let fl = res.fills[kk]; if (o.z) in0 += fl.fee + fl.used else in1 += fl.fee + fl.used; kk += 1 };
          noteSwap(p.id, in0, in1, p.lpFeesPaid0 - lp0 : Nat, p.lpFeesPaid1 - lp1 : Nat);
        };
        var k = 0;
        for (o in arr.values()) {
          let fl = res.fills[k];
          let (fin0, _) = finals[k];
          let mid = if (o.z) rec.token1 else rec.token0;
          var unfilled : [(Principal, Nat)] = [];
          var fin = fl.out;
          if (o.q.route.size() > 1) {
            switch (tail(mid, fl.out, Array.sliceToArray<Nat>(o.q.route, 1, o.q.route.size()), func(id) { switch (Map.get(pools, Nat.compare, id)) { case (?x) ?x.pool; case null null } }, applyCounted)) {
              case (?(f, left)) {
                fin := f;
                for ((t, a) in left.values()) addLeg(o.r, t, o.r.caller, backTo(o.r, t), a, "unfilled part");
                unfilled := Array.concat(unfilled, left);
              };
              case null Runtime.trap("round route after check");
            };
            if (fin != fin0) Runtime.trap("round route differs from its check");
          };
          addLeg(o.r, o.q.tokenOut, o.r.caller, o.q.to, fin, "swap output");
          let line = "round rate " # Nat.toText(res.rNum) # "/" # Nat.toText(res.rDen) # ", out " # Nat.toText(fin) # unfilledText(unfilled);
          let c = switch (Map.get(carries, Nat.compare, o.r.id)) {
            case (?c) c;
            case null { let c : Carry = { var left = 0; var out = 0; var rounds = 0 }; c };
          };
          c.out += fin; c.rounds += 1;
          if (fl.refund > 0) {
            // the unfilled part waits for this pool's next round; the row stays in the round
            c.left := fl.refund;
            Map.add(carries, Nat.compare, o.r.id, c);
            List.add(carried, o.r.id);
            o.r.result := line # "; " # Nat.toText(fl.refund) # " left, in the next round (" # carryText(c) # ")";
          } else {
            Map.remove(carries, Nat.compare, o.r.id);
            o.r.result := line # (if (c.rounds > 1) " (" # carryText(c) # ")" else "");
            o.r.stage := #committed;
          };
          k += 1;
        };
      };
    };
    // carried orders join the waiting ones for the next round, in id order (Round.solve takes increasing ids)
    if (List.size(carried) > 0) {
      let w = switch (Map.get(waiting, Nat.compare, pid)) {
        case (?x) x;
        case null { let x = List.empty<Nat>(); Map.add(waiting, Nat.compare, pid, x); x };
      };
      let merged = Array.sort<Nat>(Array.concat<Nat>(List.toArray(carried), List.toArray(w)), Nat.compare);
      List.clear(w);
      for (id in merged.values()) List.add(w, id);
    };
    openWaiting(pid, rec);
    meterClear := Prim.performanceCounter(0);
    if (meterClear > meterClearMax) meterClearMax := meterClear;
  };

  type RoundLeg = { #none; #leg : P.Plan; #bad };
  /// The round's pool leg planned on a copy of the pool with the round's fees already credited (the fees go
  /// to the liquidity in range at the opening price). #bad when it differs from what the round was solved on.
  func roundLeg(p : P.Pool, res : R.Result) : RoundLeg {
    if (res.x == 0) return #none;
    let s = P.scratch(p);
    P.addFees(s, res.zeroIn, res.feeA);
    P.addFees(s, not res.zeroIn, res.feeB);
    switch (P.planSwapFee(s, res.zeroIn, res.x, R.extreme(res.zeroIn), settings.tickCap, 0)) {
      case (#ok pl) { if (pl.capped or P.planIn(pl) != res.x or P.planOut(pl) != res.f) #bad else #leg(pl) };
      case (#err _) #bad;
    }
  };

  /// The rounds to clear now, in due-time order, then pool id: a round opened behind another (an order whose route
  /// crosses it) clears after it. A stopped pool's round waits for its breaker to be cleared.
  func dueRounds() : [Nat] {
    if (paused) return [];
    let due = List.empty<(Nat64, Nat)>();
    for ((pid, rd) in Map.entries(rounds)) { if (rd.dueAt <= now() and poolStopped(pid) == null) List.add(due, (rd.dueAt, pid)) };
    let ordered = Array.sort<(Nat64, Nat)>(List.toArray(due), func(a, b) { switch (Nat64.compare(a.0, b.0)) { case (#equal) Nat.compare(a.1, b.1); case o o } });
    Array.map<(Nat64, Nat), Nat>(ordered, func(x) { x.1 })
  };

  func openingDue(l : LaunchRec) : Bool { l.stage == #opening and now() >= l.openingEnds and Map.get(openingBreakers, Nat.compare, l.id) == null };

  /// The openings to settle now, by launch id.
  func dueOpenings() : [Nat] {
    if (paused) return [];
    let out = List.empty<Nat>();
    for (l in Map.values(launches)) { if (openingDue(l)) List.add(out, l.id) };
    List.toArray(out)
  };

  /// One clearing pass: every due round, then every due opening, each in its own message. A
  /// trap in one undoes only that one; the pass stops its pool (or its opening) with the reason, and goes on.
  func clearPass() : async () {
    if (clearing) return;
    let ds = dueRounds();
    let os = dueOpenings();
    if (ds.size() == 0 and os.size() == 0) return; // an idle tick makes no call
    clearing := true;
    passesNow += 1;
    if (passesNow > meterPassesMax) meterPassesMax := passesNow;
    try {
      for (pid in ds.values()) {
        clearStarted := null;
        try { await clearOne(pid) } catch (e) { if (clearStarted == ?pid) tripRound(pid, "the round's clear failed: " # Error.message(e)) };
      };
      for (lid in os.values()) {
        settleStarted := null;
        try { await settleOne(lid) } catch (e) { if (settleStarted == ?lid) tripOpening(lid, "the opening's settle failed: " # Error.message(e)) };
      };
    } finally {
      clearing := false;
      passesNow -= 1;
    };
  };

  func roundTimer() : async () { await clearPass() };
  func meterClearPeak() { let c = Prim.performanceCounter(0); meterLastClear := c; if (c > meterClearMax) meterClearMax := c };
  /// Anyone: runs a clearing pass now (the same pass as the timer's; it returns at once while one runs).
  public func clearRounds() : async () { await clearPass() };

  /// One round's clear, in a message of its own. Only the exchange calls it; the round must still be due.
  public shared ({ caller }) func clearOne(pid : Nat) : async () {
    if (caller != self_()) Runtime.trap("only the exchange clears a round");
    let still = switch (Map.get(rounds, Nat.compare, pid)) { case (?rd) rd.dueAt <= now() and poolStopped(pid) == null and not paused; case null false };
    if (not still) { meterClearSkips += 1; return };
    // the mark is committed at this await: a trap in the clear below undoes the clear and leaves the mark
    clearStarted := ?pid;
    try { await (async ()) } catch (_) { clearStarted := null; return };
    let again = switch (Map.get(rounds, Nat.compare, pid)) { case (?rd) rd.dueAt <= now() and poolStopped(pid) == null and not paused; case null false };
    if (not again) { clearStarted := null; meterClearSkips += 1; return };
    clearRound(pid);
    clearStarted := null;
    meterClears += 1;
    meterClearPeak();
  };

  /// One launch opening's settle, in a message of its own. Only the exchange calls it; it must still be due.
  public shared ({ caller }) func settleOne(lid : Nat) : async () {
    if (caller != self_()) Runtime.trap("only the exchange settles an opening");
    let ?l = Map.get(launches, Nat.compare, lid) else { meterClearSkips += 1; return };
    if (paused or not openingDue(l)) { meterClearSkips += 1; return };
    settleStarted := ?lid;
    try { await (async ()) } catch (_) { settleStarted := null; return };
    if (paused or not openingDue(l)) { settleStarted := null; meterClearSkips += 1; return };
    clearOpening(l);
    settleStarted := null;
    meterClears += 1;
    meterClearPeak();
  };

  /// A round whose clear trapped: its pool takes no new order, and its orders stay in the round, where each can be
  /// cancelled (cancelOrder returns its input).
  func tripRound(pid : Nat, why : Text) { Map.add(poolBreakers, Nat.compare, pid, why) };
  func tripOpening(lid : Nat, why : Text) { Map.add(openingBreakers, Nat.compare, lid, why) };

  /// The stopped pools and openings, with their reasons.
  public query func stopped() : async { pools : [(Nat, Text)]; openings : [(Nat, Text)] } {
    { pools = Iter.toArray(Map.entries(poolBreakers)); openings = Iter.toArray(Map.entries(openingBreakers)) }
  };

  public type RoundView = { pool : Nat; openSqrt : Nat; dueAt : Nat64; orders : [Nat] };
  public type NextRoundView = { waiting : [Nat]; way0 : Bool; way1 : Bool; n0 : Nat; n1 : Nat };
  /// The orders waiting for the round after the open one on a pool, and the open round's flow and ways.
  public query func getNextRound(pid : Nat) : async NextRoundView {
    if (not B.id(pid)) return { waiting = []; way0 = false; way1 = false; n0 = 0; n1 = 0 };
    let w = switch (Map.get(waiting, Nat.compare, pid)) { case (?x) List.toArray(x); case null [] };
    switch (Map.get(rounds, Nat.compare, pid)) {
      case (?rd) { let fl = flowView(rd); { waiting = w; way0 = fl.way0; way1 = fl.way1; n0 = fl.n0; n1 = fl.n1 } };
      case null { { waiting = w; way0 = false; way1 = false; n0 = 0; n1 = 0 } };
    }
  };
  public query func getRound(pid : Nat) : async ?RoundView {
    if (not B.id(pid)) return null;
    switch (Map.get(rounds, Nat.compare, pid)) { case (?rd) ?{ pool = rd.pool; openSqrt = rd.openSqrt; dueAt = rd.dueAt; orders = List.toArray(rd.orders) }; case null null }
  };

  // ── Liquidity ──────────────────────────────────────────────────────────────────────

  // a caller-supplied subaccount is exactly 32 bytes (ICRC-1); anything else is refused before any write
  func subOk(b : ?Blob) : Bool { switch b { case (?x) x.size() == 32; case null true } };
  func acctOk(a : ?Account) : Bool { switch a { case (?x) subOk(x.subaccount); case null true } };
  let SUB_MSG = "a subaccount is 32 bytes";

  /// ", unfilled <amount> <symbol>" for each part returned unfilled, in the order the legs were written.
  func unfilledText(xs : [(Principal, Nat)]) : Text {
    var t = "";
    for ((tok, amt) in xs.values()) {
      let sym = switch (Map.get(tokens, Principal.compare, tok)) { case (?i) i.symbol; case null Principal.toText(tok) };
      t #= ", unfilled " # Nat.toText(amt) # " " # sym;
    };
    t
  };

  func pairKey(t0 : Principal, t1 : Principal, fee : Nat) : Text { Principal.toText(t0) # "|" # Principal.toText(t1) # "|" # Nat.toText(fee) };

  /// periphery LiquidityAmounts.getLiquidityForAmounts (same rounding as Uniswap v3-periphery).
  func liquidityForAmounts(sp : Nat, sa : Nat, sb : Nat, a0 : Nat, a1 : Nat) : Nat {
    let (lo, hi) = if (sa > sb) (sb, sa) else (sa, sb);
    func l0(x : Nat, y : Nat, amt : Nat) : Nat { let i = (x * y) / U.Q96; if (y == x) 0 else (amt * i) / (y - x) };
    func l1(x : Nat, y : Nat, amt : Nat) : Nat { if (y == x) 0 else (amt * U.Q96) / (y - x) };
    if (sp <= lo) l0(lo, hi, a0) else if (sp < hi) Nat.min(l0(sp, hi, a0), l1(lo, sp, a1)) else l1(lo, hi, a1)
  };

  /// Sizes a new position (pure): the largest liquidity whose rounded-up amounts fit in what is paid,
  /// and every size check. Used at entry (before any payment) and again at commit.
  func sizeAdd(p : P.Pool, token0 : Principal, token1 : Principal, lower : Int, upper : Int, amount0 : Nat, amount1 : Nat, minLiquidity : Nat, owner : Principal) : { #ok : Nat; #err : Text } {
    let sl = switch (TM.getSqrtRatioAtTick(lower)) { case (?v) v; case null return #err("bad lower tick") };
    let su = switch (TM.getSqrtRatioAtTick(upper)) { case (?v) v; case null return #err("bad upper tick") };
    if (lower >= upper or lower % p.spacing != 0 or upper % p.spacing != 0) return #err("bad tick range");
    var liq = liquidityForAmounts(p.sqrtPriceX96, sl, su, amount0, amount1);
    if (liq >= 2 ** 127) liq := 2 ** 127 - 1;
    // the rounded-up amounts must fit in what was paid: step down until they do (at most a few steps)
    var tries = 0;
    label fit while (liq > 0 and tries < 8) {
      let (n0, n1) = amountsFor(p, lower, upper, sl, su, liq);
      if (n0 <= amount0 and n1 <= amount1) break fit;
      liq -= 1; tries += 1;
    };
    if (liq == 0 or liq < minLiquidity) return #err("liquidity below your minimum");
    let (n0, n1) = amountsFor(p, lower, upper, sl, su, liq);
    if (n0 > amount0 or n1 > amount1) return #err("amounts do not fit");
    let ?ti0 = Map.get(tokens, Principal.compare, token0) else return #err("token not listed");
    let ?ti1 = Map.get(tokens, Principal.compare, token1) else return #err("token not listed");
    if (n0 < ti0.minPosition and n1 < ti1.minPosition) return #err("position below the minimum size");
    if (p.reserve0 + n0 >= P.RESERVE_CAP or p.reserve1 + n1 >= P.RESERVE_CAP) return #err("pool at its reserve cap");
    if (ownedCount(owner) >= settings.maxPositionsPerOwner) return #err("too many positions");
    #ok liq
  };

  func commitAdd(r : Row, q : AddReq, refundAll : Text -> ()) {
    if (paused) return refundAll("deposits paused");
    if (now() > q.deadline) return refundAll("deadline passed");
    // find or open the pool (opening happens here, after payment, so a failed payment leaves nothing)
    var fresh = false; // a new pool is registered only once the position fits
    let rec : PoolRec = switch (q.pool, q.open) {
      case (?pid, _) { switch (Map.get(pools, Nat.compare, pid)) { case (?x) x; case null return refundAll("no pool") } };
      case (null, ?o) {
        switch (Map.get(pairs, Text.compare, pairKey(o.token0, o.token1, o.fee))) {
          case (?pid) { switch (Map.get(pools, Nat.compare, pid)) { case (?x) x; case null return refundAll("no pool") } };
          case null {
            if (not S.hasTier(settings, o.fee)) return refundAll("fee level not open");
            if (onCurve(o.token0) or onCurve(o.token1)) return refundAll("a launch token trades on its curve until it graduates");
            let ?pool = P.create(newId(), o.fee, o.sqrtPriceX96, settings.daoFeeDen) else return refundAll("bad price");
            fresh := true;
            { pool; token0 = o.token0; token1 = o.token1 }
          };
        }
      };
      case (null, null) return refundAll("no pool given");
    };
    switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) { case (null, null) {}; case (?e, _) return refundAll(e); case (_, ?e) return refundAll(e) };
    let p = rec.pool;
    let liq = switch (sizeAdd(p, rec.token0, rec.token1, q.lower, q.upper, q.amount0, q.amount1, q.minLiquidity, r.caller)) {
      case (#ok l) l; case (#err e) return refundAll(e);
    };
    let posId = newId();
    switch (P.mint(p, posId, q.lower, q.upper, liq)) {
      case (#err e) return refundAll("mint: " # e);
      case (#ok((a0, a1))) {
        if (fresh) {
          Map.add(pools, Nat.compare, p.id, rec);
          Map.add(activity, Nat.compare, p.id, newRings(now()));
          Map.add(pairs, Text.compare, pairKey(rec.token0, rec.token1, p.fee), p.id);
        };
        Map.add(positions, Nat.compare, posId, { owner = r.caller; pool = p.id; locked = false });
        own(r.caller, posId, a0, a1);
        subFrom(escrow, rec.token0, q.amount0);
        subFrom(escrow, rec.token1, q.amount1);
        addLeg(r, rec.token0, r.caller, backTo(r, rec.token0), q.amount0 - a0 : Nat, "unused deposit");
        addLeg(r, rec.token1, r.caller, backTo(r, rec.token1), q.amount1 - a1 : Nat, "unused deposit");
        r.result := "position " # Nat.toText(posId) # " liquidity " # Nat.toText(liq);
        r.stage := #committed;
      };
    };
  };

  func amountsFor(p : P.Pool, lower : Int, upper : Int, sl : Nat, su : Nat, liq : Nat) : (Nat, Nat) {
    func u(x : ?Nat) : Nat { switch x { case (?v) v; case null U.MAX_U256 } };
    if (p.tick < lower) (u(SP.getAmount0Delta(sl, su, liq, true)), 0)
    else if (p.tick < upper) (u(SP.getAmount0Delta(p.sqrtPriceX96, su, liq, true)), u(SP.getAmount1Delta(sl, p.sqrtPriceX96, liq, true)))
    else (0, u(SP.getAmount1Delta(sl, su, liq, true)))
  };

  public type AddArgs = {
    pool : ?Nat; open : ?{ tokenA : Principal; tokenB : Principal; fee : Nat; sqrtPriceX96 : Nat };
    lower : Int; upper : Int; amount0 : Nat; amount1 : Nat; minLiquidity : Nat; deadlineSec : ?Nat; fromSubaccount : ?Blob;
  };

  /// Add liquidity to a pool, or open a pool and add its first liquidity, in one call.
  /// For `open`, token0/token1 are tokenA/tokenB sorted by ledger id, and amount0/amount1 follow that order.
  public shared ({ caller }) func addLiquidity(a : AddArgs) : async { #ok : Receipt; #err : Text } {
    switch (B.first([(B.optId(a.pool), B.ID_MSG), (B.amount(a.amount0), B.AMOUNT_MSG), (B.amount(a.amount1), B.AMOUNT_MSG), (B.amount(a.minLiquidity), B.AMOUNT_MSG), (B.tick(a.lower), B.TICK_MSG), (B.tick(a.upper), B.TICK_MSG), (B.deadline(a.deadlineSec), B.DEADLINE_MSG),
      (switch (a.open) { case (?o) B.amount(o.fee); case null true }, B.AMOUNT_MSG), (switch (a.open) { case (?o) B.sqrtPrice(o.sqrtPriceX96); case null true }, B.PRICE_MSG)])) { case (?e) return #err(e); case null {} };
    if (not subOk(a.fromSubaccount)) return #err(SUB_MSG);
    if (paused) return #err("deposits paused");
    let (t0, t1, open) = switch (a.pool, a.open) {
      case (?pid, _) { let ?rec = Map.get(pools, Nat.compare, pid) else return #err("no pool"); (rec.token0, rec.token1, null) };
      case (null, ?o) {
        if (o.tokenA == o.tokenB) return #err("same token");
        let (x, y) = if (Principal.compare(o.tokenA, o.tokenB) == #less) (o.tokenA, o.tokenB) else (o.tokenB, o.tokenA);
        if (not S.hasTier(settings, o.fee)) return #err("fee level not open");
        if (onCurve(o.tokenA) or onCurve(o.tokenB)) return #err("a launch token trades on its curve until it graduates");
        if (TM.getTickAtSqrtRatio(o.sqrtPriceX96) == null) return #err("bad price");
        (x, y, ?{ token0 = x; token1 = y; fee = o.fee; sqrtPriceX96 = o.sqrtPriceX96 })
      };
      case (null, null) return #err("give a pool or open one");
    };
    switch (tokenOpen(t0), tokenOpen(t1)) { case (null, null) {}; case (?e, _) return #err(e); case (_, ?e) return #err(e) };
    if (a.amount0 == 0 and a.amount1 == 0) return #err("nothing to add");
    // size it now against the current state, so a request that cannot work never pulls anything
    let view : ?P.Pool = switch (a.pool, open) {
      case (?pid, _) { switch (Map.get(pools, Nat.compare, pid)) { case (?x) ?x.pool; case null null } };
      case (null, ?o) {
        switch (Map.get(pairs, Text.compare, pairKey(o.token0, o.token1, o.fee))) {
          case (?pid) { switch (Map.get(pools, Nat.compare, pid)) { case (?x) ?x.pool; case null null } };
          case null P.create(0, o.fee, o.sqrtPriceX96, settings.daoFeeDen);
        }
      };
      case (null, null) null;
    };
    let ?pv = view else return #err("no pool");
    switch (sizeAdd(pv, t0, t1, a.lower, a.upper, a.amount0, a.amount1, a.minLiquidity, caller)) { case (#err e) return #err(e); case (#ok _) {} };
    let payFrom = { owner = caller; subaccount = a.fromSubaccount };
    let needs = Array.concat<(Principal, Account, Nat)>(if (a.amount0 > 0) [(t0, payFrom, a.amount0)] else [], if (a.amount1 > 0) [(t1, payFrom, a.amount1)] else []);
    switch (await* payable(needs)) { case (?e) return #err(e); case null {} };
    if (paused) return #err("deposits paused");
    switch (tokenOpen(t0), tokenOpen(t1)) { case (null, null) {}; case (?e, _) return #err(e); case (_, ?e) return #err(e) };
    let deadline = now() + Nat64.fromNat(Nat.min(switch (a.deadlineSec) { case (?d) d; case null settings.defaultDeadlineSec }, 86_400) * 1_000_000_000);
    let r = newRow(caller, #add({ pool = a.pool; open; lower = a.lower; upper = a.upper; amount0 = a.amount0; amount1 = a.amount1; minLiquidity = a.minLiquidity; deadline }));
    let from = { owner = caller; subaccount = a.fromSubaccount };
    if (a.amount0 > 0) ignore newPull(r, t0, from, a.amount0);
    if (a.amount1 > 0) ignore newPull(r, t1, from, a.amount1);
    await* advance(r);
    entryReply(r)
  };

  // ── Launches: bonding curve, ICRC-ME ledger factory, graduation ──

  type Mgmt = actor {
    create_canister : shared { settings : ?{ controllers : ?[Principal] } } -> async { canister_id : Principal };
    install_code : shared { mode : { #install }; canister_id : Principal; wasm_module : Blob; arg : Blob } -> async ();
    update_settings : shared { canister_id : Principal; settings : { controllers : ?[Principal] } } -> async ();
    canister_status : shared { canister_id : Principal } -> async { module_hash : ?Blob; settings : { controllers : [Principal] } };
  };
  type MeLedger = actor {
    transferAdmin : shared Principal -> async ();
    getAdmin : shared query () -> async Principal;
    icrc1_total_supply : shared query () -> async Nat;
    icrc1_balance_of : shared query L.Account -> async Nat;
    icrc1_fee : shared query () -> async Nat;
    icrc1_decimals : shared query () -> async Nat8;
    icrc1_minting_account : shared query () -> async ?L.Account;
  };
  type MeInit = {
    name : Text; symbol : Text; decimals : Nat8; fee : Nat; minting_account : L.Account;
    initial_balances : [(L.Account, Nat)]; max_memo_length : ?Nat; max_supply : ?Nat;
  };

  let MAX_BUILDING = 10; // launches being built at once
  let BUILD_ATTEMPTS = 8; // failed management or ledger calls before a launch is given up

  /// The minter of every launch ledger: the management canister id, which nobody can send as.
  func minter() : L.Account { { owner = Principal.fromText("aaaaa-aa"); subaccount = null } };

  func launchController() : Principal { switch (settings.launchController) { case (?p) p; case null init.governance } };

  func onCurve(t : Principal) : Bool {
    switch (Map.get(launchByLedger, Principal.compare, t)) {
      case (?id) { switch (Map.get(launches, Nat.compare, id)) { case (?l) l.stage != #graduated; case null false } };
      case null false;
    }
  };

  /// What a launch holds in token `tk` outside escrow and owed: the curve's real quote reserve and the
  /// tokens not yet sold. Nothing once graduated (both moved into the pool).
  func curveHolds(l : LaunchRec, tk : Principal) : Nat {
    switch (l.stage) {
      case (#opening or #live) {
        if (tk == l.quote) C.realQuote(l.curve) else if (?tk == l.ledger) (C.supply(l.curve) - l.curve.sold : Nat) + pricedOut(l) else 0
      };
      case _ 0;
    }
  };

  func validName(t : Text) : Bool {
    if (t.size() == 0 or t.size() > 32) return false;
    for (c in t.chars()) {
      if (not ((c >= 'a' and c <= 'z') or (c >= 'A' and c <= 'Z') or (c >= '0' and c <= '9') or c == ' ' or c == '-' or c == '.')) return false;
    };
    true
  };
  func validSymbol(t : Text) : Bool {
    if (t.size() < 2 or t.size() > 8) return false;
    for (c in t.chars()) { if (not ((c >= 'A' and c <= 'Z') or (c >= '0' and c <= '9'))) return false };
    true
  };

  public type LaunchArgs = { name : Text; symbol : Text; tokenFee : Nat; fromSubaccount : ?Blob };

  /// Starts a launch: pulls the launch fee, then creates, installs, checks and hands over its ledger.
  public shared ({ caller }) func launch(a : LaunchArgs) : async { #ok : LaunchView; #err : Text } {
    if (not B.amount(a.tokenFee)) return #err(B.AMOUNT_MSG);
    if (not subOk(a.fromSubaccount)) return #err(SUB_MSG);
    if (paused) return #err("trading paused");
    if (Principal.isAnonymous(caller)) return #err("sign in first");
    if (launchWasm == null) return #err("launch ledger not set");
    if (wasmReady != null) return #err("the launch ledger module is being updated; try again in a minute");
    if (not validName(a.name)) return #err("name: 1 to 32 letters, digits, spaces, '-' or '.'");
    if (not validSymbol(a.symbol)) return #err("symbol: 2 to 8 capital letters or digits");
    if (a.tokenFee == 0 or a.tokenFee > 100_000_000) return #err("ledger fee: 1 to 100000000 units");
    let quote = settings.launchQuote;
    switch (tokenOpen(quote)) { case (?e) return #err(e); case null {} };
    var building = 0;
    for (l in Map.values(launches)) { switch (l.stage) { case (#paying or #creating or #installing _ or #verifying _ or #handing _) building += 1; case _ {} } };
    if (building >= MAX_BUILDING) return #err("too many launches being built, try again");
    switch (await* payable([(quote, { owner = caller; subaccount = a.fromSubaccount }, settings.launchFee)])) { case (?e) return #err(e); case null {} };
    if (paused) return #err("trading paused");
    switch (tokenOpen(quote)) { case (?e) return #err(e); case null {} };
    if (quote != settings.launchQuote) return #err("the launch quote token changed, try again");
    var stillBuilding = 0;
    for (l in Map.values(launches)) { switch (l.stage) { case (#paying or #creating or #installing _ or #verifying _ or #handing _) stillBuilding += 1; case _ {} } };
    if (stillBuilding >= MAX_BUILDING) return #err("too many launches being built, try again");
    let (q0, t0, s) = C.params(settings.graduationTarget, settings.launchSupply);
    let curve = C.new(q0, t0, s, settings.curveFeeBps);
    let x = (s * settings.openingMaxBps) / 10_000;
    let xc = (s * settings.creatorMaxBuyBps) / 10_000;
    let id = newId();
    let r = newRow(caller, #launchFee(id));
    let l : LaunchRec = {
      id; creator = caller; name = a.name; symbol = a.symbol; tokenFee = a.tokenFee; quote; curve;
      var stage = #paying; var ledger = null; var openingEnds = 0; opening = List.empty<Nat>(); var openingNet = 0;
      var creatorNet = 0; var pool = null; var position = null; created = now(); var busyUntil = 0; var attempts = 0;
      openingCapNet = (q0 * x) / (t0 - x : Nat); creatorCapNet = (xc * q0) / t0; feeRow = r.id; feePaid = settings.launchFee;
    };
    Map.add(launches, Nat.compare, id, l);
    Map.add(launchFeeFrom, Nat.compare, id, { owner = caller; subaccount = a.fromSubaccount });
    ignore newPull(r, quote, { owner = caller; subaccount = a.fromSubaccount }, settings.launchFee);
    await* advance(r);
    await* buildLaunch(l);
    #ok(launchView(l))
  };

  /// A launch whose fee did not arrive fails (nothing was credited, so nothing goes back).
  func launchFeeRefused(r : Row) {
    switch (r.kind) {
      case (#launchFee id) {
        switch (Map.get(launches, Nat.compare, id)) { case (?l) { if (l.stage == #paying) l.stage := #failed("launch fee not paid") }; case null {} };
      };
      case _ {};
    };
  };

  func commitLaunchFee(r : Row, id : Nat, refundAll : Text -> ()) {
    let ?l = Map.get(launches, Nat.compare, id) else return refundAll("no launch");
    // the fee stays in escrow until the launch opens (then it is the DAO's) or fails (then it goes back)
    l.stage := #creating;
    r.result := "launch " # Nat.toText(id) # " fee held";
    r.stage := #committed;
  };

  /// Gives a launch up: the held launch fee goes back to the creator. A ledger already created stays
  /// with the exchange as its only controller (recorded in the launch).
  func failLaunch(l : LaunchRec, why : Text) {
    l.stage := #failed(why);
    subFrom(escrow, l.quote, l.feePaid);
    let r = newRow(l.creator, #exit({ position = 0; what = "launch fee refund" }));
    r.stage := #committed;
    let back = switch (Map.take(launchFeeFrom, Nat.compare, l.id)) {
      case (?a) a;
      case null { switch (Map.get(rows, Nat.compare, l.feeRow)) { case (?fr) backTo(fr, l.quote); case null { { owner = l.creator; subaccount = null } } } };
    };
    addLeg(r, l.quote, l.creator, back, l.feePaid, "launch fee refund");
  };

  func retryOrFail(l : LaunchRec, why : Text) { l.attempts += 1; if (l.attempts >= BUILD_ATTEMPTS) failLaunch(l, why) };

  func meInitArg(l : LaunchRec) : Blob {
    let supply = C.supply(l.curve);
    let a : MeInit = {
      name = l.name; symbol = l.symbol; decimals = 8; fee = l.tokenFee; minting_account = minter();
      initial_balances = [(main(), supply)]; max_memo_length = null; max_supply = ?supply;
    };
    to_candid (a)
  };

  /// Moves a launch through its build stages as far as it can. Safe to call again at any time.
  func buildLaunch(l : LaunchRec) : async* () {
    if (l.busyUntil > now()) return;
    l.busyUntil := now() + 900_000_000_000;
    let mgmt : Mgmt = actor ("aaaaa-aa");
    label steps loop {
      switch (l.stage) {
        case (#creating) {
          let r = try {
            #ok(await (with cycles = settings.launchCycles) mgmt.create_canister({ settings = ?{ controllers = ?[self_()] } }))
          } catch (e) { #err(Error.message(e)) };
          switch r {
            case (#ok c) { l.ledger := ?c.canister_id; l.stage := #installing(c.canister_id) };
            case (#err e) { retryOrFail(l, "ledger not created: " # e); break steps };
          };
        };
        case (#installing c) {
          let ?w = launchWasm else { failLaunch(l, "launch ledger not set"); break steps };
          let r = try { await mgmt.install_code({ mode = #install; canister_id = c; wasm_module = w; arg = meInitArg(l) }); #ok } catch (e) { #err(Error.message(e)) };
          switch r {
            case (#ok) l.stage := #verifying(c);
            case (#err e) {
              // was it installed after all? canister_status decides before any second attempt
              let st = try { ?(await mgmt.canister_status({ canister_id = c })) } catch (_) { null };
              switch st {
                case (?s) { if (s.module_hash != null) l.stage := #verifying(c) else { retryOrFail(l, "install: " # e); break steps } };
                case null { retryOrFail(l, "install: " # e); break steps };
              };
            };
          };
        };
        case (#verifying c) {
          let led : MeLedger = actor (Principal.toText(c));
          let supply = C.supply(l.curve);
          let r = try {
            let s = await mgmt.canister_status({ canister_id = c });
            let total = await led.icrc1_total_supply();
            let bal = await led.icrc1_balance_of(main());
            let fee = await led.icrc1_fee();
            let dec = await led.icrc1_decimals();
            let admin = await led.getAdmin();
            let mint = await led.icrc1_minting_account();
            #ok((s, total, bal, fee, dec, admin, mint))
          } catch (e) { #err(Error.message(e)) };
          switch r {
            case (#err e) { retryOrFail(l, "verify: " # e); break steps };
            case (#ok((s, total, bal, fee, dec, admin, mint))) {
              if (s.module_hash == null) { l.stage := #installing(c) } else {
                var bad = "";
                if (s.module_hash != launchWasmHash) bad #= " module hash;";
                if (s.settings.controllers != [self_()]) bad #= " controllers;";
                if (total != supply or bal != supply) bad #= " supply;";
                if (fee != l.tokenFee or dec != 8) bad #= " fee or decimals;";
                if (admin != self_()) bad #= " admin;";
                switch mint { case (?m) { if (not L.sameAccount(m, minter())) bad #= " minter;" }; case null bad #= " minter;" };
                if (bad != "") { failLaunch(l, "ledger check failed:" # bad); break steps };
                l.stage := #handing(c);
              };
            };
          };
        };
        case (#handing c) {
          let led : MeLedger = actor (Principal.toText(c));
          let to = launchController();
          let r = try {
            let admin = await led.getAdmin();
            if (admin == self_()) await led.transferAdmin(to) else if (admin != to) throw Error.reject("admin is someone else");
            await mgmt.update_settings({ canister_id = c; settings = { controllers = ?[to] } });
            #ok
          } catch (e) { #err(Error.message(e)) };
          switch r {
            case (#err e) { retryOrFail(l, "hand over: " # e); break steps };
            case (#ok) { openLaunch(l, c); break steps };
          };
        };
        case _ break steps;
      };
    };
    l.busyUntil := 0;
  };

  /// The ledger is handed over: list the token, give the held fee to the DAO, open the opening round.
  func openLaunch(l : LaunchRec, c : Principal) {
    let qmin = switch (Map.get(tokens, Principal.compare, l.quote)) { case (?t) t.minPosition; case null 0 };
    Map.add(tokens, Principal.compare, c, {
      ledger = c; var fee = l.tokenFee; var decimals = 8 : Nat8; var symbol = l.symbol;
      var minPosition = (qmin * C.poolTokens(l.curve)) / settings.graduationTarget;
      var breaker = false; var breakerReason = ""; var delisted = false; var inFlight = 0;
    });
    Map.add(launchByLedger, Principal.compare, c, l.id);
    subFrom(escrow, l.quote, l.feePaid);
    addTo(daoBook, l.quote, l.feePaid);
    Map.remove(launchFeeFrom, Nat.compare, l.id);
    l.openingEnds := now() + Nat64.fromNat(settings.openingSec * 1_000_000_000);
    l.stage := #opening;
  };

  func buildingLaunches() : [LaunchRec] {
    Iter.toArray(Iter.filter<LaunchRec>(Map.values(launches), func(l) {
      switch (l.stage) { case (#creating or #installing _ or #verifying _ or #handing _) true; case _ false }
    }))
  };

  // ── Buying and selling on the curve ──

  public type LaunchBuyArgs = { launch : Nat; amountIn : Nat; minOut : Nat; deadlineSec : ?Nat; to : ?Account; fromSubaccount : ?Blob };
  public type LaunchSellArgs = { launch : Nat; amount : Nat; minOut : Nat; deadlineSec : ?Nat; to : ?Account; fromSubaccount : ?Blob };

  func deadlineOf(d : ?Nat) : Nat64 {
    now() + Nat64.fromNat(Nat.min(switch d { case (?x) x; case null settings.defaultDeadlineSec }, 86_400) * 1_000_000_000)
  };

  /// Pure entry check of a buy against the current state (commit checks again).
  func buyCheck(l : LaunchRec, caller : Principal, gross : Nat, minOut : Nat) : ?Text {
    let net = gross - Nat.min(C.fee(l.curve, gross), gross) : Nat;
    switch (l.stage) {
      case (#opening) {
        if (now() < l.openingEnds) {
          if (l.openingNet + net > l.openingCapNet) return ?"opening round full";
          if (caller == l.creator and l.creatorNet + net > l.creatorCapNet) return ?"above the creator's cap";
          if (List.size(l.opening) >= settings.maxOrdersPerRound) return ?"opening round full";
          return null;
        };
        null // the round ends before this buy commits; the curve decides then
      };
      case (#live) {
        if (caller == l.creator) return ?"the creator buys only in the opening round";
        let b = C.planBuy(l.curve, gross);
        if (b.out == 0) return ?"nothing to fill";
        if (b.out < minOut) return ?("output below your minimum (quote " # Nat.toText(b.out) # ")");
        null
      };
      case (#graduated) ?"graduated: it trades in its pool";
      case _ ?"launch not open";
    }
  };

  public shared ({ caller }) func launchBuy(a : LaunchBuyArgs) : async { #ok : Receipt; #err : Text } {
    switch (B.first([(B.id(a.launch), B.ID_MSG), (B.amount(a.amountIn), B.AMOUNT_MSG), (B.amount(a.minOut), B.AMOUNT_MSG), (B.deadline(a.deadlineSec), B.DEADLINE_MSG)])) { case (?e) return #err(e); case null {} };
    if (not subOk(a.fromSubaccount) or not acctOk(a.to)) return #err(SUB_MSG);
    if (paused) return #err("trading paused");
    if (a.amountIn == 0) return #err("amount is zero");
    let ?l = Map.get(launches, Nat.compare, a.launch) else return #err("no launch");
    switch (tokenOpen(l.quote)) { case (?e) return #err(e); case null {} };
    switch (buyCheck(l, caller, a.amountIn, a.minOut)) { case (?e) return #err(e); case null {} };
    let ?t = Map.get(tokens, Principal.compare, l.quote) else return #err("token not listed");
    if (t.inFlight >= settings.maxInFlightPerToken) return #err("token busy, try again");
    switch (await* payable([(l.quote, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn)])) { case (?e) return #err(e); case null {} };
    if (paused) return #err("trading paused");
    switch (tokenOpen(l.quote)) { case (?e) return #err(e); case null {} };
    if (t.inFlight >= settings.maxInFlightPerToken) return #err("token busy, try again");
    let r = newRow(caller, #launchBuy({
      launch = a.launch; amountIn = a.amountIn; minOut = a.minOut; deadline = deadlineOf(a.deadlineSec);
      to = switch (a.to) { case (?x) x; case null { { owner = caller; subaccount = null } } };
    }));
    ignore newPull(r, l.quote, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn);
    await* advance(r);
    entryReply(r)
  };

  /// Selling back to the curve is an exit: no pause check, no breaker check.
  public shared ({ caller }) func launchSell(a : LaunchSellArgs) : async { #ok : Receipt; #err : Text } {
    switch (B.first([(B.id(a.launch), B.ID_MSG), (B.amount(a.amount), B.AMOUNT_MSG), (B.amount(a.minOut), B.AMOUNT_MSG), (B.deadline(a.deadlineSec), B.DEADLINE_MSG)])) { case (?e) return #err(e); case null {} };
    if (not subOk(a.fromSubaccount) or not acctOk(a.to)) return #err(SUB_MSG);
    if (a.amount == 0) return #err("amount is zero");
    let ?l = Map.get(launches, Nat.compare, a.launch) else return #err("no launch");
    let ?led = l.ledger else return #err("launch not open");
    switch (l.stage) {
      case (#live) {
        let ?s = C.planSell(l.curve, a.amount) else return #err("more than the curve has sold");
        if (s.out == 0) return #err("nothing to fill");
        if (s.out < a.minOut) return #err("output below your minimum (quote " # Nat.toText(s.out) # ")");
      };
      case (#opening) { if (now() < l.openingEnds) return #err("the opening round has not cleared") };
      case (#graduated) return #err("graduated: it trades in its pool");
      case _ return #err("launch not open");
    };
    switch (await* payable([(led, { owner = caller; subaccount = a.fromSubaccount }, a.amount)])) { case (?e) return #err(e); case null {} };
    let r = newRow(caller, #launchSell({
      launch = a.launch; amount = a.amount; minOut = a.minOut; deadline = deadlineOf(a.deadlineSec);
      to = switch (a.to) { case (?x) x; case null { { owner = caller; subaccount = null } } };
    }));
    ignore newPull(r, led, { owner = caller; subaccount = a.fromSubaccount }, a.amount);
    await* advance(r);
    entryReply(r)
  };

  func buyReq(r : Row) : ?LaunchBuyReq { switch (r.kind) { case (#launchBuy q) ?q; case _ null } };

  func commitLaunchBuy(r : Row, q : LaunchBuyReq, refundAll : Text -> ()) {
    if (paused) return refundAll("trading paused");
    if (now() > q.deadline) return refundAll("deadline passed");
    let ?l = Map.get(launches, Nat.compare, q.launch) else return refundAll("no launch");
    switch (tokenOpen(l.quote)) { case (?e) return refundAll(e); case null {} };
    switch (Map.get(openingBreakers, Nat.compare, l.id)) { case (?w) return refundAll("launch stopped: " # w); case null {} };
    if (l.stage == #opening and now() >= l.openingEnds) { clearOpening(l); meterClearPeak() };
    let ?led = l.ledger else return refundAll("launch not open");
    switch (l.stage) {
      case (#opening) {
        let net = q.amountIn - Nat.min(C.fee(l.curve, q.amountIn), q.amountIn) : Nat;
        if (net == 0) return refundAll("nothing to fill");
        if (l.openingNet + net > l.openingCapNet) return refundAll("opening round full");
        if (List.size(l.opening) >= settings.maxOrdersPerRound) return refundAll("opening round full");
        if (r.caller == l.creator) {
          if (l.creatorNet + net > l.creatorCapNet) return refundAll("above the creator's cap");
          l.creatorNet += net;
        };
        l.openingNet += net;
        List.add(l.opening, r.id);
        r.stage := #inOpening(l.id);
        r.result := "in the opening round of launch " # Nat.toText(l.id);
      };
      case (#live) {
        if (r.caller == l.creator) return refundAll("the creator buys only in the opening round");
        let b = C.planBuy(l.curve, q.amountIn);
        if (b.out == 0) return refundAll("nothing to fill");
        if (b.out < q.minOut) return refundAll("output below your minimum");
        // a buy that sells the last of S graduates the launch in this same step; build that first
        let grad = if (b.graduates) {
          switch (planGraduation(l, led, C.realQuote(l.curve) + b.used - b.fee)) { case (#ok g) ?g; case (#err e) return refundAll("graduation: " # e) }
        } else null;
        subFrom(escrow, l.quote, q.amountIn);
        C.applyBuy(l.curve, b);
        addTo(daoBook, l.quote, b.fee);
        addLeg(r, led, r.caller, q.to, b.out, "tokens bought");
        addLeg(r, l.quote, r.caller, backTo(r, l.quote), b.back, "unused input");
        switch grad { case (?g) graduate(l, g); case null {} };
        r.result := "bought " # Nat.toText(b.out) # " for " # Nat.toText(b.used) # (if (b.graduates) ", graduated" else "");
        r.stage := #committed;
      };
      case (#graduated) refundAll("graduated: it trades in its pool");
      case _ refundAll("launch not open");
    };
  };

  func commitLaunchSell(r : Row, q : LaunchSellReq, refundAll : Text -> ()) {
    if (now() > q.deadline) return refundAll("deadline passed");
    let ?l = Map.get(launches, Nat.compare, q.launch) else return refundAll("no launch");
    switch (Map.get(openingBreakers, Nat.compare, l.id)) { case (?w) return refundAll("launch stopped: " # w); case null {} };
    if (l.stage == #opening and now() >= l.openingEnds and not paused) { clearOpening(l); meterClearPeak() };
    let ?led = l.ledger else return refundAll("launch not open");
    if (l.stage != #live) return refundAll(if (l.stage == #graduated) "graduated: it trades in its pool" else "launch not open");
    let ?s = C.planSell(l.curve, q.amount) else return refundAll("more than the curve has sold");
    if (s.out == 0) return refundAll("nothing to fill");
    if (s.out < q.minOut) return refundAll("output below your minimum");
    subFrom(escrow, led, q.amount);
    C.applySell(l.curve, q.amount, s);
    addTo(daoBook, l.quote, s.fee);
    addLeg(r, l.quote, r.caller, q.to, s.out, "sale proceeds");
    r.result := "sold " # Nat.toText(q.amount) # " for " # Nat.toText(s.out);
    r.stage := #committed;
  };

  // ── Opening round ──

  /// Clears a launch's opening round at one rate (synchronous). Orders past their deadline leave first;
  /// then an order whose fill is 0 or below its minimum leaves, newest first, and the round is solved again.
  func clearOpening(l : LaunchRec) {
    if (l.stage != #opening) return;
    let live = List.empty<(Row, LaunchBuyReq)>();
    for (rid in List.values(l.opening)) {
      switch (Map.get(rows, Nat.compare, rid)) {
        case (?r) {
          switch (r.stage, buyReq(r)) {
            case (#inOpening _, ?q) {
              if (now() > q.deadline) refundRow(r, "deadline passed") else List.add(live, (r, q));
            };
            case _ {};
          };
        };
        case null {};
      };
    };
    var orders = List.toArray(live);
    var plan = C.planOpening(l.curve, Array.map<(Row, LaunchBuyReq), (Nat, Nat)>(orders, func((r, q)) { (r.id, q.amountIn) }));
    label fix loop {
      var failing : ?Nat = null;
      var k = 0;
      for ((_, got, _) in plan.fills.values()) { if (got == 0 or got < orders[k].1.minOut) failing := ?k; k += 1 };
      switch failing {
        case null break fix;
        case (?j) {
          refundRow(orders[j].0, "opening round fill below your minimum");
          orders := Array.tabulate<(Row, LaunchBuyReq)>(orders.size() - 1 : Nat, func(i) { if (i < j) orders[i] else orders[i + 1] });
          plan := C.planOpening(l.curve, Array.map<(Row, LaunchBuyReq), (Nat, Nat)>(orders, func((r, q)) { (r.id, q.amountIn) }));
        };
      };
    };
    let ?led = l.ledger else return;
    var k = 0;
    for ((_, got, fee) in plan.fills.values()) {
      let (r, q) = orders[k];
      subFrom(escrow, l.quote, q.amountIn);
      addTo(daoBook, l.quote, fee);
      addLeg(r, led, r.caller, q.to, got, "tokens bought");
      r.result := "opening round: " # Nat.toText(got) # " tokens at " # Nat.toText(plan.rateQuote) # "/" # Nat.toText(plan.rateTokens);
      r.stage := #committed;
      k += 1;
    };
    C.applyOpening(l.curve, plan);
    if (plan.pricedOut > 0) Map.add(openingPricedOut, Nat.compare, l.id, plan.pricedOut);
    List.clear(l.opening);
    l.stage := #live;
  };

  /// A row in an opening round leaves: its whole input comes back.
  func refundRow(r : Row, why : Text) {
    let ?q = buyReq(r) else return;
    switch (Map.get(launches, Nat.compare, q.launch)) {
      case (?l) {
        let net = q.amountIn - Nat.min(C.fee(l.curve, q.amountIn), q.amountIn) : Nat;
        l.openingNet -= net;
        if (r.caller == l.creator) l.creatorNet -= net;
        subFrom(escrow, l.quote, q.amountIn);
        addLeg(r, l.quote, r.caller, backTo(r, l.quote), q.amountIn, "refund");
      };
      case null {};
    };
    r.stage := #refused(why);
  };


  // ── Graduation ──

  /// side: the second locked position, holding the opening round's priced-out tokens (none when there are none).
  /// left0 and left1 include the units neither position could use.
  type Graduation = { pool : P.Pool; token0 : Principal; token1 : Principal; position : Nat; lower : Int; upper : Int; left0 : Nat; left1 : Nat;
                      put0 : Nat; put1 : Nat; side : ?{ position : Nat; lower : Int; upper : Int; put0 : Nat; put1 : Nat } };

  func floorTick(a : Int, b : Int) : Int { let q = a / b; if (a % b != 0 and ((a < 0) != (b < 0))) q - 1 else q };

  /// Mints the priced-out tokens `n` of the launch token `led` as a locked position wholly on that token's side of
  /// the pool's price: from the next tick boundary past the price to the end of the full range. The price does not
  /// move. Returns the position (or none, when no liquidity fits) and the units it leaves unused.
  func mintSide(pool : P.Pool, led : Principal, t0 : Principal, n : Nat, lower : Int, upper : Int) : { #ok : (?{ position : Nat; lower : Int; upper : Int; put0 : Nat; put1 : Nat }, Nat, Nat); #err : Text } {
    if (n == 0) return #ok((null, 0, 0));
    let isZero = t0 == led;
    let (lo, hi) = if (isZero) ((floorTick(pool.tick, pool.spacing) + 1) * pool.spacing, upper) else (lower, floorTick(pool.tick, pool.spacing) * pool.spacing);
    // within the settings' bounds the graduation price is far inside the tick range, so lo < hi
    if (lo >= hi) return #err("no room beside the price");
    let ?sl = TM.getSqrtRatioAtTick(lo) else return #err("tick");
    let ?su = TM.getSqrtRatioAtTick(hi) else return #err("tick");
    var liq = liquidityForAmounts(pool.sqrtPriceX96, sl, su, if (isZero) n else 0, if (isZero) 0 else n);
    if (liq >= 2 ** 127) liq := 2 ** 127 - 1;
    var tries = 0;
    label fit while (liq > 0 and tries < 8) {
      let (n0, n1) = amountsFor(pool, lo, hi, sl, su, liq);
      if ((if (isZero) n0 else n1) <= n and (if (isZero) n1 else n0) == 0) break fit;
      liq -= 1; tries += 1;
    };
    if (liq == 0) return #ok((null, if (isZero) n else 0, if (isZero) 0 else n));
    let posId = newId();
    switch (P.mint(pool, posId, lo, hi, liq)) {
      case (#err e) #err("side mint: " # e);
      case (#ok((u0, u1))) {
        if ((if (isZero) u1 else u0) != 0 or (if (isZero) u0 else u1) > n) return #err("side amounts do not fit");
        let used = if (isZero) u0 else u1;
        #ok((?{ position = posId; lower = lo; upper = hi; put0 = u0; put1 = u1 }, if (isZero) n - used : Nat else 0, if (isZero) 0 else n - used : Nat))
      };
    }
  };

  /// Builds the graduation pool on a fresh pool object (registers nothing). r = real quote after the buy.
  func planGraduation(l : LaunchRec, led : Principal, r : Nat) : { #ok : Graduation; #err : Text } {
    let lt = C.poolTokens(l.curve);
    if (r == 0 or lt == 0) return #err("nothing raised");
    let (t0, t1) = if (Principal.compare(led, l.quote) == #less) (led, l.quote) else (l.quote, led);
    let (a0, a1) = if (t0 == led) (lt, r) else (r, lt);
    if (a0 >= P.RESERVE_CAP or a1 >= P.RESERVE_CAP) return #err("above the reserve cap");
    let sp = C.sqrtPriceX96(a0, a1);
    let ?pool = P.create(newId(), settings.launchPoolFee, sp, settings.daoFeeDen) else return #err("price out of range");
    let lower = (TM.MIN_TICK / pool.spacing) * pool.spacing;
    let upper = (TM.MAX_TICK / pool.spacing) * pool.spacing;
    let ?sl = TM.getSqrtRatioAtTick(lower) else return #err("tick");
    let ?su = TM.getSqrtRatioAtTick(upper) else return #err("tick");
    var liq = liquidityForAmounts(sp, sl, su, a0, a1);
    if (liq >= 2 ** 127) liq := 2 ** 127 - 1;
    var tries = 0;
    label fit while (liq > 0 and tries < 8) {
      let (n0, n1) = amountsFor(pool, lower, upper, sl, su, liq);
      if (n0 <= a0 and n1 <= a1) break fit;
      liq -= 1; tries += 1;
    };
    if (liq == 0) return #err("no liquidity");
    let posId = newId();
    switch (P.mint(pool, posId, lower, upper, liq)) {
      case (#err e) #err("mint: " # e);
      case (#ok((u0, u1))) {
        if (u0 > a0 or u1 > a1) return #err("amounts do not fit");
        switch (mintSide(pool, led, t0, pricedOut(l), lower, upper)) {
          case (#err e) #err(e);
          case (#ok((side, s0, s1))) #ok({ pool; token0 = t0; token1 = t1; position = posId; lower; upper; left0 = a0 - u0 + s0 : Nat; left1 = a1 - u1 + s1 : Nat; put0 = u0; put1 = u1; side })
        }
      };
    }
  };

  /// Registers the graduation pool and its locked position (synchronous, after the buy is applied).
  func graduate(l : LaunchRec, g : Graduation) {
    // units the full-range position could not use go into the pool as fees
    P.addFees(g.pool, true, g.left0);
    P.addFees(g.pool, false, g.left1);
    let rec : PoolRec = { pool = g.pool; token0 = g.token0; token1 = g.token1 };
    Map.add(pools, Nat.compare, g.pool.id, rec);
    Map.add(pairs, Text.compare, pairKey(g.token0, g.token1, g.pool.fee), g.pool.id);
    Map.add(activity, Nat.compare, g.pool.id, newRings(now()));
    Map.add(positions, Nat.compare, g.position, { owner = self_(); pool = g.pool.id; locked = true });
    own(self_(), g.position, g.put0, g.put1);
    switch (g.side) {
      case (?s) {
        Map.add(positions, Nat.compare, s.position, { owner = self_(); pool = g.pool.id; locked = true }); Map.add(sidePositions, Nat.compare, l.id, s.position);
        own(self_(), s.position, s.put0, s.put1);
      };
      case null {};
    };
    l.pool := ?g.pool.id;
    l.position := ?g.position;
    l.stage := #graduated;
  };

  /// Collects the locked position's fees: the creator's share as payouts, the rest to the DAO. Anyone may call.
  public shared func collectLaunchFees(id : Nat) : async { #ok : Receipt; #err : Text } {
    if (not B.id(id)) return #err(B.ID_MSG);
    let ?l = Map.get(launches, Nat.compare, id) else return #err("no launch");
    let (?pid, ?posId) = (l.pool, l.position) else return #err("not graduated");
    let ?rec = Map.get(pools, Nat.compare, pid) else return #err("no pool");
    // the full-range position, and the side position when the opening round priced tokens out
    let ids = switch (Map.get(sidePositions, Nat.compare, id)) { case (?s) [posId, s]; case null [posId] };
    // every position is checked before any is touched, so a refusal leaves the pool as it was
    for (p in ids.values()) { if (Map.get(rec.pool.positions, Nat.compare, p) == null) return #err("no position") };
    // a token's fees are taken only when the creator's share of them (the whole, at creatorFeeBps 0) is above its
    // ledger fee: the rest stays in the positions and keeps adding up. Read before any write.
    var e0 = 0; var e1 = 0;
    for (p in ids.values()) { let (a, b) = P.earned(rec.pool, p); e0 += a; e1 += b };
    func above(e : Nat, token : Principal) : Bool {
      let share = if (settings.creatorFeeBps == 0) e else (e * settings.creatorFeeBps) / 10_000;
      share > feeOf(token)
    };
    let take0 = above(e0, rec.token0);
    let take1 = above(e1, rec.token1);
    if (not take0 and not take1) return #err("the fees are below the ledger fee; they stay in the pool's positions and keep adding up"); // nothing is written
    var c0 = 0; var c1 = 0;
    for (p in ids.values()) {
      switch (P.burn(rec.pool, p, 0)) { case (#err e) Runtime.trap("update: " # e); case (#ok _) {} };
      switch (P.collect(rec.pool, p, if take0 U.MAX_U128 else 0, if take1 U.MAX_U128 else 0)) { case (#ok((a, b))) { c0 += a; c1 += b; paid(p, 0, 0, a, b) }; case (#err e) Runtime.trap("collect: " # e) };
    };
    let r = newRow(l.creator, #exit({ position = posId; what = "launch fees" }));
    let s0 = (c0 * settings.creatorFeeBps) / 10_000;
    let s1 = (c1 * settings.creatorFeeBps) / 10_000;
    addTo(daoBook, rec.token0, c0 - s0 : Nat);
    addTo(daoBook, rec.token1, c1 - s1 : Nat);
    addLeg(r, rec.token0, l.creator, { owner = l.creator; subaccount = null }, s0, "creator fees");
    addLeg(r, rec.token1, l.creator, { owner = l.creator; subaccount = null }, s1, "creator fees");
    r.result := "fees " # Nat.toText(c0) # " and " # Nat.toText(c1) # ", creator share " # Nat.toText(s0) # " and " # Nat.toText(s1);
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r))
  };

  // ── Launch views ──

  public type LaunchView = {
    id : Nat; creator : Principal; name : Text; symbol : Text; ledger : ?Principal; quote : Principal; stage : Text;
    q0 : Nat; t0 : Nat; s : Nat; supply : Nat; poolTokens : Nat; q : Nat; t : Nat; sold : Nat; realQuote : Nat; feeBps : Nat;
    openingEnds : Nat64; openingNet : Nat; openingCapNet : Nat; creatorNet : Nat; creatorCapNet : Nat; openingOrders : [Nat];
    pool : ?Nat; position : ?Nat; attempts : Nat; pricedOut : Nat; sidePosition : ?Nat;
  };

  func launchStage(s : LaunchStage) : Text {
    switch s {
      case (#paying) "paying"; case (#creating) "creating"; case (#installing _) "installing"; case (#verifying _) "verifying";
      case (#handing _) "handing over"; case (#opening) "opening round"; case (#live) "live"; case (#graduated) "graduated";
      case (#failed w) "failed: " # w;
    }
  };

  func launchView(l : LaunchRec) : LaunchView {
    let c = l.curve;
    {
      id = l.id; creator = l.creator; name = l.name; symbol = l.symbol; ledger = l.ledger; quote = l.quote; stage = launchStage(l.stage);
      q0 = c.q0; t0 = c.t0; s = c.s; supply = C.supply(c); poolTokens = C.poolTokens(c); q = c.q; t = c.t; sold = c.sold;
      realQuote = C.realQuote(c); feeBps = c.feeBps; openingEnds = l.openingEnds; openingNet = l.openingNet;
      openingCapNet = l.openingCapNet; creatorNet = l.creatorNet; creatorCapNet = l.creatorCapNet;
      openingOrders = List.toArray(l.opening); pool = l.pool; position = l.position; attempts = l.attempts;
      pricedOut = pricedOut(l); sidePosition = Map.get(sidePositions, Nat.compare, l.id);
    }
  };

  public query func getLaunch(id : Nat) : async ?LaunchView { if (not B.id(id)) return null; switch (Map.get(launches, Nat.compare, id)) { case (?l) ?launchView(l); case null null } };
  public query func listLaunches() : async [LaunchView] { Iter.toArray(Iter.map<LaunchRec, LaunchView>(Map.values(launches), launchView)) };
  public query func launchQuoteBuy(id : Nat, gross : Nat) : async ?C.Buy { if (not B.id(id) or not B.amount(gross)) return null; switch (Map.get(launches, Nat.compare, id)) { case (?l) ?C.planBuy(l.curve, gross); case null null } };
  public type OpeningQuote = { tokens : Nat; fee : Nat; roundNet : Nat; fits : Bool };
  /// During a launch's opening round: what a buy of `gross` gets if no other buy joins the round (each further buy
  /// raises the round's rate, so this is the most it can get), the round's net with it, and whether it fits under
  /// the round's cap. Null outside the opening round.
  public query func launchQuoteOpening(id : Nat, gross : Nat) : async ?OpeningQuote {
    if (not B.id(id) or not B.amount(gross)) return null;
    let ?l = Map.get(launches, Nat.compare, id) else return null;
    if (l.stage != #opening) return null;
    let (tokens, fee) = C.openingQuote(l.curve, l.openingNet, gross);
    let roundNet = l.openingNet + (gross - fee : Nat);
    ?{ tokens; fee; roundNet; fits = roundNet <= l.openingCapNet }
  };
  public query func launchQuoteSell(id : Nat, n : Nat) : async ?C.Sell { if (not B.id(id) or not B.amount(n)) return null; switch (Map.get(launches, Nat.compare, id)) { case (?l) C.planSell(l.curve, n); case null null } };
  public query func daoBookView() : async [(Principal, Nat)] { Iter.toArray(Map.entries(daoBook)) };
  public query func getLaunchWasmHash() : async ?Blob { launchWasmHash };

  // ── DAO functions: each SNS generic function is a target that traps when it refuses and a validator ──
  // that returns #Ok with the change in plain words, or #Err. Both run the same check.

  public type Validation = { #Ok : Text; #Err : Text };
  func val(r : { #ok : Text; #err : Text }) : Validation { switch r { case (#ok t) #Ok(t); case (#err e) #Err(e) } };
  func requireGov(caller : Principal) { if (not isGov(caller)) Runtime.trap("governance only") };

  /// Every rule a full settings record must meet: the hard bounds and the launch quote token rule.
  func settingsRefusal(s : S.Settings) : ?Text {
    switch (S.check(s)) { case (?e) return ?e; case null {} };
    if (s.launchQuote != settings.launchQuote) {
      // a new launch quote token must be listed (launch() also refuses while it is not listed and open)
      switch (Map.get(tokens, Principal.compare, s.launchQuote)) {
        case (?t) { if (t.delisted) return ?"launch quote token is delisted" };
        case null return ?"launch quote token is not listed";
      };
      if (Map.get(launchByLedger, Principal.compare, s.launchQuote) != null) return ?"a launch token cannot be the launch quote token";
    };
    null
  };

  func schedule(s : S.Settings) : Nat64 {
    let at = now() + Nat64.fromNat(settings.settingsDelaySec * 1_000_000_000);
    pendingSettings := ?{ settings = s; at };
    at
  };

  /// A change is applied over the pending settings when there are some, otherwise over the current ones.
  func changePlan(c : S.Change, money : Bool) : { #ok : (S.Settings, ?Nat, Text); #err : Text } {
    if (S.isEmpty(c)) return #err("nothing to change");
    if (money and S.hasTrading(c)) return #err("this change has trading settings: they go through dao_settings");
    if (not money and S.hasMoney(c)) return #err("this change moves money or charges: it goes through dao_fee_settings");
    let base = switch (pendingSettings) { case (?ps) ps.settings; case null settings };
    let s = S.merge(base, c);
    switch (settingsRefusal(s)) { case (?e) return #err(e); case null {} };
    let baseRet = switch (pendingRetentionSec) { case (?v) v; case null retentionSec };
    let ret : ?Nat = switch (c.retentionSec) {
      case (?v) { switch (S.retentionCheck(v)) { case (?e) return #err(e); case null {} }; ?v };
      case null pendingRetentionSec;
    };
    let d0 = S.describe(base, c);
    let d = switch (c.retentionSec) {
      case (?v) { let t = "retentionSec " # Nat.toText(baseRet) # " -> " # Nat.toText(v); if (d0 == "") t else d0 # "; " # t };
      case null d0;
    };
    let note = switch (pendingSettings) { case (?_) " (applied over the settings already waiting; their delay starts again)"; case null "" };
    #ok((s, ret, d # "; effective " # Nat.toText(settings.settingsDelaySec) # " seconds after execution" # note))
  };

  public shared func validate_dao_settings(c : S.Change) : async Validation {
    val(switch (changePlan(c, false)) { case (#ok((_, _, t))) #ok("Exchange trading settings: " # t); case (#err e) #err(e) })
  };
  public shared ({ caller }) func dao_settings(c : S.Change) : async () {
    requireGov(caller);
    switch (changePlan(c, false)) { case (#ok((s, r, _))) { ignore schedule(s); pendingRetentionSec := r }; case (#err e) Runtime.trap(e) };
  };
  public shared func validate_dao_fee_settings(c : S.Change) : async Validation {
    val(switch (changePlan(c, true)) { case (#ok((_, _, t))) #ok("Exchange fees and money settings: " # t); case (#err e) #err(e) })
  };
  public shared ({ caller }) func dao_fee_settings(c : S.Change) : async () {
    requireGov(caller);
    switch (changePlan(c, true)) { case (#ok((s, r, _))) { ignore schedule(s); pendingRetentionSec := r }; case (#err e) Runtime.trap(e) };
  };

  // listing

  public type ListArg = { ledger : Principal; minPosition : Nat; delist : Bool };
  func listPlain(a : ListArg) : ?Text {
    if (Principal.isAnonymous(a.ledger) or a.ledger == self_()) return ?"not a ledger canister id";
    if (a.delist) {
      let ?t = Map.get(tokens, Principal.compare, a.ledger) else return ?"not listed";
      if (t.delisted) return ?"already delisted";
      if (a.ledger == settings.launchQuote) return ?"the launch quote token cannot be delisted";
    } else {
      if (a.minPosition > 1_000_000_000_000_000_000) return ?"smallest position above 10^18 units";
    };
    null
  };
  public shared func validate_dao_list_token(a : ListArg) : async Validation {
    if (not B.amount(a.minPosition)) return #Err(B.AMOUNT_MSG);
    switch (listPlain(a)) { case (?e) return #Err(e); case null {} };
    if (a.delist) {
      let sym = switch (Map.get(tokens, Principal.compare, a.ledger)) { case (?t) t.symbol; case null "" };
      return #Ok("Delist " # sym # " (" # Principal.toText(a.ledger) # "): no new pools, swaps or positions in it; every exit stays open");
    };
    let l = L.actorOf(a.ledger);
    try {
      let f = await (with timeout = timeoutSec()) l.icrc1_fee();
      let d = await (with timeout = timeoutSec()) l.icrc1_decimals();
      let s = await (with timeout = timeoutSec()) l.icrc1_symbol();
      let how = switch (await* blockLog(a.ledger)) { case (#icrc3) "ICRC-3"; case (#icp) "the ICP ledger's query_blocks"; case (#none e) return #Err(e) };
      let was = switch (Map.get(tokens, Principal.compare, a.ledger)) { case (?t) " (now: smallest position " # Nat.toText(t.minPosition) # (if (t.delisted) ", delisted)" else ")"); case null "" };
      #Ok("List " # s # " by its ledger " # Principal.toText(a.ledger) # ": ledger fee " # Nat.toText(f) # ", " # Nat.toText(Nat8.toNat(d)) #
        " decimals, smallest position " # Nat.toText(a.minPosition) # " units, blocks read through " # how # was)
    } catch (e) { #Err("the ledger did not answer: " # Error.message(e)) }
  };
  public shared ({ caller }) func dao_list_token(a : ListArg) : async () {
    if (not B.amount(a.minPosition)) Runtime.trap(B.AMOUNT_MSG);
    requireGov(caller);
    switch (listPlain(a)) { case (?e) Runtime.trap(e); case null {} };
    if (a.delist) {
      let ?t = Map.get(tokens, Principal.compare, a.ledger) else Runtime.trap("not listed");
      t.delisted := true;
      return;
    };
    switch (await* listTokenDo(a.ledger, a.minPosition)) { case (#ok) {}; case (#err e) Runtime.trap(e) };
  };

  // pause, breaker

  public shared func validate_dao_pause(p : Bool) : async Validation {
    if (p == paused) return #Err(if (p) "already paused" else "not paused");
    #Ok(if (p) "Pause new swaps, positions and launches on the exchange; every exit, claim and sale on a curve stays open" else "Resume trading on the exchange")
  };
  public shared ({ caller }) func dao_pause(p : Bool) : async () {
    requireGov(caller);
    if (p == paused) Runtime.trap(if (p) "already paused" else "not paused");
    paused := p;
  };

  /// `pool` or `launch` (at most one) names the pool or launch opening to stop or clear; `ledger` is then one of
  /// that pool's tokens, or that launch's quote token. With neither, it is the token's own breaker.
  public type BreakerArg = { ledger : Principal; on : Bool; reason : Text; pool : ?Nat; launch : ?Nat };
  func breakerPlain(a : BreakerArg) : { #ok : Text; #err : Text } {
    let ?t = Map.get(tokens, Principal.compare, a.ledger) else return #err("not listed");
    if (a.on and (a.reason.size() == 0 or a.reason.size() > 200)) return #err("a reason of 1 to 200 characters");
    switch (a.pool, a.launch) {
      case (?_, ?_) return #err("a pool or a launch, not both");
      case (?pid, null) {
        let ?rec = Map.get(pools, Nat.compare, pid) else return #err("no pool " # Nat.toText(pid));
        if (rec.token0 != a.ledger and rec.token1 != a.ledger) return #err("pool " # Nat.toText(pid) # " does not hold " # t.symbol);
        let cur = Map.get(poolBreakers, Nat.compare, pid);
        if ((cur != null) == a.on) return #err(if (a.on) "the pool's breaker is already on" else "the pool's breaker is already off");
        return #ok(if (a.on) "Stop pool " # Nat.toText(pid) # " (holding " # t.symbol # "): " # a.reason
                   else "Clear the breaker on pool " # Nat.toText(pid) # " (holding " # t.symbol # "), set for: " # (switch cur { case (?w) w; case null "" }));
      };
      case (null, ?lid) {
        let ?l = Map.get(launches, Nat.compare, lid) else return #err("no launch " # Nat.toText(lid));
        if (l.quote != a.ledger) return #err("launch " # Nat.toText(lid) # " is not quoted in " # t.symbol);
        let cur = Map.get(openingBreakers, Nat.compare, lid);
        if ((cur != null) == a.on) return #err(if (a.on) "the opening's breaker is already on" else "the opening's breaker is already off");
        return #ok(if (a.on) "Stop the opening of launch " # Nat.toText(lid) # " (" # l.symbol # "): " # a.reason
                   else "Clear the breaker on the opening of launch " # Nat.toText(lid) # " (" # l.symbol # "), set for: " # (switch cur { case (?w) w; case null "" }));
      };
      case (null, null) {};
    };
    if (t.breaker == a.on) return #err(if (a.on) "the breaker is already on" else "the breaker is already off");
    #ok(if (a.on) "Stop new swaps in " # t.symbol # " (" # Principal.toText(a.ledger) # "): " # a.reason else "Clear the breaker on " # t.symbol # " (" # Principal.toText(a.ledger) # "), set for: " # t.breakerReason)
  };
  public shared func validate_dao_breaker(a : BreakerArg) : async Validation { val(breakerPlain(a)) };
  public shared ({ caller }) func dao_breaker(a : BreakerArg) : async () {
    requireGov(caller);
    switch (breakerPlain(a)) { case (#err e) Runtime.trap(e); case (#ok _) {} };
    switch (a.pool, a.launch) {
      case (?pid, _) { if (a.on) Map.add(poolBreakers, Nat.compare, pid, a.reason) else Map.remove(poolBreakers, Nat.compare, pid); return };
      case (null, ?lid) { if (a.on) Map.add(openingBreakers, Nat.compare, lid, a.reason) else Map.remove(openingBreakers, Nat.compare, lid); return };
      case (null, null) {};
    };
    let ?t = Map.get(tokens, Principal.compare, a.ledger) else Runtime.trap("not listed");
    t.breaker := a.on; t.breakerReason := if (a.on) a.reason else "";
  };

  // the launch ledger module: the DAO approves its hash, its size and the hash of each piece; anyone uploads the
  // pieces, in any order, and a piece is kept only when its own hash is on the approved list

  public type WasmArg = { sha256 : Blob; size : Nat; pieces : [Blob] };
  type WasmHead = { sha256 : Blob; size : Nat }; // the persistent part of an approval, as earlier builds stored it
  let WASM_MAX = 3_000_000;
  let PIECE_MAX = 1_000_000; // the module is cut every PIECE_MAX bytes: ceil(size / PIECE_MAX) pieces
  var wasmApproved : ?WasmHead = null;
  var wasmPieceHashes : [Blob] = []; // the approved pieces' SHA-256, in order; empty for an approval made before pieces
  let wasmPieces = List.empty<Blob>(); // at each listed place: that piece once held, else an empty blob
  var wasmReceived : Nat = 0; // bytes held
  var wasmReady : ?(Blob, Blob) = null; // complete and checked, waiting until no launch is being built

  /// The approval in force: none when nothing is approved, or when it was made before pieces were listed.
  func approvedNow() : ?WasmArg {
    switch (wasmApproved) {
      case (?h) { if (wasmPieceHashes.size() == 0) null else ?{ sha256 = h.sha256; size = h.size; pieces = wasmPieceHashes } };
      case null null;
    }
  };

  func wasmPlain(a : WasmArg) : { #ok : Text; #err : Text } {
    if (a.sha256.size() != 32) return #err("sha256: 32 bytes");
    if (a.size < 1_000 or a.size > WASM_MAX) return #err("size: 1000 to 3000000 bytes");
    let want = (a.size + 999_999) / PIECE_MAX; // ceil(size / PIECE_MAX)
    if (a.pieces.size() != want) return #err("pieces: a module of " # Nat.toText(a.size) # " bytes is cut every 1000000 bytes into " # Nat.toText(want) # " pieces, and " # Nat.toText(a.pieces.size()) # " are listed");
    for (h in a.pieces.values()) { if (h.size() != 32) return #err("pieces: each is a 32-byte SHA-256") };
    if (?a.sha256 == launchWasmHash) return #err("this module is already the launch ledger");
    var list = "";
    var i = 0;
    for (h in a.pieces.values()) { i += 1; list #= " Piece " # Nat.toText(i) # ": " # hex(h) # "." };
    #ok("Approve the launch ledger module with SHA-256 " # hex(a.sha256) # " and " # Nat.toText(a.size) #
      " bytes, cut every 1000000 bytes into " # Nat.toText(want) # " pieces." # list #
      " Anyone may upload the pieces, in any order; the exchange keeps a piece only if its SHA-256 is listed here, and puts the module in use only if the joined pieces match the module's SHA-256. Launches already being built keep the module they started with." #
      (switch (launchWasmHash) { case (?h) " Now in use: " # hex(h) # "."; case null " No module is in use now." }))
  };
  public shared func validate_dao_launch_wasm(a : WasmArg) : async Validation { if (not B.amount(a.size)) return #Err(B.AMOUNT_MSG); val(wasmPlain(a)) };
  public shared ({ caller }) func dao_launch_wasm(a : WasmArg) : async () {
    if (not B.amount(a.size)) Runtime.trap(B.AMOUNT_MSG);
    requireGov(caller);
    switch (wasmPlain(a)) { case (#err e) Runtime.trap(e); case (#ok _) {} };
    wasmApproved := ?{ sha256 = a.sha256; size = a.size };
    wasmPieceHashes := a.pieces;
    List.clear(wasmPieces);
    for (_ in a.pieces.values()) List.add(wasmPieces, "" : Blob);
    wasmReceived := 0;
    wasmReady := null;
  };

  /// Anyone: one piece of the approved module, in any order. Kept only when its SHA-256 is on the approved list.
  public shared func uploadLaunchWasm(bytes : Blob) : async { #ok : Text; #err : Text } {
    let ?a = approvedNow() else return #err("no module is approved");
    if (wasmReady != null) return #err("the upload is complete");
    if (bytes.size() == 0 or bytes.size() > PIECE_MAX) return #err("a piece is 1 to 1000000 bytes");
    let h = Sha256.fromBlob(#sha256, bytes);
    var listed = false;
    var added = false;
    var i = 0;
    for (p in a.pieces.values()) {
      if (p == h) {
        listed := true;
        if (List.at(wasmPieces, i).size() == 0) { List.put(wasmPieces, i, bytes); wasmReceived += bytes.size(); added := true };
      };
      i += 1;
    };
    if (not listed) return #err("this piece is not in the approved module (its SHA-256 is " # hex(h) # ")");
    var held = 0;
    for (b in List.values(wasmPieces)) { if (b.size() > 0) held += 1 };
    if (held < a.pieces.size()) {
      return #ok((if (added) "kept" else "already held") # ": " # Nat.toText(held) # " of " # Nat.toText(a.pieces.size()) # " pieces held");
    };
    let all = Blob.fromArray(Array.flatten<Nat8>(Array.map<Blob, [Nat8]>(List.toArray(wasmPieces), Blob.toArray)));
    if (all.size() != a.size or Sha256.fromBlob(#sha256, all) != a.sha256) {
      // every piece matched its listed hash, so the list itself does not make the module: only a new approval helps
      List.clear(wasmPieces);
      wasmReceived := 0;
      wasmApproved := null;
      wasmPieceHashes := [];
      return #err("the listed pieces do not make the approved module (size or SHA-256 differs); the DAO must approve a corrected list");
    };
    List.clear(wasmPieces);
    wasmReceived := 0;
    wasmReady := ?(all, a.sha256);
    wasmApproved := null;
    wasmPieceHashes := [];
    ignore switchWasm();
    #ok("complete and matching")
  };

  func building() : Bool {
    for (l in Map.values(launches)) {
      switch (l.stage) { case (#paying or #creating or #installing _ or #verifying _ or #handing _) return true; case _ {} };
    };
    false
  };
  /// Puts a checked module in use once no launch is being built (the sweeper calls it too).
  func switchWasm() : Bool {
    let ?(w, h) = wasmReady else return false;
    if (building()) return false;
    launchWasm := ?w;
    launchWasmHash := ?h;
    wasmReady := null;
    true
  };

  /// The upload's state: the approval in force, bytes held, which listed pieces are held, and the module in use.
  public query func launchWasmUpload() : async { approved : ?WasmArg; received : Nat; held : [Bool]; ready : Bool; inUse : ?Blob } {
    let a = approvedNow();
    let held = switch (a) { case (?_) Array.map<Blob, Bool>(List.toArray(wasmPieces), func(b) { b.size() > 0 }); case null [] };
    { approved = a; received = if (a == null) 0 else wasmReceived; held; ready = wasmReady != null; inUse = launchWasmHash }
  };

  // paying from the DAO book

  public type PayArg = { token : Principal; amount : Nat; to : Account };
  func payPlain(a : PayArg) : { #ok : Text; #err : Text } {
    let ?t = Map.get(tokens, Principal.compare, a.token) else return #err("not listed");
    let have = get(daoBook, a.token) + poolDao(a.token);
    if (a.amount <= t.fee or a.amount > have) return #err("the DAO holds " # Nat.toText(have) # " of " # t.symbol # "; the amount must be above the ledger fee and at most that");
    switch (a.to.subaccount) { case (?s) { if (s.size() != 32) return #err("a subaccount is 32 bytes") }; case null {} };
    #ok("Pay " # Nat.toText(a.amount) # " units of " # t.symbol # " (ledger " # Principal.toText(a.token) # "), less the ledger fee of " # Nat.toText(t.fee) # ", from the DAO's exchange fees to " #
      Principal.toText(a.to.owner) # (switch (a.to.subaccount) { case (?s) " subaccount " # hex(s); case null "" }) # "; the DAO holds " # Nat.toText(have))
  };
  public shared func validate_dao_pay(a : PayArg) : async Validation { if (not B.amount(a.amount)) return #Err(B.AMOUNT_MSG); val(payPlain(a)) };
  public shared ({ caller }) func dao_pay(a : PayArg) : async () {
    if (not B.amount(a.amount)) Runtime.trap(B.AMOUNT_MSG);
    requireGov(caller);
    switch (payPlain(a)) { case (#err e) Runtime.trap(e); case (#ok _) {} };
    collectPoolDao(a.token);
    let r = newRow(caller, #exit({ position = 0; what = "DAO payout" }));
    subFrom(daoBook, a.token, a.amount);
    addLeg(r, a.token, caller, a.to, a.amount, "DAO payout");
    r.stage := #committed;
    await* advance(r);
  };

  // DAO fees: the pools' DAO parts are collected into the DAO book, and the tokens the fee splitter shares are
  // sent to it

  /// The DAO part still inside the pools, for one token.
  func poolDao(tk : Principal) : Nat {
    var n = 0;
    for (x in Map.values(pools)) { if (x.token0 == tk) n += x.pool.dao0; if (x.token1 == tk) n += x.pool.dao1 };
    n
  };
  /// Moves the pools' DAO part of one token into the DAO book. The books' total is unchanged.
  func collectPoolDao(tk : Principal) {
    for (x in Map.values(pools)) {
      let p = x.pool;
      if (x.token0 == tk and p.dao0 > 0) { p.reserve0 -= p.dao0; addTo(daoBook, tk, p.dao0); p.dao0 := 0 };
      if (x.token1 == tk and p.dao1 > 0) { p.reserve1 -= p.dao1; addTo(daoBook, tk, p.dao1); p.dao1 := 0 };
    };
  };

  type Splitter = actor { books : shared query () -> async [{ token : Principal }] };
  let FORWARD_WHY = "DAO fees to the fee splitter";
  var lastForward : Nat64 = 0;
  var forwardingUntil : Nat64 = 0;
  var forwardNote : Text = "";

  /// Runs at most once per forwardSec; the sweeper calls it, and anyone may call forwardDaoFees().
  func forward() : async* Text {
    let ?sp = settings.feeSplitter else return "no fee splitter is set";
    if (now() < lastForward + Nat64.fromNat(settings.forwardSec * 1_000_000_000)) return "not due";
    if (forwardingUntil > now()) return "already running";
    forwardingUntil := now() + 900_000_000_000;
    let splitter : Splitter = actor (Principal.toText(sp));
    let shared_ = try { #ok(await (with timeout = timeoutSec()) splitter.books()) } catch (e) { #err(Error.message(e)) };
    var sent = 0;
    switch shared_ {
      case (#err e) { forwardingUntil := 0; forwardNote := "the fee splitter did not answer: " # e; return forwardNote };
      case (#ok list) {
        // after the await: settings may have changed while the splitter answered
        if (settings.feeSplitter != ?sp) { forwardingUntil := 0; return "the fee splitter changed" };
        lastForward := now();
        for (b in list.values()) {
          switch (Map.get(tokens, Principal.compare, b.token)) {
            case (?t) {
              collectPoolDao(b.token);
              let amt = get(daoBook, b.token);
              if (amt > t.fee and amt >= settings.forwardMinFees * t.fee) {
                let r = newRow(sp, #exit({ position = 0; what = FORWARD_WHY }));
                subFrom(daoBook, b.token, amt);
                addLeg(r, b.token, sp, { owner = sp; subaccount = null }, amt, FORWARD_WHY);
                r.result := "forwarded " # Nat.toText(amt) # " " # t.symbol;
                r.stage := #committed;
                sent += 1;
              };
            };
            case null {};
          };
        };
      };
    };
    forwardingUntil := 0;
    forwardNote := Nat.toText(sent) # " tokens forwarded";
    forwardNote
  };

  /// Anyone: forwards now if it is due (same rules as the sweeper).
  public shared func forwardDaoFees() : async Text { await* forward() };

  /// The sweeper's test before it starts a forward: the checks forward() makes before its first await.
  func forwardDue() : Bool {
    switch (settings.feeSplitter) { case null false; case (?_) now() >= lastForward + Nat64.fromNat(settings.forwardSec * 1_000_000_000) and forwardingUntil <= now() }
  };

  /// One forward in its own message. A trap in it ends this message only; its busy mark then expires (900 s) and the
  /// next due sweep starts another.
  func forwardTask() : async () {
    try { ignore await* forward() } catch (_) { forwardingUntil := 0 };
  };

  /// A forward refused for good goes back to the DAO book (the splitter cannot take a claim).
  func returnForward(g : Leg) {
    subFrom(owed, g.token, g.amount);
    addTo(daoBook, g.token, g.amount);
    Map.remove(openLegs, Nat.compare, g.id);
    g.state := #returned;
  };

  public query func daoFees() : async { book : [(Principal, Nat)]; inPools : [(Principal, Nat)]; lastForward : Nat64; note : Text } {
    let inPools = List.empty<(Principal, Nat)>();
    for (tk in Map.keys(tokens)) { let n = poolDao(tk); if (n > 0) List.add(inPools, (tk, n)) };
    { book = Iter.toArray(Map.entries(daoBook)); inPools = List.toArray(inPools); lastForward; note = forwardNote }
  };

  public type TokenView = { ledger : Principal; symbol : Text; fee : Nat; decimals : Nat8; minPosition : Nat; breaker : Bool; reason : Text; delisted : Bool };
  /// Every token the exchange knows, listed or delisted, with its smallest position and breaker.
  public query func listTokens() : async [TokenView] {
    Iter.toArray(Iter.map<TokenInfo, TokenView>(Map.values(tokens), func(t) {
      { ledger = t.ledger; symbol = t.symbol; fee = t.fee; decimals = t.decimals; minPosition = t.minPosition; breaker = t.breaker; reason = t.breakerReason; delisted = t.delisted }
    }))
  };

  func hex(b : Blob) : Text {
    let d = "0123456789abcdef".chars() |> Iter.toArray(_);
    var s = "";
    for (x in Blob.toArray(b).values()) { let n = Nat8.toNat(x); s #= Text.fromChar(d[n / 16]) # Text.fromChar(d[n % 16]) };
    s
  };

  // ── Exits: no pause check, no breaker check ────────────────────────────────────────

  /// Remove liquidity (all of it when `liquidity` is null) and collect everything owed.
  public shared ({ caller }) func removeLiquidity(position : Nat, liquidity : ?Nat, to : ?Account) : async { #ok : Receipt; #err : Text } {
    if (not B.id(position)) return #err(B.ID_MSG);
    if (not B.optAmount(liquidity)) return #err(B.AMOUNT_MSG);
    if (not acctOk(to)) return #err(SUB_MSG);
    let ?pr = Map.get(positions, Nat.compare, position) else return #err("no position");
    if (pr.owner != caller) return #err("not your position");
    if (pr.locked) return #err("locked position: liquidity cannot be removed by anyone");
    let ?rec = Map.get(pools, Nat.compare, pr.pool) else return #err("no pool");
    let ?q = Map.get(rec.pool.positions, Nat.compare, position) else return #err("no position");
    let amt = switch liquidity { case (?l) Nat.min(l, q.liquidity); case null q.liquidity };
    let r = newRow(caller, #exit({ position; what = "remove" }));
    let dest = switch to { case (?x) x; case null { { owner = caller; subaccount = null } } };
    var b0 = 0; var b1 = 0;
    if (amt > 0 or q.liquidity > 0) {
      switch (P.burn(rec.pool, position, amt)) { case (#err e) return #err("burn: " # e); case (#ok((x0, x1))) { b0 := x0; b1 := x1 } };
    };
    switch (P.collect(rec.pool, position, U.MAX_U128, U.MAX_U128)) {
      case (#err e) return #err("collect: " # e);
      case (#ok((c0, c1))) {
        addLeg(r, rec.token0, caller, dest, c0, "withdrawal");
        addLeg(r, rec.token1, caller, dest, c1, "withdrawal");
        paid(position, b0, b1, c0 - Nat.min(b0, c0) : Nat, c1 - Nat.min(b1, c1) : Nat);
      };
    };
    P.dropIfEmpty(rec.pool, position);
    if (Map.get(rec.pool.positions, Nat.compare, position) == null) {
      Map.remove(positions, Nat.compare, position);
      disown(caller, position);
    };
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r))
  };

  /// Collect the fees a position has earned, leaving its liquidity in place.
  public shared ({ caller }) func collectFees(position : Nat, to : ?Account) : async { #ok : Receipt; #err : Text } {
    if (not B.id(position)) return #err(B.ID_MSG);
    if (not acctOk(to)) return #err(SUB_MSG);
    let ?pr = Map.get(positions, Nat.compare, position) else return #err("no position");
    if (pr.owner != caller) return #err("not your position");
    // a launch's locked position is owned by the exchange; its fees are split by collectLaunchFees only
    if (pr.locked) return #err("locked position: its fees are collected with collectLaunchFees");
    let ?rec = Map.get(pools, Nat.compare, pr.pool) else return #err("no pool");
    let ?q = Map.get(rec.pool.positions, Nat.compare, position) else return #err("no position");
    // a token's fees are sent only when they are above its ledger fee; the rest stays in the position
    let (e0, e1) = P.earned(rec.pool, position);
    let take0 = e0 > feeOf(rec.token0);
    let take1 = e1 > feeOf(rec.token1);
    if (not take0 and not take1) return #err("the fees earned are below the ledger fee; they stay in the position and keep adding up");
    let r = newRow(caller, #exit({ position; what = "collect" }));
    let dest = switch to { case (?x) x; case null { { owner = caller; subaccount = null } } };
    if (q.liquidity > 0) { switch (P.burn(rec.pool, position, 0)) { case (#err e) return #err("update: " # e); case (#ok _) {} } };
    switch (P.collect(rec.pool, position, if take0 U.MAX_U128 else 0, if take1 U.MAX_U128 else 0)) {
      case (#err e) return #err("collect: " # e);
      case (#ok((c0, c1))) { addLeg(r, rec.token0, caller, dest, c0, "fees"); addLeg(r, rec.token1, caller, dest, c1, "fees"); paid(position, 0, 0, c0, c1) };
    };
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r))
  };

  /// Take a claim (a payout that was not delivered) to any account. Only claims proven undelivered
  /// can be redirected; an attempt whose outcome is still unknown is first resolved.
  public shared ({ caller }) func takeClaim(leg : Nat, to : ?Account) : async { #ok : LegView; #err : Text } {
    if (not B.id(leg)) return #err(B.ID_MSG);
    if (not acctOk(to)) return #err(SUB_MSG);
    let ?g = Map.get(legs, Nat.compare, leg) else return #err("no claim");
    if (g.owner != caller) return #err("not your claim");
    switch (g.state) {
      case (#claim why) {
        if (why == "below the ledger fee") return #err("below the ledger fee; merge your claims in this token first");
        switch to { case (?x) g.to := x; case null {} };
        g.created := now(); g.definitive := null; g.state := #queued;
      };
      case (#queued) { switch to { case (?x) g.to := x; case null {} } };
      case (#paid _) return #ok(legView(g));
      case (#merged l) return #err("merged into claim " # Nat.toText(l));
      case (#returned) return #err("returned to the DAO book");
      case (#sending or #unknown) {};
    };
    await* payOnce(g);
    #ok(legView(g))
  };

  /// Merge all of the caller's undelivered claims in one token into one payout.
  public shared ({ caller }) func mergeClaims(token : Principal, to : ?Account) : async { #ok : LegView; #err : Text } {
    if (not acctOk(to)) return #err(SUB_MSG);
    let ?ids = Map.get(legsByOwner, Principal.compare, caller) else return #err("no claims");
    var total = 0;
    let merged = List.empty<Leg>();
    for (id in List.values(ids)) {
      switch (Map.get(legs, Nat.compare, id)) {
        case (?g) { switch (g.state) { case (#claim _) { if (g.token == token) { total += g.amount; List.add(merged, g) } }; case _ {} } };
        case null {};
      };
    };
    if (total == 0) return #err("no claims in this token");
    let r = newRow(caller, #exit({ position = 0; what = "merge claims" }));
    r.stage := #committed;
    for (g in List.values(merged)) { Map.remove(openLegs, Nat.compare, g.id); subFrom(owed, g.token, g.amount) };
    addLeg(r, token, caller, switch to { case (?x) x; case null { { owner = caller; subaccount = null } } }, total, "merged claims");
    for (g in List.values(merged)) { g.state := #merged(r.legs[0]) };
    await* advance(r);
    let ?g = Map.get(legs, Nat.compare, r.legs[0]) else return #err("leg");
    #ok(legView(g))
  };

  // ── Timer: finish what is open ─────────────────────────────────────────────────────

  var sweepingUntil : Nat64 = 0;
  func sweep() : async () {
    if (sweepingUntil > now()) return;
    sweepingUntil := now() + 900_000_000_000;
    ignore activateDue();
    ignore switchWasm();
    pruneSearches();
    // DAO fees go out in their own message, which the sweep starts and never awaits: a fault in
    // forwarding cannot stop the payouts below
    if (forwardDue()) ignore forwardTask();
    try {
      for (l in buildingLaunches().values()) await* buildLaunch(l);
      // started attempts run as parallel self-calls; the sweep awaits them all before it ends
      let tasks = List.empty<async ()>();
      let startedFor = Map.empty<Principal, Nat>();
      func slot(tok : Principal) : Bool {
        let ?t = Map.get(tokens, Principal.compare, tok) else return false;
        let used = t.inFlight + (switch (Map.get(startedFor, Principal.compare, tok)) { case (?n) n; case null 0 });
        used < Nat.min(settings.maxInFlightPerToken, LEDGER_QUEUE)
      };
      func use(tok : Principal) { Map.add(startedFor, Principal.compare, tok, 1 + (switch (Map.get(startedFor, Principal.compare, tok)) { case (?n) n; case null 0 })) };
      // pulls: one task per row, which works each of the row's open pulls in turn (advance)
      let rowsStarted = Map.empty<Nat, ()>();
      var started = 0;
      let (pullScan, pullNext) = scan(openPulls, pullCursor);
      var cursor = pullCursor;
      label pullsLoop for (pid in pullScan.values()) {
        if (started >= SWEEP_PULLS) break pullsLoop;
        cursor := pid + 1;
        switch (Map.get(pulls, Nat.compare, pid)) {
          case (?p) {
            switch (Map.get(rows, Nat.compare, p.row)) {
              case (?r) {
                if (Map.get(rowsStarted, Nat.compare, r.id) == null and r.busyUntil <= now()) {
                  var free = true;
                  for (q in r.pulls.values()) { let x = pullOf(q); if ((x.state == #queued or x.state == #unknown) and not slot(x.token)) free := false };
                  if (free) {
                    for (q in r.pulls.values()) { let x = pullOf(q); if (x.state == #queued or x.state == #unknown) use(x.token) };
                    Map.add(rowsStarted, Nat.compare, r.id, ());
                    List.add(tasks, rowTask(r.id));
                    started += 1;
                  };
                };
              };
              case null {};
            };
          };
          case null {};
        };
      };
      pullCursor := if (started < SWEEP_PULLS) pullNext else cursor;
      // payouts: one task per leg; claims kept for retry are queued again here, synchronously
      started := 0;
      let (legScan, legNext) = scan(openLegs, legCursor);
      cursor := legCursor;
      label legsLoop for (lid in legScan.values()) {
        if (started >= SWEEP_LEGS) break legsLoop;
        cursor := lid + 1;
        switch (Map.get(legs, Nat.compare, lid)) {
          case (?g) {
            switch (g.state) {
              case (#queued or #unknown) { if (slot(g.token)) { use(g.token); List.add(tasks, legTask(g.id)); started += 1 } };
              case (#claim why) {
                if (g.why == FORWARD_WHY and (why == "below the ledger fee" or g.attempts >= settings.claimAutoRetries)) { returnForward(g); settle(g.row) }
                else if (why != "below the ledger fee" and g.attempts < settings.claimAutoRetries and slot(g.token)) {
                  g.created := now(); g.definitive := null; g.state := #queued; use(g.token); List.add(tasks, legTask(g.id)); started += 1;
                };
              };
              case _ {};
            };
          };
          case null {};
        };
      };
      legCursor := if (started < SWEEP_LEGS) legNext else cursor;
      for (f in List.values(tasks)) { try { await f } catch (_) {} };
    } catch (_) {};
    compactSweep();
    sweepingUntil := 0;
  };

  // ── Journal retention ──────────────────────────────────────────────────────────────

  /// Finished: done or refused, every pull credited or failed, every leg paid, returned or merged, not busy.
  func rowFinished(r : Row) : Bool {
    switch (r.stage) { case (#done or #refused _) {}; case _ return false };
    if (r.busyUntil > now()) return false;
    for (pid in r.pulls.values()) {
      switch (Map.get(pulls, Nat.compare, pid)) { case (?p) { switch (p.state) { case (#credited _ or #failed _) {}; case _ return false } }; case null {} };
    };
    for (lid in r.legs.values()) {
      switch (Map.get(legs, Nat.compare, lid)) { case (?g) { switch (g.state) { case (#paid _ or #returned or #merged _) {}; case _ return false } }; case null {} };
    };
    true
  };

  func pullStateText(s : PullState) : Text {
    switch s { case (#queued) "queued"; case (#sending) "sending"; case (#unknown) "unknown"; case (#credited b) "credited " # Nat.toText(b); case (#failed w) "failed: " # w }
  };
  func lp(t : Text) : Text { Nat.toText(t.size()) # ":" # t };
  func acctText(a : Account) : Text { Principal.toText(a.owner) # "." # (switch (a.subaccount) { case (?b) hex(b); case null "" }) };

  /// A compacted row's canonical text: length-prefixed fields, from what getRow and getPulls show.
  ///   row <id> <stage> <result>, then per pull: pull <id> <token> <from> <amount> <state>,
  ///   then per leg: leg <id> <token> <amount> <to> <state> <why>; an account is owner "." subaccount hex.
  func canon(r : Row) : Text {
    var t = lp("row") # lp(Nat.toText(r.id)) # lp(stageText(r.stage)) # lp(r.result);
    for (pid in r.pulls.values()) {
      switch (Map.get(pulls, Nat.compare, pid)) {
        case (?p) { t #= lp("pull") # lp(Nat.toText(p.id)) # lp(Principal.toText(p.token)) # lp(acctText(p.from)) # lp(Nat.toText(p.amount)) # lp(pullStateText(p.state)) };
        case null {};
      };
    };
    for (lid in r.legs.values()) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) { t #= lp("leg") # lp(Nat.toText(g.id)) # lp(Principal.toText(g.token)) # lp(Nat.toText(g.amount)) # lp(acctText(g.to)) # lp(legState(g.state)) # lp(g.why) };
        case null {};
      };
    };
    t
  };

  /// Folds a finished row into the chain and removes it: chain := sha256(chain ++ sha256(canon(row))).
  func compactRow(r : Row, gone : Map.Map<Nat, ()>) {
    let d = Sha256.Digest(#sha256);
    d.writeBlob(compactedChain);
    d.writeBlob(Sha256.fromBlob(#sha256, Text.encodeUtf8(canon(r))));
    compactedChain := d.sum();
    compactedCount += 1;
    for (pid in r.pulls.values()) { Map.remove(pulls, Nat.compare, pid); Map.remove(openPulls, Nat.compare, pid) };
    for (lid in r.legs.values()) {
      switch (Map.get(legs, Nat.compare, lid)) { case (?g) { Map.add(gone, Nat.compare, lid, ()); ignore g }; case null {} };
      Map.remove(legs, Nat.compare, lid);
      Map.remove(openLegs, Nat.compare, lid);
    };
    Map.remove(rows, Nat.compare, r.id);
  };

  /// One compaction pass (run at the end of every sweep): rows held earlier first, then the scan from its
  /// position, in increasing id order, until a row younger than retentionSec, 500 compacted, or 1,000 of each read.
  func compactSweep() {
    let age = Nat64.fromNat(retentionSec * 1_000_000_000);
    if (now() < age) return;
    let cutoff = now() - age;
    let ids = List.empty<Nat>();
    let owners = Map.empty<Principal, ()>();
    let gone = Map.empty<Nat, ()>();
    var looked = 0;
    func take(r : Row) {
      for (lid in r.legs.values()) { switch (Map.get(legs, Nat.compare, lid)) { case (?g) Map.add(owners, Principal.compare, g.owner, ()); case null {} } };
      compactRow(r, gone);
      List.add(ids, r.id);
    };
    // held rows: at most 1,000 per pass, from a rotating position, so a long-held set cannot stall the rest
    let heldNow = List.empty<Nat>();
    label h for ((id, _) in Map.entriesFrom(retentionHeld, Nat.compare, heldCursor)) {
      if (List.size(heldNow) >= 1_000) break h;
      List.add(heldNow, id);
    };
    heldCursor := if (List.size(heldNow) < 1_000) 0 else (switch (List.last(heldNow)) { case (?x) x + 1; case null 0 });
    for (id in List.values(heldNow)) {
      if (List.size(ids) < 500) {
        looked += 1;
        switch (Map.get(rows, Nat.compare, id)) {
          // still older than the current cutoff: a raised retentionSec applies to held rows too
          case (?r) { if (rowFinished(r) and r.created <= cutoff) { take(r); Map.remove(retentionHeld, Nat.compare, id) } };
          case null Map.remove(retentionHeld, Nat.compare, id);
        };
      };
    };
    // the scan reads ahead first (at most 1,000 rows): rows are removed below, not while the map is iterated
    let ahead = List.empty<Row>();
    label read for ((id, r) in Map.entriesFrom(rows, Nat.compare, retentionCursor)) {
      if (List.size(ahead) >= 1_000 or r.created > cutoff) break read;
      List.add(ahead, r);
    };
    for (r in List.values(ahead)) {
      if (List.size(ids) < 500) {
        looked += 1;
        if (rowFinished(r)) take(r) else Map.add(retentionHeld, Nat.compare, r.id, ());
        retentionCursor := r.id + 1;
      };
    };
    if (List.size(ids) == 0) return;
    // the owners' leg lists lose the removed legs, each list filtered once
    for (o in Map.keys(owners)) {
      switch (Map.get(legsByOwner, Principal.compare, o)) {
        case (?xs) {
          let keep = List.filter<Nat>(xs, func(x) { Map.get(gone, Nat.compare, x) == null });
          if (List.size(keep) == 0) Map.remove(legsByOwner, Principal.compare, o) else Map.add(legsByOwner, Principal.compare, o, keep);
        };
        case null {};
      };
    };
    let arr = List.toArray(ids);
    List.add(compactedBatches, { lo = arr[0]; hi = arr[arr.size() - 1]; first = compactedCount - arr.size() : Nat; ids = arr });
  };

  /// The chain index of a compacted row id, from the batches (ids ascending within a batch).
  func compactedIndex(id : Nat) : ?Nat {
    for (b in List.values(compactedBatches)) {
      if (id >= b.lo and id <= b.hi) {
        var lo = 0;
        var hi = b.ids.size();
        while (lo < hi) { let m = (lo + hi) / 2; if (b.ids[m] < id) lo := m + 1 else hi := m };
        if (lo < b.ids.size() and b.ids[lo] == id) return ?(b.first + lo);
      };
    };
    null
  };

  // the sweeper's walk: per sweep at most SWEEP_PULLS rows with open pulls and
  // SWEEP_LEGS payouts are started, from a saved cursor, and at most SWEEP_SCAN ids of each open set are examined;
  // the walk wraps around, so every open item is reached in turn (the model's L-4, proofs/tla/Journal.tla)
  let SWEEP_PULLS = 100;
  let SWEEP_LEGS = 200;
  let SWEEP_SCAN = 2_000;
  // calls to one ledger at once, whatever maxInFlightPerToken says: the IC's bound on a canister's outstanding
  // requests to one destination is 500
  let LEDGER_QUEUE = 500;
  var pullCursor : Nat = 0;
  var legCursor : Nat = 0;

  /// The ids of `set` from `cursor` on, then from the start, each at most once, at most SWEEP_SCAN of them, and the
  /// cursor after the last one listed (the start again when the walk listed the whole set).
  func scan(set : Map.Map<Nat, ()>, from : Nat) : ([Nat], Nat) {
    let out = List.empty<Nat>();
    var next = from;
    label tail for ((id, _) in Map.entriesFrom(set, Nat.compare, from)) {
      if (List.size(out) >= SWEEP_SCAN) break tail;
      List.add(out, id); next := id + 1;
    };
    if (List.size(out) < SWEEP_SCAN) {
      next := 0;
      label head for ((id, _) in Map.entries(set)) {
        if (id >= from or List.size(out) >= SWEEP_SCAN) break head;
        List.add(out, id); next := id + 1;
      };
      if (List.size(out) < SWEEP_SCAN) next := 0;
    };
    (List.toArray(out), next)
  };

  /// One row, worked in its own message: the sweep starts many at once and awaits them together.
  func rowTask(id : Nat) : async () { switch (Map.get(rows, Nat.compare, id)) { case (?r) await* advance(r); case null {} } };
  /// One payout, worked in its own message.
  func legTask(id : Nat) : async () {
    switch (Map.get(legs, Nat.compare, id)) { case (?g) { await* payOnce(g); settle(g.row) }; case null {} }
  };

  func settle(rowId : Nat) {
    switch (Map.get(rows, Nat.compare, rowId)) {
      case (?r) {
        if (r.stage == #committed) {
          var open = false;
          for (lid in r.legs.values()) { switch (Map.get(legs, Nat.compare, lid)) { case (?g) { switch (g.state) { case (#paid _ or #claim _ or #returned) {}; case _ open := true } }; case null {} } };
          if (not open) r.stage := #done;
        };
      };
      case null {};
    }
  };


  public func runSweep() : async () { await sweep() };

  // ── Views ──────────────────────────────────────────────────────────────────────────

  func stageText(s : Stage) : Text { switch s { case (#pulling) "pulling"; case (#inRound p) "in round " # Nat.toText(p); case (#inOpening l) "in the opening round of launch " # Nat.toText(l); case (#committed) "committed"; case (#refused w) "refused: " # w; case (#done) "done" } };
  func legState(s : LegState) : Text { switch s { case (#queued) "queued"; case (#sending) "sending"; case (#unknown) "unknown"; case (#paid b) "paid " # Nat.toText(b); case (#claim w) "claim: " # w; case (#merged l) "merged into " # Nat.toText(l); case (#returned) "returned to the DAO book" } };
  func legView(g : Leg) : LegView { { id = g.id; token = g.token; amount = g.amount; to = g.to; state = legState(g.state); why = g.why } };
  func receipt(r : Row) : Receipt {
    let ls = Array.filterMap<Nat, LegView>(r.legs, func(id) { switch (Map.get(legs, Nat.compare, id)) { case (?g) ?legView(g); case null null } });
    { row = r.id; stage = stageText(r.stage); result = r.result; legs = ls; compacted = null }
  };

  public type PullView = { id : Nat; token : Principal; from : Account; amount : Nat; state : Text };
  public query func getPulls(row : Nat) : async [PullView] {
    if (not B.id(row)) return [];
    let ?r = Map.get(rows, Nat.compare, row) else return [];
    Array.map<Nat, PullView>(r.pulls, func(id) {
      let p = pullOf(id);
      { id; token = p.token; from = p.from; amount = p.amount;
        state = switch (p.state) { case (#queued) "queued"; case (#sending) "sending"; case (#unknown) "unknown"; case (#credited b) "credited " # Nat.toText(b); case (#failed w) "failed: " # w } }
    })
  };
  public query func rowCount() : async Nat { nextId };

  public type CarryView = { left : Nat; out : Nat; rounds : Nat };
  /// What is left of an order that rounds filled in part, the output it has had and the rounds it was filled in.
  public query func getCarry(id : Nat) : async ?CarryView {
    if (not B.id(id)) return null;
    switch (Map.get(carries, Nat.compare, id)) { case (?c) ?{ left = c.left; out = c.out; rounds = c.rounds }; case null null }
  };
  public query func getRow(id : Nat) : async ?Receipt {
    if (not B.id(id)) return null;
    switch (Map.get(rows, Nat.compare, id)) {
      case (?r) ?receipt(r);
      case null {
        switch (compactedIndex(id)) {
          case (?i) ?{ row = id; stage = "compacted"; result = ""; legs = []; compacted = ?{ chainIndex = i } };
          case null null;
        }
      };
    }
  };

  public type JournalView = {
    retentionSec : Nat; pendingRetentionSec : ?Nat; rows : Nat; pulls : Nat; legs : Nat; compacted : Nat; chain : Blob;
    held : Nat; forgotten : Nat; batches : Nat;
  };
  public query func getJournal() : async JournalView {
    { retentionSec; pendingRetentionSec; rows = Map.size(rows); pulls = Map.size(pulls); legs = Map.size(legs); compacted = compactedCount;
      chain = compactedChain; held = Map.size(retentionHeld); forgotten = forgottenCount; batches = List.size(compactedBatches) }
  };

  public query func myClaims(owner : Principal) : async [LegView] {
    let ?ids = Map.get(legsByOwner, Principal.compare, owner) else return [];
    let out = List.empty<LegView>();
    for (id in List.values(ids)) { switch (Map.get(legs, Nat.compare, id)) { case (?g) { switch (g.state) { case (#paid _ or #merged _) {}; case _ List.add(out, legView(g)) } }; case null {} } };
    List.toArray(out)
  };

  public type PoolView = {
    id : Nat; token0 : Principal; token1 : Principal; fee : Nat; sqrtPriceX96 : Nat; tick : Int; liquidity : Nat;
    reserve0 : Nat; reserve1 : Nat; dao0 : Nat; dao1 : Nat; fg0 : Nat; fg1 : Nat; ticks : Nat; positions : Nat;
  };
  func poolView(x : PoolRec) : PoolView {
    let p = x.pool;
    { id = p.id; token0 = x.token0; token1 = x.token1; fee = p.fee; sqrtPriceX96 = p.sqrtPriceX96; tick = p.tick; liquidity = p.liquidity;
      reserve0 = p.reserve0; reserve1 = p.reserve1; dao0 = p.dao0; dao1 = p.dao1; fg0 = p.fg0; fg1 = p.fg1;
      ticks = Map.size(p.ticks); positions = Map.size(p.positions) }
  };
  public query func getPool(id : Nat) : async ?PoolView { if (not B.id(id)) return null; switch (Map.get(pools, Nat.compare, id)) { case (?x) ?poolView(x); case null null } };
  public query func listPools() : async [PoolView] { Iter.toArray(Iter.map<PoolRec, PoolView>(Map.values(pools), poolView)) };

  /// One page of a list reply: the items from position `start` of the list, in
  /// its usual order, at most `limit` of them (at most PAGE_ITEMS) and at most PAGE_BYTES bytes of encoded items,
  /// and always one item when one is left. `next` is the position to ask for next (null once the list is done) and
  /// `total` the number of positions. A write between two pages can shift positions.
  public type Page<T> = { items : [T]; next : ?Nat; total : Nat };
  let PAGE_ITEMS = 1_000;
  let PAGE_BYTES = 1_000_000;
  let PAGE_SCAN = 50_000;

  func page<A, T>(src : Iter.Iter<A>, total : Nat, start : Nat, limit : Nat, view : A -> ?T, size : T -> Nat) : Page<T> {
    if (not B.id(start) or start >= total) return { items = []; next = null; total };
    let out = List.empty<T>();
    let it = Iter.drop(src, start);
    let most = Nat.min(limit, PAGE_ITEMS);
    var pos = start;
    var bytes = 0;
    label walk while (List.size(out) < most and pos < total and (pos - start : Nat) < PAGE_SCAN) {
      let ?a = it.next() else break walk;
      switch (view(a)) {
        case (?t) {
          let b = size(t);
          if (List.size(out) > 0 and bytes + b > PAGE_BYTES) break walk;
          List.add(out, t);
          bytes += b;
        };
        case null {};
      };
      pos += 1;
    };
    { items = List.toArray(out); next = if (pos < total) ?pos else null; total }
  };

  // Upper bounds of the Candid encoding of one value: LEB128 for nat, SLEB128 for int, a principal as its flag,
  // length and bytes, text as its length and UTF-8 bytes.
  func natBytes(n : Nat) : Nat { var k = 1; var x = n / 128; while (x > 0) { k += 1; x /= 128 }; k };
  func intBytes(i : Int) : Nat { natBytes(Int.abs(i) * 2) };
  func prinBytes(p : Principal) : Nat { let n = Blob.size(Principal.toBlob(p)); 1 + natBytes(n) + n };
  func textBytes(t : Text) : Nat { let n = Blob.size(Text.encodeUtf8(t)); natBytes(n) + n };
  func optNatBytes(o : ?Nat) : Nat { switch o { case (?n) 1 + natBytes(n); case null 1 } };
  func acctBytes(a : L.Account) : Nat {
    prinBytes(a.owner) + (switch (a.subaccount) { case (?s) 1 + natBytes(Blob.size(s)) + Blob.size(s); case null 1 })
  };
  func natsBytes(v : [Nat]) : Nat { var n = natBytes(v.size()); for (x in v.values()) n += natBytes(x); n };

  func poolViewBytes(v : PoolView) : Nat {
    natBytes(v.id) + prinBytes(v.token0) + prinBytes(v.token1) + natBytes(v.fee) + natBytes(v.sqrtPriceX96) + intBytes(v.tick)
      + natBytes(v.liquidity) + natBytes(v.reserve0) + natBytes(v.reserve1) + natBytes(v.dao0) + natBytes(v.dao1)
      + natBytes(v.fg0) + natBytes(v.fg1) + natBytes(v.ticks) + natBytes(v.positions)
  };
  func launchViewBytes(v : LaunchView) : Nat {
    natBytes(v.id) + prinBytes(v.creator) + textBytes(v.name) + textBytes(v.symbol)
      + (switch (v.ledger) { case (?p) 1 + prinBytes(p); case null 1 }) + prinBytes(v.quote) + textBytes(v.stage)
      + natsBytes([v.q0, v.t0, v.s, v.supply, v.poolTokens, v.q, v.t, v.sold, v.realQuote, v.feeBps]) + 8
      + natsBytes([v.openingNet, v.openingCapNet, v.creatorNet, v.creatorCapNet]) + natsBytes(v.openingOrders)
      + optNatBytes(v.pool) + optNatBytes(v.position) + natBytes(v.attempts) + natBytes(v.pricedOut) + optNatBytes(v.sidePosition)
  };
  func tokenViewBytes(v : TokenView) : Nat {
    prinBytes(v.ledger) + textBytes(v.symbol) + natBytes(v.fee) + 1 + natBytes(v.minPosition) + 1 + textBytes(v.reason) + 1
  };
  func legViewBytes(v : LegView) : Nat {
    natBytes(v.id) + prinBytes(v.token) + natBytes(v.amount) + acctBytes(v.to) + textBytes(v.state) + textBytes(v.why)
  };
  func bookBytes(v : Book) : Nat {
    prinBytes(v.token) + natsBytes([v.reserves, v.escrow, v.owed, v.total, v.inFlight])
  };
  func tickBytes((t, n) : (Int, Int)) : Nat { intBytes(t) + intBytes(n) };

  /// listPools, a page at a time.
  public query func listPoolsPage(start : Nat, limit : Nat) : async Page<PoolView> {
    page<PoolRec, PoolView>(Map.values(pools), Map.size(pools), start, limit, func(x) { ?poolView(x) }, poolViewBytes)
  };

  /// listLaunches, a page at a time.
  public query func listLaunchesPage(start : Nat, limit : Nat) : async Page<LaunchView> {
    page<LaunchRec, LaunchView>(Map.values(launches), Map.size(launches), start, limit, func(l) { ?launchView(l) }, launchViewBytes)
  };

  /// listTokens, a page at a time.
  public query func listTokensPage(start : Nat, limit : Nat) : async Page<TokenView> {
    page<TokenInfo, TokenView>(Map.values(tokens), Map.size(tokens), start, limit, func(t) {
      ?{ ledger = t.ledger; symbol = t.symbol; fee = t.fee; decimals = t.decimals; minPosition = t.minPosition; breaker = t.breaker; reason = t.breakerReason; delisted = t.delisted }
    }, tokenViewBytes)
  };

  /// myClaims, a page at a time. Positions run over all of the owner's payouts; paid and merged ones are left out
  /// of the items, as in myClaims.
  public query func myClaimsPage(owner : Principal, start : Nat, limit : Nat) : async Page<LegView> {
    let ?ids = Map.get(legsByOwner, Principal.compare, owner) else return { items = []; next = null; total = 0 };
    page<Nat, LegView>(List.values(ids), List.size(ids), start, limit, func(id) {
      switch (Map.get(legs, Nat.compare, id)) { case (?g) { switch (g.state) { case (#paid _ or #merged _) null; case _ ?legView(g) } }; case null null }
    }, legViewBytes)
  };

  /// books, a page at a time (one book per listed token, in the order of books).
  public query func booksPage(start : Nat, limit : Nat) : async Page<Book> {
    page<(Principal, TokenInfo), Book>(Map.entries(tokens), Map.size(tokens), start, limit, func((tk, t)) {
      var res = 0;
      for (x in Map.values(pools)) { if (x.token0 == tk) res += x.pool.reserve0; if (x.token1 == tk) res += x.pool.reserve1 };
      for (l in Map.values(launches)) { res += curveHolds(l, tk) };
      res += get(daoBook, tk);
      let e = get(escrow, tk); let o = get(owed, tk);
      ?{ token = tk; reserves = res; escrow = e; owed = o; total = res + e + o; inFlight = t.inFlight }
    }, bookBytes)
  };

  /// poolTicks, a page at a time.
  public query func poolTicksPage(pid : Nat, start : Nat, limit : Nat) : async Page<(Int, Int)> {
    if (not B.id(pid)) return { items = []; next = null; total = 0 };
    let ?x = Map.get(pools, Nat.compare, pid) else return { items = []; next = null; total = 0 };
    page<(Int, P.TickInfo), (Int, Int)>(Map.entries(x.pool.ticks), Map.size(x.pool.ticks), start, limit, func((t, i)) { ?(t, i.net) }, tickBytes)
  };
  public query func poolFor(tokenA : Principal, tokenB : Principal, fee : Nat) : async ?Nat {
    if (not B.amount(fee)) return null;
    let (x, y) = if (Principal.compare(tokenA, tokenB) == #less) (tokenA, tokenB) else (tokenB, tokenA);
    Map.get(pairs, Text.compare, pairKey(x, y, fee))
  };

  /// owed: credited to the position; earned: what a collection could take now (owed plus fees since its last update)
  /// basis: what the position took in and gave back (null for a position made before these counters existed)
  public type BasisView = { put0 : Nat; put1 : Nat; back0 : Nat; back1 : Nat; fees0Paid : Nat; fees1Paid : Nat };
  public type PositionView = { id : Nat; owner : Principal; pool : Nat; lower : Int; upper : Int; liquidity : Nat; owed0 : Nat; owed1 : Nat; earned0 : Nat; earned1 : Nat; locked : Bool; basis : ?BasisView };
  func positionView(id : Nat) : ?PositionView {
    let ?pr = Map.get(positions, Nat.compare, id) else return null;
    let ?rec = Map.get(pools, Nat.compare, pr.pool) else return null;
    let ?q = Map.get(rec.pool.positions, Nat.compare, id) else return null;
    let (earned0, earned1) = P.earned(rec.pool, id);
    let basis = switch (Map.get(positionBasis, Nat.compare, id)) {
      case (?b) ?{ put0 = b.put0; put1 = b.put1; back0 = b.back0; back1 = b.back1; fees0Paid = b.fees0Paid; fees1Paid = b.fees1Paid };
      case null null;
    };
    ?{ id; owner = pr.owner; pool = pr.pool; lower = q.lower; upper = q.upper; liquidity = q.liquidity; owed0 = q.owed0; owed1 = q.owed1; earned0; earned1; locked = pr.locked; basis }
  };
  public query func getPosition(id : Nat) : async ?PositionView {
    if (not B.id(id)) return null;
    positionView(id)
  };
  /// An owner's positions in id order, starting after `after`, at most `take` of them and never more than 100.
  public query func myPositions(owner : Principal, after : ?Nat, take : Nat) : async [PositionView] {
    if (not B.optId(after) or not B.amount(take)) return [];
    let ?s = Map.get(ownerPositions, Principal.compare, owner) else return [];
    let n = Nat.min(take, MY_POSITIONS_PAGE);
    let out = List.empty<PositionView>();
    let from = switch after { case (?a) a + 1; case null 0 };
    label page for (id in Set.valuesFrom(s, Nat.compare, from)) {
      if (List.size(out) >= n) break page;
      switch (positionView(id)) { case (?v) List.add(out, v); case null {} };
    };
    List.toArray(out)
  };
  let MY_POSITIONS_PAGE = 100;
  /// A pool's swap volume over the last 24 hours (the current hour and the 23 before it) and its owners' fees over
  /// the last 30 days (today and the 29 days before it), in token units; `since` is the first hour recorded.
  public type ActivityView = { in0_24h : Nat; in1_24h : Nat; lpFee0_30d : Nat; lpFee1_30d : Nat; since : Nat64 };
  public query func poolActivity(pid : Nat) : async ?ActivityView {
    if (not B.id(pid)) return null;
    let ?g = Map.get(activity, Nat.compare, pid) else return null;
    let t = now();
    let h = t / HOUR_NS; let d = t / DAY_NS;
    var in0 = 0; var in1 = 0; var f0 = 0; var f1 = 0;
    for (b in g.hours.values()) { if (b.start >= (if (h >= 23) (h - 23) * HOUR_NS else (0 : Nat64)) and b.start <= h * HOUR_NS and b.start > 0) { in0 += b.in0; in1 += b.in1 } };
    for (b in g.days.values()) { if (b.start >= (if (d >= 29) (d - 29) * DAY_NS else (0 : Nat64)) and b.start <= d * DAY_NS and b.start > 0) { f0 += b.lpFee0; f1 += b.lpFee1 } };
    ?{ in0_24h = in0; in1_24h = in1; lpFee0_30d = f0; lpFee1_30d = f1; since = g.since }
  };

  public type Quote = { out : Nat; hops : [{ pool : Nat; amountIn : Nat; amountOut : Nat; sqrtPriceAfter : Nat; ticksCrossed : Nat; capped : Bool }]; unfilled : [(Principal, Nat)] };
  public query func quote(tokenIn : Principal, amountIn : Nat, route : [Nat], sqrtPriceLimitX96 : ?Nat) : async { #ok : Quote; #err : Text } {
    switch (B.first([(B.amount(amountIn), B.AMOUNT_MSG), (B.ids(route), B.ID_MSG), (B.optSqrtPrice(sqrtPriceLimitX96), B.PRICE_MSG)])) { case (?e) return #err(e); case null {} };
    switch (planRoute(tokenIn, amountIn, route, sqrtPriceLimitX96)) {
      case (#err e) #err e;
      case (#ok((hops, out, left))) {
        #ok({ out; unfilled = left; hops = Array.map<Hop, { pool : Nat; amountIn : Nat; amountOut : Nat; sqrtPriceAfter : Nat; ticksCrossed : Nat; capped : Bool }>(hops, func(h) {
          { pool = h.rec.pool.id; amountIn = P.planIn(h.plan); amountOut = P.planOut(h.plan); sqrtPriceAfter = h.plan.sqrtPriceX96; ticksCrossed = h.plan.crosses.size(); capped = h.plan.capped }
        }) })
      };
    }
  };

  /// The exchange's books per token: pool reserves, escrow, owed. Their sum must equal the ledger balance.
  public type Book = { token : Principal; reserves : Nat; escrow : Nat; owed : Nat; total : Nat; inFlight : Nat };
  public query func books() : async [Book] {
    let out = List.empty<Book>();
    for ((tk, t) in Map.entries(tokens)) {
      var res = 0;
      for (x in Map.values(pools)) { if (x.token0 == tk) res += x.pool.reserve0; if (x.token1 == tk) res += x.pool.reserve1 };
      for (l in Map.values(launches)) { res += curveHolds(l, tk) };
      res += get(daoBook, tk);
      let e = get(escrow, tk); let o = get(owed, tk);
      List.add(out, { token = tk; reserves = res; escrow = e; owed = o; total = res + e + o; inFlight = t.inFlight });
    };
    List.toArray(out)
  };

  /// Pool audits: positions at the current price + fees owed + DAO fees fit in reserves; fees credited <= fees paid.
  public query func audits() : async [(Nat, Bool)] {
    Iter.toArray(Iter.map<PoolRec, (Nat, Bool)>(Map.values(pools), func(x) { (x.pool.id, P.audit(x.pool).ok) }))
  };

  /// Canonical text of the engine state and the books (not the journal): equal text = equal state.
  /// Pools and positions are listed in creation order without their ids, and zero book entries are
  /// left out, so two histories that differ only by refused requests (which use up ids) compare equal.
  /// After "|pools-reads|" come the Pools page's reads. The owner index and the basis
  /// there name positions by id, so a comparison across such histories maps those ids by their order.
  public query func stateText() : async Text {
    var s = "";
    for (x in Map.values(pools)) {
      let p = x.pool;
      s #= debug_show ((x.token0, x.token1, p.fee, p.sqrtPriceX96, p.tick, p.liquidity, p.fg0, p.fg1, p.dao0, p.dao1, p.reserve0, p.reserve1, p.lpFeesPaid0, p.lpFeesPaid1));
      for ((t, i) in Map.entries(p.ticks)) s #= debug_show ((t, i.gross, i.net, i.out0, i.out1));
      for (q in Map.values(p.positions)) s #= debug_show ((q.lower, q.upper, q.liquidity, q.in0, q.in1, q.owed0, q.owed1));
    };
    for ((t, v) in Map.entries(escrow)) { if (v > 0) s #= debug_show (("escrow", t, v)) };
    for ((t, v) in Map.entries(owed)) { if (v > 0) s #= debug_show (("owed", t, v)) };
    for ((t, v) in Map.entries(daoBook)) { if (v > 0) s #= debug_show (("dao", t, v)) };
    for (l in Map.values(launches)) s #= debug_show (("curve", l.curve.q, l.curve.t, l.curve.sold, l.openingNet, launchStage(l.stage), pricedOut(l), Map.get(sidePositions, Nat.compare, l.id)));
    s #= "|pools-reads|";
    for ((o, ids) in Map.entries(ownerPositions)) s #= debug_show (("owner", o, Iter.toArray(Set.values(ids))));
    for ((id, b) in Map.entries(positionBasis)) s #= debug_show (("basis", id, b.put0, b.put1, b.back0, b.back1, b.fees0Paid, b.fees1Paid));
    for ((id, g) in Map.entries(activity)) {
      s #= debug_show (("activity", id, g.since));
      for (b in g.hours.values()) { if (b.start > 0) s #= debug_show (("h", b.start, b.in0, b.in1, b.lpFee0, b.lpFee1)) };
      for (b in g.days.values()) { if (b.start > 0) s #= debug_show (("d", b.start, b.in0, b.in1, b.lpFee0, b.lpFee1)) };
    };
    s
  };

  public query func meters() : async { entry : Nat64; commit : Nat64; clear : Nat64; clearMax : Nat64; entryMax : Nat64; commitMax : Nat64; lastClear : Nat64;
                                         clears : Nat; clearSkips : Nat; passesMax : Nat } {
    { entry = meterEntry; commit = meterCommit; clear = meterClear; clearMax = meterClearMax; entryMax = meterEntryMax; commitMax = meterCommitMax; lastClear = meterLastClear;
      clears = meterClears; clearSkips = meterClearSkips; passesMax = meterPassesMax }
  };

  /// Initialized ticks of a pool with their net liquidity (the second implementations replay swaps from these).
  public query func poolTicks(pid : Nat) : async [(Int, Int)] {
    if (not B.id(pid)) return [];
    let ?x = Map.get(pools, Nat.compare, pid) else return [];
    Iter.toArray(Iter.map<(Int, P.TickInfo), (Int, Int)>(Map.entries(x.pool.ticks), func((t, i)) { (t, i.net) }))
  };

  /// Open pulls and legs, and of them those whose block search is under way (past their dedupe window and not yet
  /// settled from the ledger's blocks). An item counts from the first sweep that searches for it.
  public query func openWork() : async { pulls : Nat; legs : Nat; searching : Nat } {
    var n = 0;
    for ((id, s) in Map.entries(searches)) { if (searchLive(id, s)) n += 1 };
    { pulls = Map.size(openPulls); legs = Map.size(openLegs); searching = n }
  };
  public query func getSettings() : async S.Settings { settings };
  public query func isPaused() : async Bool { paused };
  public query func tokenState(t : Principal) : async ?{ fee : Nat; breaker : Bool; reason : Text; delisted : Bool; inFlight : Nat } {
    switch (Map.get(tokens, Principal.compare, t)) { case (?i) ?{ fee = i.fee; breaker = i.breaker; reason = i.breakerReason; delisted = i.delisted; inFlight = i.inFlight }; case null null }
  };

  // ── After an upgrade ───────────────────────────────────────────────────────────────
  // Runs on install and on every upgrade. A ledger call that was in flight when the canister was
  // upgraded never returns to this code, so its attempt is marked unknown: the sweeper repeats it with
  // identical arguments (the ledger refuses a real repeat as a duplicate) and checks the block.
  func recover() : Bool {
    for (p in Map.values(pulls)) { if (p.state == #sending) p.state := #unknown };
    for (g in Map.values(legs)) { if (g.state == #sending) g.state := #unknown };
    for (t in Map.values(tokens)) t.inFlight := 0;
    for (r in Map.values(rows)) r.busyUntil := 0;
    for (l in Map.values(launches)) l.busyUntil := 0;
    sweepingUntil := 0;
    true
  };
  transient let _recovered = recover();

  // ── Timers ──
  /// Re-armed on every install and upgrade (timers do not survive an upgrade).
  transient let _sweeper = Timer.recurringTimer<system>(#seconds 5, sweep);
  transient let _rounds = Timer.recurringTimer<system>(#seconds 1, roundTimer);

  // ── Ingress gate ────────────────────────────────────────────────────────────────────────
  // A query method is not served as an ingress update (it would run replicated, paid by the exchange).
  // Arguments are bounded before anything decodes them: 4,096 bytes, a module piece 1,000,256;
  // governance is not bounded here (its doors check their own arguments). Inter-canister calls do
  // not pass this gate; every door still checks its own inputs.
  system func inspect({ caller : Principal; arg : Blob; msg : {
    #activateSettings : () -> ();
    #clearOne : () -> Nat;
    #settleOne : () -> Nat;
    #stopped : () -> ();
    #getPendingSettings : () -> ();
    #swap : () -> SwapArgs;
    #bestRoute : () -> (Principal, Nat, Principal);
    #routeCandidates : () -> (Principal, Principal);
    #cancelOrder : () -> Nat;
    #clearRounds : () -> ();
    #getNextRound : () -> Nat;
    #getRound : () -> Nat;
    #addLiquidity : () -> AddArgs;
    #launch : () -> LaunchArgs;
    #launchBuy : () -> LaunchBuyArgs;
    #launchSell : () -> LaunchSellArgs;
    #collectLaunchFees : () -> Nat;
    #getLaunch : () -> Nat;
    #listLaunches : () -> ();
    #launchQuoteBuy : () -> (Nat, Nat);
    #launchQuoteSell : () -> (Nat, Nat);
    #launchQuoteOpening : () -> (Nat, Nat);
    #daoBookView : () -> ();
    #getLaunchWasmHash : () -> ();
    #validate_dao_settings : () -> S.Change;
    #dao_settings : () -> S.Change;
    #validate_dao_fee_settings : () -> S.Change;
    #dao_fee_settings : () -> S.Change;
    #validate_dao_list_token : () -> ListArg;
    #dao_list_token : () -> ListArg;
    #validate_dao_pause : () -> Bool;
    #dao_pause : () -> Bool;
    #validate_dao_breaker : () -> BreakerArg;
    #dao_breaker : () -> BreakerArg;
    #validate_dao_launch_wasm : () -> WasmArg;
    #dao_launch_wasm : () -> WasmArg;
    #uploadLaunchWasm : () -> Blob;
    #launchWasmUpload : () -> ();
    #validate_dao_pay : () -> PayArg;
    #dao_pay : () -> PayArg;
    #forwardDaoFees : () -> ();
    #daoFees : () -> ();
    #listTokens : () -> ();
    #removeLiquidity : () -> (Nat, ?Nat, ?Account);
    #collectFees : () -> (Nat, ?Account);
    #takeClaim : () -> (Nat, ?Account);
    #mergeClaims : () -> (Principal, ?Account);
    #runSweep : () -> ();
    #getPulls : () -> Nat;
    #rowCount : () -> ();
    #getRow : () -> Nat;
    #getJournal : () -> ();
    #getCarry : () -> Nat;
    #myClaims : () -> Principal;
    #getPool : () -> Nat;
    #listPools : () -> ();
    #poolFor : () -> (Principal, Principal, Nat);
    #getPosition : () -> Nat;
    #myPositions : () -> (Principal, ?Nat, Nat);
    #poolActivity : () -> Nat;
    #quote : () -> (Principal, Nat, [Nat], ?Nat);
    #books : () -> ();
    #audits : () -> ();
    #stateText : () -> ();
    #meters : () -> ();
    #poolTicks : () -> Nat;
    #openWork : () -> ();
    #getSettings : () -> ();
    #isPaused : () -> ();
    #tokenState : () -> Principal;
    #listPoolsPage : () -> (Nat, Nat);
    #listLaunchesPage : () -> (Nat, Nat);
    #listTokensPage : () -> (Nat, Nat);
    #booksPage : () -> (Nat, Nat);
    #myClaimsPage : () -> (Principal, Nat, Nat);
    #poolTicksPage : () -> (Nat, Nat, Nat)
  } }) : Bool {
    switch msg {
      case (#clearOne _ or #settleOne _ or #stopped _ or #getJournal _ or #getPendingSettings _ or #bestRoute _ or #routeCandidates _ or #getNextRound _ or #getRound _ or #getLaunch _ or #listLaunches _ or #launchQuoteBuy _ or #launchQuoteSell _ or #launchQuoteOpening _ or #daoBookView _ or #getLaunchWasmHash _ or #launchWasmUpload _ or #daoFees _ or #listTokens _ or #getPulls _ or #rowCount _ or #getRow _ or #getCarry _ or #myClaims _ or #getPool _ or #listPools _ or #poolFor _ or #getPosition _ or #myPositions _ or #poolActivity _ or #quote _ or #books _ or #audits _ or #stateText _ or #meters _ or #poolTicks _ or #openWork _ or #getSettings _ or #isPaused _ or #tokenState _ or #listPoolsPage _ or #listLaunchesPage _ or #listTokensPage _ or #booksPage _ or #myClaimsPage _ or #poolTicksPage _) false;
      case (#uploadLaunchWasm _) arg.size() <= 1_000_256;
      case _ { isGov(caller) or arg.size() <= 4_096 };
    }
  };
}
