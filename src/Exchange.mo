/// Exchange.mo: the Menese exchange canister.
///
/// One canister holds every pool, the journal and the two books:
///   - each pool's reserves (src/engine/Pool.mo), and
///   - what is owed to people (payout legs not yet delivered, including visible claims),
///   - plus escrow: tokens pulled in for a request that has not committed yet, and the output a carried order's
///     rounds have given it, held until the order ends and then paid in one leg.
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
import Cycles "mo:core/Cycles";
import Prim "mo:⛔";

import P "engine/Pool";
import TM "math/TickMath";
import SP "math/SqrtPriceMath";
import U "math/U256";
import L "Ledger";
import I "IcpBlocks";
import S "Settings";
import RC "Refuse";
import RF "ReadFees";
import R "engine/Round";
import C "engine/Curve";
import B "engine/Bounds";
import SO "engine/Standing";
import Sha256 "mo:sha2/Sha256";
import H "History";
import HA "HistoryArchive";
import Migration "Migration";

(with migration = Migration.migrate)
persistent actor class Exchange(init : { governance : Principal; paused : ?Bool; ledgerModules : ?[S.LedgerModule]; cyclesReserve : ?Nat; poolOpen : ?S.PoolOpen; rounds : ?S.Rounds }) = self {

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
    id : Nat;
    row : Nat;
    token : Principal;
    from : Account;
    amount : Nat;
    created : Nat64;
    var state : PullState;
    var attempts : Nat;
    var definitive : ?Text;
    var doubt : Bool; // an attempt timed out: the ledger may still apply it
  };

  /// #paid: the ledger block that paid it. #settled: paid as the balance reconciliation found, the
  /// journal row that recorded the reading; no block was found for it.
  public type LegState = Migration.LegState;
  public type Leg = {
    id : Nat;
    row : Nat;
    token : Principal;
    owner : Principal;
    amount : Nat;
    var to : Account;
    var created : Nat64;
    var fee : Nat;
    var state : LegState;
    var attempts : Nat;
    var definitive : ?Text;
    why : Text;
    var doubt : Bool; // an attempt with the current arguments timed out: the ledger may still apply it
  };

  public type SwapReq = {
    tokenIn : Principal;
    amountIn : Nat;
    route : [Nat];
    tokenOut : Principal;
    minOut : Nat;
    sqrtPriceLimitX96 : ?Nat;
    deadline : Nat64;
    to : Account;
  };
  public type AddReq = {
    pool : ?Nat;
    open : ?{ token0 : Principal; token1 : Principal; fee : Nat; sqrtPriceX96 : Nat };
    lower : Int;
    upper : Int;
    amount0 : Nat;
    amount1 : Nat;
    minLiquidity : Nat;
    deadline : Nat64;
  };
  public type LaunchBuyReq = { launch : Nat; amountIn : Nat; minOut : Nat; deadline : Nat64; to : Account };
  public type LaunchSellReq = { launch : Nat; amount : Nat; minOut : Nat; deadline : Nat64; to : Account };
  public type RowKind = {
    #swap : SwapReq;
    #add : AddReq;
    #exit : { position : Nat; what : Text };
    #launchFee : Nat;
    #launchBuy : LaunchBuyReq;
    #launchSell : LaunchSellReq;
  };
  public type Stage = { #pulling; #inRound : Nat; #inOpening : Nat; #committed; #refused : Text; #done };
  public type Row = {
    id : Nat;
    caller : Principal;
    created : Nat64;
    kind : RowKind;
    var stage : Stage;
    var pulls : [Nat];
    var legs : [Nat];
    var busyUntil : Nat64;
    var result : Text;
  };

  public type PositionRec = { owner : Principal; pool : Nat; locked : Bool };

  /// A pool's open batch round: the price when it opened (for the instant-lane cap), when it clears,
  /// and its orders (row ids, in arrival order).
  public type RoundRec = { pool : Nat; openSqrt : Nat; dueAt : Nat64; orders : List.List<Nat> };

  // ── State ──────────────────────────────────────────────────────────────────────────

  var settings : S.Settings = S.defaults();
  var paused = switch (init.paused) {
    case (?p) p;
    case null false;
  };
  /// The ledger modules known to refuse a repeated transfer: the defaults, and those the install
  /// argument adds. Governance changes the list through dao_fee_settings.
  var ledgerModules : [S.LedgerModule] = do {
    let l = Array.concat(S.ledgerModulesDefault(), switch (init.ledgerModules) {
      case (?x) x;
      case null [];
    });
    switch (S.modulesCheck(l)) {
      case (?e) Runtime.trap(e);
      case null {}
    };
    l;
  };
  var pendingModules : ?[S.LedgerModule] = null;
  /// Opening a pool: the fee and the least value (S.PoolOpen). The install argument's values, or the defaults; set
  /// once, at the install or the upgrade that adds them, and changed by governance through dao_fee_settings.
  var poolOpenSet : S.PoolOpen = do {
    let v = switch (init.poolOpen) {
      case (?x) x;
      case null S.poolOpenDefaults();
    };
    switch (S.poolOpenCheck(v)) {
      case (?e) Runtime.trap(e);
      case null {}
    };
    v;
  };
  var pendingPoolOpen : ?S.PoolOpen = null;
  /// Large orders and their rounds (S.Rounds): the install argument's values, or the defaults; set once, at the
  /// install or the upgrade that adds them, and changed by governance through dao_settings, after the settings delay.
  var roundsSet : S.Rounds = do {
    let v = switch (init.rounds) {
      case (?x) x;
      case null S.roundsDefaults();
    };
    switch (S.roundsCheck(v)) {
      case (?e) Runtime.trap(e);
      case null {}
    };
    v;
  };
  var pendingRounds : ?S.Rounds = null;
  /// The pool fee an opening row pulled: row -> (token, amount), until the add commits or is refused.
  let openFees = Map.empty<Nat, (Principal, Nat)>();
  var nextId : Nat = 1;
  /// The upgrade guard: preupgrade marks the heap; postupgrade refuses an unmarked one.
  var markedForUpgrade : Bool = false;
  var guardArmed : Bool = false;
  let tokens = Map.empty<Principal, TokenInfo>();
  let pools = Map.empty<Nat, PoolRec>();
  let pairs = Map.empty<Text, Nat>();
  let positions = Map.empty<Nat, PositionRec>();
  /// Owner locks: position -> the second it unlocks, or null for a lock with no end. A lock can
  /// only be extended; nobody can shorten or remove one. The position's fees stay collectable.
  let ownerLocks = Map.empty<Nat, ?Nat64>();
  // No longer used: the count is the size of the owner's set in ownerPositions, which empties this map at the
  // upgrade that adds it (the field stays declared; dropping it needs a migration function).
  let positionCount = Map.empty<Principal, Nat>();
  /// The position ids of each owner. Built from `positions` once, at the upgrade that adds this
  /// field; kept at the add commit, at graduation and at the remove that drops a position.
  let ownerPositions : Map.Map<Principal, Set.Set<Nat>> = do {
    let m = Map.empty<Principal, Set.Set<Nat>>();
    for ((id, pr) in Map.entries(positions)) {
      let s = switch (Map.get(m, Principal.compare, pr.owner)) {
        case (?s) s;
        case null { let s = Set.empty<Nat>(); Map.add(m, Principal.compare, pr.owner, s); s };
      };
      Set.add(s, Nat.compare, id);
    };
    Map.clear(positionCount);
    m;
  };
  /// What a position took in and gave back, in token units: put = what its mint used, back =
  /// principal returned by burns, feesPaid = what collects and removes paid, less principal. Positions made before
  /// the upgrade that adds this field have no entry.
  type Basis = {
    var put0 : Nat;
    var put1 : Nat;
    var back0 : Nat;
    var back1 : Nat;
    var fees0Paid : Nat;
    var fees1Paid : Nat;
  };
  let positionBasis = Map.empty<Nat, Basis>();
  /// Per pool, what its swap steps took in and the fees they credited to its owners, in 24 hourly and 30 daily
  /// buckets. `since` is the start of the first hour recorded.
  type Bucket = { var start : Nat64; var in0 : Nat; var in1 : Nat; var lpFee0 : Nat; var lpFee1 : Nat };
  type Rings = { hours : [Bucket]; days : [Bucket]; since : Nat64 };
  let HOUR_NS : Nat64 = 3_600_000_000_000;
  let DAY_NS : Nat64 = 86_400_000_000_000;
  func newRings(t : Nat64) : Rings {
    func b(_ : Nat) : Bucket { { var start = 0; var in0 = 0; var in1 = 0; var lpFee0 = 0; var lpFee1 = 0 } };
    { hours = Array.tabulate<Bucket>(24, b); days = Array.tabulate<Bucket>(30, b); since = (t / HOUR_NS) * HOUR_NS };
  };
  let activity : Map.Map<Nat, Rings> = do {
    let m = Map.empty<Nat, Rings>();
    let t = Nat64.fromIntWrap(Time.now());
    for (id in Map.keys(pools)) Map.add(m, Nat.compare, id, newRings(t));
    m;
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
  /// Per carried order: the output its rounds have given it and that is not paid yet. It is held in escrow on the
  /// order's output token and leaves in one "swap output" leg when the order fills or its rest comes back.
  let heldOut = Map.empty<Nat, Nat>();
  /// Orders in an open round cancelled by their owner (arrival priority): each takes its fill at that round's
  /// clear, and its rest comes back whole right after.
  let cancelsAtClear = Set.empty<Nat>();
  func heldOf(id : Nat) : Nat { switch (Map.get(heldOut, Nat.compare, id)) {
    case (?v) v;
    case null 0;
  } };
  /// The order's held output and `more` (the output of the round it ends in), out of escrow and paid in one leg.
  func payOut(r : Row, q : SwapReq, more : Nat) {
    let held = switch (Map.take(heldOut, Nat.compare, r.id)) {
      case (?v) v;
      case null 0;
    };
    if (held > 0) subFrom(escrow, q.tokenOut, held);
    addLeg(r, q.tokenOut, r.caller, q.to, held + more, "swap output");
  };
  /// The input an order takes into its next round: what is left of it after earlier fills, or all of it.
  func grossOf(r : Row, q : SwapReq) : Nat {
    switch (Map.get(carries, Nat.compare, r.id)) {
      case (?c) c.left;
      case null q.amountIn;
    };
  };
  func carryText(c : Carry) : Text {
    "filled in " # Nat.toText(c.rounds) # " round" # (if (c.rounds == 1) "" else "s") # ", out " # Nat.toText(c.out);
  };
  /// Per open round: its orders' net input per side, and each way the round has had since it opened.
  public type RoundFlow = { var n0 : Nat; var n1 : Nat; var way0 : Bool; var way1 : Bool };
  let flows = Map.empty<Nat, RoundFlow>();

  // Launches.
  public type LaunchStage = {
    #paying;
    #creating;
    #installing : Principal;
    #verifying : Principal;
    #handing : Principal;
    #opening;
    #live;
    #graduated;
    #failed : Text;
  };
  public type LaunchRec = {
    id : Nat;
    creator : Principal;
    name : Text;
    symbol : Text;
    tokenFee : Nat;
    quote : Principal;
    curve : C.Curve;
    var stage : LaunchStage;
    var ledger : ?Principal;
    var openingEnds : Nat64;
    opening : List.List<Nat>;
    var openingNet : Nat;
    var creatorNet : Nat;
    var pool : ?Nat;
    var position : ?Nat;
    created : Nat64;
    var busyUntil : Nat64;
    var attempts : Nat;
    openingCapNet : Nat;
    creatorCapNet : Nat;
    feeRow : Nat;
    feePaid : Nat;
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
  func pricedOut(l : LaunchRec) : Nat {
    switch (Map.get(openingPricedOut, Nat.compare, l.id)) {
      case (?n) n;
      case null 0;
    };
  };
  let daoBook = Map.empty<Principal, Nat>(); // the DAO's funds outside pools: launch fees, curve fees, its share of launch-pool fees
  /// Launcher shares: a registered launcher that opens a pool may name an account that takes a
  /// share of the DAO's part of that pool's fees. The share is fixed at the opening (nobody can raise it afterwards), comes
  /// out of the DAO's part only, and is moved into shareBook where collectPoolDao moves the rest into daoBook.
  public type Share = { to : Account; bps : Nat };
  let launchers = Map.empty<Principal, Nat>(); // launcher -> its largest share, in basis points of the DAO's part
  let poolShare = Map.empty<Nat, Share>(); // pool -> its share
  let shareBook = Map.empty<Text, (Account, Principal, Nat)>(); // shareKey -> (account, token, amount owed)
  let shareTotal = Map.empty<Principal, Nat>(); // token -> the sum of shareBook in that token (the books count it)
  let openShares = Map.empty<Nat, Share>(); // row -> the share its opening asks for, until the add commits or refunds
  // The share accounts' own entries, by the account's owner, so that a share account's reads and its collect touch
  // only its own pools and book entries, never every pool: the pools whose share it is named for, and its shareBook keys.
  let sharePoolsByOwner = Map.empty<Principal, Set.Set<Nat>>();
  let shareKeysByOwner = Map.empty<Principal, Set.Set<Text>>();
  /// The cap on every launcher's share, in basis points of the DAO's part. A money setting, held outside Settings.
  var maxLauncherShareBps : Nat = S.MAX_LAUNCHER_SHARE_BPS_DEFAULT;
  /// Listing by launchers: a launcher the DAO registered with canList may list a token the exchange has never listed
  /// (launcherListToken). The launchers that may list, who listed each token, and when each launcher's listings of the last 24
  /// hours were made.
  let launcherCanList = Set.empty<Principal>();
  let listedBy = Map.empty<Principal, Principal>(); // token -> the launcher that listed it
  let launchListings = Map.empty<Principal, [Nat64]>(); // launcher -> the times of its listings in the last 24 hours
  /// The listings each launcher may make in any 24 hours. A money setting, held outside Settings.
  var maxLaunchListingsPerDay : Nat = S.MAX_LAUNCH_LISTINGS_PER_DAY_DEFAULT;
  /// Reservations of a new token's first pools: while one holds (until a second), only its holder opens a pool that
  /// contains the token, at any fee level and against any other token. A launcher's listing reserves the token for the
  /// launcher; a DAO listing may name a holder. A reservation is only ever shortened (releaseReservation by its holder,
  /// or a DAO listing that names an earlier end). Joining a pool that exists is never refused, and exits are untouched.
  public type Reservation = { holder : Principal; until : Nat64 };
  let reservations = Map.empty<Principal, Reservation>(); // token -> its reservation
  /// The longest reservation, in seconds. A money setting, held outside Settings.
  var maxReserveSec : Nat = S.MAX_RESERVE_SEC_DEFAULT;

  // ── Upgrades: a notice first ──
  /// The upgrade announced by the DAO: the module's SHA-256, the second from which it may be installed, and why.
  /// preupgrade refuses an upgrade unless a notice exists and its window is open; postupgrade clears it, so every
  /// upgrade needs its own notice. Two doors set it: dao_announce_upgrade (function 1210; opens after
  /// upgradeNoticeSec) and dao_open_upgrade_now (function 1211, critical; opens at once).
  public type UpgradeNotice = { moduleHash : Blob; opensAt : Nat64; reason : Text; announcedAt : Nat64; now : Bool };
  var upgradeNotice : ?UpgradeNotice = null;
  /// Seconds between an announcement and the opening of its window. A money setting, held outside Settings.
  var upgradeNoticeSec : Nat = S.UPGRADE_NOTICE_SEC_DEFAULT;

  // ── Kept price history: stable-memory Regions, not heap ──
  /// One row per swap step that moved a pool, and per cleared round (src/History.mo); no caller in any row.
  let swapLog : H.Log = H.newLog(0);
  /// Hourly and daily candles, written when a bucket closes; the buckets still open are in openCandles.
  let candleLog : H.Log = H.newLog(0);
  let openCandles = Map.empty<Nat, H.Open>();
  /// The outcome of every compacted row, by row id (getRow after compaction).
  let outcomeLog : Region = Prim.regionNew();
  public type HistoryArchiveRec = { canister : Principal; first : Nat; var top : Nat };
  /// The archives the oldest swap rows moved to, in order: each holds rows first .. top.
  let historyArchives = List.empty<HistoryArchiveRec>();
  var historyArchiveBytes : Nat = S.HISTORY_ARCHIVE_BYTES_DEFAULT;
  var pendingHistoryArchiveBytes : ?Nat = null;
  var historyMoving = false;
  var historyCandleCursor = 0;
  var historyCreates = 0;
  var historyMoves = 0;
  var historyFails = 0;
  var historyLastError = "";
  var pendingMaxLauncherShareBps : ?Nat = null;
  var pendingMaxLaunchListingsPerDay : ?Nat = null;
  var pendingMaxReserveSec : ?Nat = null;
  var pendingUpgradeNoticeSec : ?Nat = null;
  var launchWasm : ?Blob = null;
  var launchWasmHash : ?Blob = null;
  var pendingSettings : ?{ settings : S.Settings; at : Nat64 } = null;
  // Journal retention: the setting and its pending value (effective with the pending settings), the chain of
  // compacted rows, the compacted ids by batch (for getRow), the rows passed by the scan before they were
  // finished, and the scan position.
  var retentionSec : Nat = S.RETENTION_DEFAULT;
  var pendingRetentionSec : ?Nat = null;
  // The route search's plan count (a trading setting) and its pending value, effective with the pending settings.
  var routePlans : Nat = S.ROUTE_PLANS_DEFAULT;
  var pendingRoutePlans : ?Nat = null;
  /// The cycles floor: no launch takes the balance under launchCycles + cyclesReserve.
  var cyclesReserve : Nat = switch (init.cyclesReserve) {
    case (?v) { switch (S.cyclesReserveCheck(v)) { case (?e) Runtime.trap(e); case null v } };
    case null S.CYCLES_RESERVE_DEFAULT;
  };
  var pendingCyclesReserve : ?Nat = null;
  /// The standing check's work budget, and the pool its next check starts from.
  var standingCheckBudget : Nat = S.STANDING_CHECK_BUDGET_DEFAULT;
  var pendingStandingCheckBudget : ?Nat = null;
  /// The exchange's SNS root: when set, the default launchController. A money setting.
  var snsRoot : ?Principal = null;
  var pendingSnsRoot : ??Principal = null;
  /// Per launch: the principal its ledger was handed to, and whether that principal was snsRoot then.
  let launchHanded = Map.empty<Nat, (Principal, Bool)>();
  /// Per launch handed to a root: listed among that root's registered dapps, the ledger's cycles, and when root was read.
  let launchRootRead = Map.empty<Nat, { registered : Bool; cycles : ?Nat; at : Nat64 }>();
  var rootReadNext : Nat64 = 0;
  let ROOT_READ_NS : Nat64 = 600_000_000_000;
  var standingPoolCursor : Nat = 0;
  var meterStandingUnitMax : Nat64 = 0;
  var cyclesSpentByLaunches : Nat = 0;
  var cyclesLowSince : ?Nat64 = null;
  /// Launches waiting at a build step, with the reason their view shows.
  let launchWaiting = Map.empty<Nat, Text>();
  /// Launches whose build is running: a second buildLaunch on the same launch returns at once.
  /// Transient on purpose: a stop waits for every outstanding management call, so no build runs across an upgrade.
  transient let launchBuilding = Set.empty<Nat>();
  /// The create_canister record per launch, written ahead: calls sent (counted before the call, so the count is
  /// committed with it), answers seen (ok or refused, counted in the continuation), and the canister the answer made.
  let launchCreatesSent = Map.empty<Nat, Nat>();
  let launchCreatesAnswered = Map.empty<Nat, Nat>();
  let launchCreated = Map.empty<Nat, Principal>();
  func launchCount(m : Map.Map<Nat, Nat>, id : Nat) : Nat { switch (Map.get(m, Nat.compare, id)) { case (?n) n; case null 0 } };
  func launchCountUp(m : Map.Map<Nat, Nat>, id : Nat) { Map.add(m, Nat.compare, id, launchCount(m, id) + 1) };
  /// create_canister calls of launch l whose answer was never seen: each may have left a canister, with its
  /// launchCycles, that the exchange controls and does not use. The IC has no call that lists a controller's
  /// canisters, so the count is shown in the launch's view for the DAO to look up and reclaim.
  func launchCreatesLost(l : LaunchRec) : Nat {
    let sent = launchCount(launchCreatesSent, l.id);
    let seen = launchCount(launchCreatesAnswered, l.id);
    let open = switch (l.stage) {
      case (#creating) if (Set.contains(launchBuilding, Nat.compare, l.id)) 1 else 0;
      case _ 0;
    };
    if (sent > seen + open) sent - seen - open else 0;
  };
  var compactedCount : Nat = 0;
  var compactedChain : Blob = "\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00\00";
  public type CompactedBatch = { lo : Nat; hi : Nat; first : Nat; ids : [Nat] };
  /// Batches written by builds before the segment index. The postupgrade moves them into the index and empties it.
  let compactedBatches = List.empty<CompactedBatch>();
  /// A run of compacted rows whose ids ascend and whose chain positions are consecutive: the row ids[k] has chain
  /// position first + k. Segments are keyed by lo and do not overlap.
  public type CompactedSegment = { lo : Nat; var hi : Nat; first : Nat; ids : List.List<Nat> };
  let compactedSegments = Map.empty<Nat, CompactedSegment>();
  /// Rows compacted after a row with a higher id (rows held past the scan), by id, with their chain positions.
  let compactedLate = Map.empty<Nat, Nat>();

  /// Records a compacted row with chain position pos. It extends the last segment when its id is above that
  /// segment's ids and its position follows the segment's last; a lower id goes to compactedLate; otherwise it
  /// starts a new segment.
  func addCompacted(id : Nat, pos : Nat) {
    switch (Map.maxEntry(compactedSegments)) {
      case (?(_, g)) {
        if (id <= g.hi) {
          Map.add(compactedLate, Nat.compare, id, pos);
          return;
        };
        if (pos == g.first + List.size(g.ids)) {
          List.add(g.ids, id);
          g.hi := id;
          return;
        };
      };
      case null {};
    };
    let ids = List.empty<Nat>();
    List.add(ids, id);
    Map.add(compactedSegments, Nat.compare, id, { lo = id; var hi = id; first = pos; ids });
  };

  /// Moves the batches of an earlier build into the segment index, in chain order, once, on the upgrade that
  /// brings the index.
  /// Refuses an upgrade without an open notice: a trap here aborts install_code and leaves this module and its state
  /// as they were. The check reads two stable fields and the time, with no await and no allocation, so a notice
  /// always makes it pass. Then marks the heap as carried over by this module's own upgrade.
  system func preupgrade() {
    switch (upgradeNotice) {
      case null Runtime.trap("upgrade refused: no upgrade was announced (dao_announce_upgrade, then upgradeNoticeSec)");
      case (?n) { if (secNow() < n.opensAt) Runtime.trap("upgrade refused: the announced upgrade may be installed from second " # Nat64.toText(n.opensAt)) };
    };
    markedForUpgrade := true;
  };

  system func postupgrade() {
    // An upgrade with skip_pre_upgrade starts from a reset heap: every field at its initial value. It is refused here,
    // and the trap fails install_code, so the running module and its state stay as they were. A heap that arrives
    // unmarked is accepted once, from a module without this guard, only while it holds rows (a reset heap holds none).
    if (not markedForUpgrade and (guardArmed or nextId == 1)) {
      Runtime.trap("upgrade refused: the heap was not carried over by preupgrade (an upgrade with skip_pre_upgrade resets the exchange's state)");
    };
    guardArmed := true;
    markedForUpgrade := false;
    // Every upgrade needs its own notice.
    upgradeNotice := null;
    // The install argument's cycles floor, when given, takes effect with the upgrade (as the module itself does: the
    // upgrade is governance's act); out of range, the upgrade is refused and the running module stays.
    switch (init.cyclesReserve) {
      case (?v) {
        switch (S.cyclesReserveCheck(v)) { case (?e) Runtime.trap("upgrade refused: " # e); case null {} };
        cyclesReserve := v;
        pendingCyclesReserve := null;
      };
      case null {};
    };
    // No archive call is answered across an upgrade; the next task sends the same rows again, which the archive
    // acknowledges without copying them twice.
    historyMoving := false;
    Map.clear(dustLegs);
    for ((lid, _) in Map.entries(openLegs)) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) {
          if (dustOpen(g)) {
            switch (Map.get(dustLegs, Principal.compare, g.owner)) {
              case (?l) List.add(l, lid);
              case null { let l = List.empty<Nat>(); List.add(l, lid); Map.add(dustLegs, Principal.compare, g.owner, l) };
            };
          };
        };
        case null {};
      };
    };
    for (b in List.values(compactedBatches)) {
      var k = 0;
      while (k < b.ids.size()) {
        addCompacted(b.ids[k], b.first + k);
        k += 1;
      };
    };
    List.clear(compactedBatches);
  };
  let retentionHeld = Map.empty<Nat, ()>();
  var retentionCursor : Nat = 0;
  var heldCursor : Nat = 0;
  var forgottenCount : Nat = 0; // requests that moved no money, removed whole
  // Instructions used by the last message of each kind. The load and tick-cap tests read them to check the
  // per-message bound.
  var meterEntry : Nat64 = 0;
  var meterCommit : Nat64 = 0;
  var meterClear : Nat64 = 0;
  var meterClearMax : Nat64 = 0;
  var meterEntryMax : Nat64 = 0;
  var meterCommitMax : Nat64 = 0;
  var meterLastClear : Nat64 = 0;
  // The clearing pass: clears made, re-checks that found a round no longer due, passes at once.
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

  /// The governance principal must be one that signs its own calls: not the anonymous principal
  /// (the sender of every unsigned call), not the management canister (it sends no calls of its own), not the exchange
  /// itself (every self-call would be governance). Transient, so it runs at install and at every upgrade, where the
  /// class argument is read again; its trap fails install_code and leaves a running exchange as it was.
  transient let governanceChecked : Bool = do {
    let g = init.governance;
    if (Principal.isAnonymous(g)) Runtime.trap("governance may not be the anonymous principal");
    if (g == Principal.fromText("aaaaa-aa")) Runtime.trap("governance may not be the management canister");
    if (g == Principal.fromActor(self)) Runtime.trap("governance may not be the exchange itself");
    true;
  };
  func main() : Account { { owner = self_(); subaccount = null } };
  func now() : Nat64 { Nat64.fromIntWrap(Time.now()) };
  func newId() : Nat { let i = nextId; nextId += 1; i };
  func get(m : Map.Map<Principal, Nat>, t : Principal) : Nat {
    switch (Map.get(m, Principal.compare, t)) {
      case (?v) v;
      case null 0;
    };
  };
  func addTo(m : Map.Map<Principal, Nat>, t : Principal, v : Nat) { Map.add(m, Principal.compare, t, get(m, t) + v) };
  func subFrom(m : Map.Map<Principal, Nat>, t : Principal, v : Nat) {
    let c = get(m, t);
    if (v > c) Runtime.trap("book underflow");
    Map.add(m, Principal.compare, t, c - v : Nat);
  };
  func timeoutSec() : Nat32 { Nat32.fromNat(settings.callTimeoutSec) };

  func isGov(p : Principal) : Bool { p == init.governance };
  /// Replicated reads: a read whose reply is not paged has no bound below the replicated
  /// instruction limit, so another canister may not call it; it uses the paged twin. In a query the check is false.
  /// The exchange itself, governance and the controllers are exempt.
  let UNPAGED_REPLICATED_MSG = "this read is not paged and is not served to canister calls: use its paged twin through paidRead";
  /// A heavy read answers a replicated call only for the exchange itself, governance and the
  /// controllers; another canister buys it through paidRead. In a query the check is false.
  let HEAVY_REPLICATED_MSG = "this read is sold to canister calls through paidRead, with its fee attached";
  func heavyRead(caller : Principal) {
    if (Prim.isReplicatedExecution() and caller != self_() and not isGov(caller) and not Principal.isController(caller)) {
      Runtime.trap(HEAVY_REPLICATED_MSG);
    };
  };
  public type PaidRead = {
    #bestRoute : (Principal, Nat, Principal);
    #quote : (Principal, Nat, [Nat], ?Nat);
    #stateTextPage : (Nat, ?Nat, Nat);
    #listPoolsPage : (Nat, Nat);
    #routeCandidates : (Principal, Principal);
    #launchQuoteBuy : (Nat, Nat);
    #listMyStanding : (Principal, Nat, Nat);
    #myPositions : (Principal, ?Nat, Nat);
    #booksPage : (Nat, Nat);
    #poolTicksPage : (Nat, Nat, Nat);
    #standingMeters;
    #myClaimsPage : (Principal, Nat, Nat);
  };
  public type PaidReply = {
    #bestRoute : ?{
    route : [Nat];
    out : Nat;
    shortlist : [[Nat]];
    complete : Bool;
  };
    #quote : {
    #ok : Quote;
    #err : Text;
  };
    #stateTextPage : { text : Text; next : ?Nat };
    #listPoolsPage : Page<PoolView>;
    #routeCandidates : [[Nat]];
    #launchQuoteBuy : ?C.Buy;
    #listMyStanding : Page<StandingView>;
    #myPositions : [PositionView];
    #booksPage : Page<Book>;
    #poolTicksPage : Page<(Int, Int)>;
    #standingMeters : {
    check : Nat64;
    checkMax : Nat64;
    execMax : Nat64;
    checks : Nat;
    pools : Nat;
    fired : Nat;
    popped : Nat;
    expired : Nat;
    queued : Nat;
    open : Nat;
    sendsRefused : Nat;
    lastRefusal : Text;
    budget : Nat;
    pendingBudget : ?Nat;
    unitMax : Nat64;
    backlog : { expiries : Nat; pools : Nat; timed : Nat };
  };
    #myClaimsPage : Page<LegView>;
  };
  func readFee(r : PaidRead) : Nat {
    switch r {
      case (#bestRoute _) RF.BEST_ROUTE;
      case (#quote _) RF.QUOTE;
      case (#stateTextPage _) RF.STATE_TEXT_PAGE;
      case (#listPoolsPage _) RF.LIST_POOLS_PAGE;
      case (#routeCandidates _) RF.ROUTE_CANDIDATES;
      case (#launchQuoteBuy _) RF.LAUNCH_QUOTE_BUY;
      case (#listMyStanding _) RF.LIST_MY_STANDING;
      case (#myPositions _) RF.MY_POSITIONS;
      case (#booksPage _) RF.BOOKS_PAGE;
      case (#poolTicksPage _) RF.POOL_TICKS_PAGE;
      case (#standingMeters) RF.STANDING_METERS;
      case (#myClaimsPage _) RF.MY_CLAIMS_PAGE;
    };
  };
  let PAID_READ_FEE_MSG = "paidRead needs its fee attached (docs/DESIGN.md §11)";
  /// A heavy read bought by another canister: refused before any work unless the attached cycles cover its fee from
  /// src/ReadFees.mo; then exactly the fee is accepted (the IC returns the rest) and the read runs as its query does,
  /// with the query's budgets. It writes nothing but the accepted cycles. Refused at ingress (inspect).
  public shared func paidRead(r : PaidRead) : async PaidReply {
    let fee = readFee(r);
    if (Cycles.available() < fee) throw Error.reject(PAID_READ_FEE_MSG);
    ignore Cycles.accept<system>(fee);
    switch r {
      case (#bestRoute(tokenIn, amountIn, tokenOut)) #bestRoute(bestRouteRead(tokenIn, amountIn, tokenOut));
      case (#quote(tokenIn, amountIn, route, sqrtPriceLimitX96)) #quote(quoteRead(tokenIn, amountIn, route, sqrtPriceLimitX96));
      case (#stateTextPage(section, after, take)) #stateTextPage(stateTextPageRead(section, after, take));
      case (#listPoolsPage(start, limit)) #listPoolsPage(listPoolsPageRead(start, limit));
      case (#routeCandidates(tokenIn, tokenOut)) #routeCandidates(routeCandidatesRead(tokenIn, tokenOut));
      case (#launchQuoteBuy(id, gross)) #launchQuoteBuy(launchQuoteBuyRead(id, gross));
      case (#listMyStanding(owner, start, limit)) #listMyStanding(listMyStandingRead(owner, start, limit));
      case (#myPositions(owner, after, take)) #myPositions(myPositionsRead(owner, after, take));
      case (#booksPage(start, limit)) #booksPage(booksPageRead(start, limit));
      case (#poolTicksPage(pid, start, limit)) #poolTicksPage(poolTicksPageRead(pid, start, limit));
      case (#standingMeters) #standingMeters(standingMetersRead());
      case (#myClaimsPage(owner, start, limit)) #myClaimsPage(myClaimsPageRead(owner, start, limit));
    };
  };
  /// The kept-history reads bought by another canister, with paidRead's rules: refused before
  /// any work unless the attached cycles cover the fee from src/ReadFees.mo, then exactly the fee is accepted. A
  /// door of its own: a case added to PaidReply would make every earlier caller's paidRead replies undecodable.
  public type HistoryRead = {
    #swapsPage : (Nat, ?Nat, Nat);
    #candlesPage : (Nat, H.Period, ?Nat64, Nat);
  };
  public type HistoryReply = {
    #swapsPage : SwapsPage;
    #candlesPage : [H.CandleView];
  };
  public shared func paidHistoryRead(r : HistoryRead) : async HistoryReply {
    let fee = switch r {
      case (#swapsPage _) RF.SWAPS_PAGE;
      case (#candlesPage _) RF.CANDLES_PAGE;
    };
    if (Cycles.available() < fee) throw Error.reject(PAID_READ_FEE_MSG);
    ignore Cycles.accept<system>(fee);
    switch r {
      case (#swapsPage(pool, afterSeq, take)) #swapsPage(swapsPageRead(pool, afterSeq, take));
      case (#candlesPage(pool, period, from, take)) #candlesPage(candlesPageRead(pool, period, from, take));
    };
  };
  func unpagedRead(caller : Principal) {
    if (Prim.isReplicatedExecution() and caller != self_() and not isGov(caller) and not Principal.isController(caller)) {
      Runtime.trap(UNPAGED_REPLICATED_MSG);
    };
  };

  // ── Kept price history: reads and the archive ─────────────────────

  public type SwapsPage = {
    rows : [H.StepView];
    /// set when the rows asked for moved to an archive: ask it swapsPage with the same arguments, then ask this
    /// canister again after the last row it returns
    archive : ?Principal;
    count : Nat; // the pool's rows, all time
  };
  /// Up to `take` (at most 1,000) of a pool's swap rows after `afterSeq` (a row's per-pool seq; null: from the
  /// first), in order.
  public shared query ({ caller }) func swapsPage(pool : Nat, afterSeq : ?Nat, take : Nat) : async SwapsPage {
    heavyRead(caller);
    swapsPageRead(pool, afterSeq, take);
  };
  func swapsPageRead(pool : Nat, afterSeq : ?Nat, take : Nat) : SwapsPage {
    if (not B.id(pool) or not B.optId(afterSeq) or not B.id(take)) return { rows = []; archive = null; count = 0 };
    let from = switch afterSeq { case (?x) x + 1; case null 0 };
    let ?c = H.chain(swapLog, pool) else return { rows = []; archive = null; count = 0 };
    if (from < c.firstLocal) {
      var arc : ?Principal = null;
      for ((ai, first) in List.values(c.archives)) { if (first <= from) arc := ?List.at(historyArchives, ai).canister };
      return { rows = []; archive = arc; count = c.count };
    };
    { rows = H.stepsFrom(swapLog, pool, from, Nat.min(take, 1_000)); archive = null; count = c.count };
  };

  /// Up to `take` (at most 1,000) of a pool's candles of `period` starting at or after `from` (seconds; null: from
  /// the first), in order; a page that reaches the present ends with the bucket still open (its seq is null).
  public shared query ({ caller }) func candlesPage(pool : Nat, period : H.Period, from : ?Nat64, take : Nat) : async [H.CandleView] {
    heavyRead(caller);
    candlesPageRead(pool, period, from, take);
  };
  func candlesPageRead(pool : Nat, period : H.Period, from : ?Nat64, take : Nat) : [H.CandleView] {
    if (not B.id(pool) or not B.id(take)) return [];
    let n = Nat.min(take, 1_000);
    let key = H.candleKey(pool, period);
    let out = List.empty<H.CandleView>();
    switch (H.chain(candleLog, key)) {
      case (?c) {
        let s0 = switch from { case (?t) H.candleSeek(candleLog, key, t); case null 0 };
        for (g in H.walk(candleLog, c, s0, n).values()) List.add(out, H.getCandle(candleLog, g));
      };
      case null {};
    };
    if (List.size(out) < n) {
      switch (Map.get(openCandles, Nat.compare, key)) {
        case (?o) {
          let after = switch from { case (?t) o.start >= t; case null true };
          if (after) List.add(out, { H.frozen(pool, period, o) with seq = null });
        };
        case null {};
      };
    };
    List.toArray(out);
  };

  public query func getHistoryInfo() : async {
    swapRows : Nat;
    swapBase : Nat;
    swapHeldBytes : Nat;
    swapRegionBytes : Nat;
    candleRows : Nat;
    candleRegionBytes : Nat;
    openCandles : Nat;
    outcomeBytes : Nat;
    archiveBytes : Nat;
    pendingArchiveBytes : ?Nat;
    archives : [{ canister : Principal; first : Nat; top : Nat }];
    moving : Bool;
    creates : Nat;
    moves : Nat;
    fails : Nat;
    lastError : Text;
  } {
    {
      swapRows = swapLog.top;
      swapBase = swapLog.base;
      swapHeldBytes = H.heldBytes(swapLog);
      swapRegionBytes = H.regionBytes(swapLog);
      candleRows = candleLog.top;
      candleRegionBytes = H.regionBytes(candleLog);
      openCandles = Map.size(openCandles);
      outcomeBytes = H.outBytes(outcomeLog);
      archiveBytes = historyArchiveBytes;
      pendingArchiveBytes = pendingHistoryArchiveBytes;
      archives = Array.map<HistoryArchiveRec, { canister : Principal; first : Nat; top : Nat }>(List.toArray(historyArchives), func a = { canister = a.canister; first = a.first; top = a.top });
      moving = historyMoving;
      creates = historyCreates;
      moves = historyMoves;
      fails = historyFails;
      lastError = historyLastError;
    };
  };

  /// Move the swap log's oldest whole pages to the current archive (a new one when there is none or it is full)
  /// while the log holds more than historyArchiveBytes: at most HISTORY_MOVES_PER_TASK calls of MOVE_PAGES pages.
  /// The rows leave this canister only after the archive's answer shows it holds them; a lost answer is repeated by
  /// the next task with the same rows, which the archive acknowledges without copying them again.
  func archiveTaskDo() : async* () {
    historyMoving := true;
    try {
      var calls = 0;
      label m while (calls < H.MOVES_PER_TASK and H.heldBytes(swapLog) > historyArchiveBytes) {
        calls += 1;
        let (first, pages) = H.oldest(swapLog, H.MOVE_PAGES);
        if (pages.size() == 0) break m;
        let n = pages.size() * H.PER_PAGE;
        let a = switch (List.last(historyArchives)) {
          case (?a) { if (a.top + n <= a.first + H.ARCHIVE_MAX_ROWS) a else List.at(historyArchives, await* newArchive()) };
          case null List.at(historyArchives, await* newArchive());
        };
        let fee = n * H.W * H.CYCLES_PER_BYTE;
        if (Cycles.balance() < fee + cyclesReserve) {
          historyLastError := "cycles below the reserve";
          break m;
        };
        let arc : HA.HistoryArchive = actor (Principal.toText(a.canister));
        let top = await (with cycles = fee) arc.append(first, pages);
        if (top < first + n or swapLog.base != first) {
          historyFails += 1;
          historyLastError := "archive top " # Nat.toText(top) # " below " # Nat.toText(first + n);
          break m;
        };
        a.top := top;
        let ai = List.size(historyArchives) - 1 : Nat;
        H.release(swapLog, n, func(pool : Nat, seq : Nat) {
          let ?c = H.chain(swapLog, pool) else return;
          switch (List.last(c.archives)) {
            case (?(i, _)) { if (i != ai) List.add(c.archives, (ai, seq)) };
            case null List.add(c.archives, (ai, seq));
          };
        });
        historyMoves += 1;
      };
    } catch (e) {
      historyFails += 1;
      historyLastError := Error.message(e);
    };
    historyMoving := false;
  };
  func newArchive() : async* Nat {
    if (Cycles.balance() < H.ARCHIVE_CYCLES + cyclesReserve) throw Error.reject("history archive: cycles below the reserve");
    historyCreates += 1;
    let c = await (with cycles = H.ARCHIVE_CYCLES) HA.HistoryArchive({ exchange = self_(); first = swapLog.base });
    let a : HistoryArchiveRec = { canister = Principal.fromActor(c); first = swapLog.base; var top = swapLog.base };
    List.add(historyArchives, a);
    List.size(historyArchives) - 1 : Nat;
  };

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
    let std = try { await (with timeout = timeoutSec()) I.standardsOf(ledger).icrc1_supported_standards() } catch (e) {
      return #none("the ledger did not list its standards: " # Error.message(e));
    };
    if (Array.find<{ name : Text; url : Text }>(std, func(x) { x.name == "ICRC-3" }) != null) {
      try {
        ignore await (with timeout = timeoutSec()) L.actorOf(ledger).icrc3_get_blocks([{ start = 0; length = 0 }]);
        return #icrc3;
      } catch (e) { return #none("the ledger lists ICRC-3 but its block log did not answer: " # Error.message(e)) };
    };
    try { ignore await (with timeout = timeoutSec()) I.actorOf(ledger).query_blocks({ start = 0; length = 0 }); #icp } catch (_) {
      #none("the ledger serves no block log the exchange can read (neither ICRC-3 nor the ICP ledger's query_blocks)");
    };
  };

  /// What listing reads from a ledger: its fee, decimals and symbol, its module judged against ledgerModules, and the
  /// block log the exchange reads it through. Writes nothing, so a listing refused after these awaits leaves no trace.
  type ListRead = { fee : Nat; dec : Nat8; sym : Text; icp : Bool; mod : Blob };
  func listRead(ledger : Principal) : async* { #ok : ListRead; #err : Text } {
    let l = L.actorOf(ledger);
    let (fee, dec, sym) = try {
      let f = await (with timeout = timeoutSec()) l.icrc1_fee();
      let d = await (with timeout = timeoutSec()) l.icrc1_decimals();
      let s = await (with timeout = timeoutSec()) l.icrc1_symbol();
      (f, d, s);
    } catch (e) { return #err("ledger did not answer: " # Error.message(e)) };
    let mod = switch (await* moduleKnown(ledger)) {
      case (#ok((_, _, b))) b;
      case (#err e or #unknown e) return #err(e);
    };
    let icp = switch (await* blockLog(ledger)) {
      case (#icrc3) false;
      case (#icp) true;
      case (#none e) return #err(e);
    };
    #ok({ fee; dec; sym; icp; mod });
  };

  /// Lists a ledger, or lists it again, with what listRead read from it. No await.
  func listWrite(ledger : Principal, minPosition : Nat, got : ListRead) {
    Map.add(tokenModule, Principal.compare, ledger, got.mod);
    if (got.icp) Map.add(icpRead, Principal.compare, ledger, ()) else Map.remove(icpRead, Principal.compare, ledger);
    switch (Map.get(tokens, Principal.compare, ledger)) {
      case (?t) { t.fee := got.fee; t.decimals := got.dec; t.symbol := got.sym; t.minPosition := minPosition; t.delisted := false };
      case null {
        Map.add(
          tokens,
          Principal.compare,
          ledger,
          {
            ledger;
            var fee = got.fee;
            var decimals = got.dec;
            var symbol = got.sym;
            var minPosition = minPosition;
            var breaker = false;
            var breakerReason = "";
            var delisted = false;
            var inFlight = 0;
          },
        );
      };
    };
  };

  func listTokenDo(ledger : Principal, minPosition : Nat) : async* { #ok; #err : Text } {
    switch (await* listRead(ledger)) {
      case (#ok got) { listWrite(ledger, minPosition, got); #ok };
      case (#err e) #err(e);
    };
  };

  func trip(t : TokenInfo, why : Text) { t.breaker := true; t.breakerReason := why };

  transient let ic00 : actor {
    canister_info : shared { canister_id : Principal; num_requested_changes : ?Nat64 } -> async { module_hash : ?Blob };
  } = actor ("aaaaa-aa");

  /// The ledger's module, judged against ledgerModules: #ok with its hash and name when it is on the list; #err
  /// naming it when it is not; #unknown when it could not be read.
  func moduleKnown(ledger : Principal) : async* { #ok : (Text, Text, Blob); #err : Text; #unknown : Text } {
    let h = try { (await ic00.canister_info({ canister_id = ledger; num_requested_changes = null })).module_hash } catch (e) {
      return #unknown("the ledger's module could not be read: " # Error.message(e));
    };
    switch h {
      case null #err("the ledger has no module installed");
      case (?b) {
        if (Map.containsKey(tokens, Principal.compare, ledger)) Map.add(tokenModule, Principal.compare, ledger, b);
        for (m in ledgerModules.values()) { if (m.hash == b) return #ok((hex(b), m.name, b)) };
        #err("the ledger's module " # hex(b) # " is not one known to refuse a repeated transfer (setting ledgerModules)");
      };
    };
  };
  /// The module each token's ledger was last read as: at its listing and at every later read of its module (a repeat
  /// after doubt, the audit's module check, and before a change of ledgerModules is judged). A module that a token's
  /// ledger was last read as stays on ledgerModules (modulesInUse).
  let tokenModule = Map.empty<Principal, Blob>();
  func feeOf(t : Principal) : Nat { switch (Map.get(tokens, Principal.compare, t)) {
    case (?i) i.fee;
    case null 0;
  } };

  // ── Settings: set by governance, checked against the hard bounds, effective after the delay ──

  func activateDue() : Bool {
    switch (pendingSettings) {
      case (?ps) {
        if (now() < ps.at) return false;
        settings := ps.settings;
        pendingSettings := null;
        switch (pendingRetentionSec) {
          case (?v) { retentionSec := v; pendingRetentionSec := null };
          case null {}
        };
        switch (pendingRoutePlans) {
          case (?v) { routePlans := v; pendingRoutePlans := null };
          case null {}
        };
        switch (pendingCyclesReserve) {
          case (?v) { cyclesReserve := v; pendingCyclesReserve := null };
          case null {}
        };
        switch (pendingStandingCheckBudget) {
          case (?v) { standingCheckBudget := v; pendingStandingCheckBudget := null };
          case null {}
        };
        switch (pendingSnsRoot) {
          case (?v) { snsRoot := v; pendingSnsRoot := null };
          case null {}
        };
        switch (pendingMaxLauncherShareBps) {
          case (?v) { maxLauncherShareBps := v; pendingMaxLauncherShareBps := null };
          case null {}
        };
        switch (pendingMaxLaunchListingsPerDay) {
          case (?v) { maxLaunchListingsPerDay := v; pendingMaxLaunchListingsPerDay := null };
          case null {}
        };
        switch (pendingMaxReserveSec) {
          case (?v) { maxReserveSec := v; pendingMaxReserveSec := null };
          case null {}
        };
        switch (pendingUpgradeNoticeSec) {
          case (?v) { upgradeNoticeSec := v; pendingUpgradeNoticeSec := null };
          case null {}
        };
        switch (pendingHistoryArchiveBytes) {
          case (?v) { historyArchiveBytes := v; pendingHistoryArchiveBytes := null };
          case null {}
        };
        switch (pendingStanding) {
          case (?v) { standingSet := v; pendingStanding := null };
          case null {}
        };
        switch (pendingModules) {
          case (?v) { ledgerModules := v; pendingModules := null };
          case null {}
        };
        switch (pendingPoolOpen) {
          case (?v) { poolOpenSet := v; pendingPoolOpen := null };
          case null {}
        };
        switch (pendingRounds) {
          case (?v) { roundsSet := v; pendingRounds := null };
          case null {}
        };
        for (x in Map.values(pools)) x.pool.daoDen := settings.daoFeeDen;
        true;
      };
      case null false;
    };
  };

  /// Anyone may call this once the delay has passed; the sweeper also does it.
  public shared ({ caller }) func activateSettings() : async Bool {
    let changed = activateDue();
    // governance's wake (after a top-up, for instance): every scheduled pull and payout is due now
    if (isGov(caller)) tryNow(null);
    kick<system>();
    changed;
  };
  public query func getPendingSettings() : async ?{ settings : S.Settings; at : Nat64 } { pendingSettings };
  public query func getLedgerModules() : async { current : [S.LedgerModule]; pending : ?[S.LedgerModule] } {
    { current = ledgerModules; pending = pendingModules };
  };

  // ── Ledger calls with checked replies ─────────────────────────────────────────────

  type Check = { #match; #mismatch; #unknown };

  /// A block of either form.
  type Blk = { #icrc : L.Value; #icp : I.Block };
  func blkMatches(b : Blk, e : L.Expect) : Bool {
    switch b {
      case (#icrc v) L.blockMatches(v, e);
      case (#icp x) I.blockMatches(x, e);
    };
  };
  func blkTs(b : Blk) : ?Nat { switch b {
    case (#icrc v) L.blockTs(v);
    case (#icp x) ?I.blockTs(x);
  } };

  /// The blocks [lo, lo + len) of `token` that the ledger and the archives it names returned, as (index, block), with
  /// the log length. Read through ICRC-3, or through query_blocks for a ledger in icpRead. An archive that answers
  /// with an error adds nothing, so the range is then not whole.
  func getBlocks(token : Principal, lo : Nat, len : Nat) : async* { tip : Nat; blocks : [(Nat, Blk)] } {
    let out = List.empty<(Nat, Blk)>();
    if (isIcp(token)) {
      let r = await (with timeout = timeoutSec()) I.actorOf(token).query_blocks({
        start = Nat64.fromNat(lo);
        length = Nat64.fromNat(len);
      });
      var i = Nat64.toNat(r.first_block_index);
      for (b in r.blocks.values()) { List.add(out, (i, #icp b)); i += 1 };
      for (a in r.archived_blocks.values()) {
        switch (await (with timeout = timeoutSec()) a.callback({ start = a.start; length = a.length })) {
          case (#Ok rr) {
            var j = Nat64.toNat(a.start);
            for (b in rr.blocks.values()) { List.add(out, (j, #icp b)); j += 1 };
          };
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
    { tip = r.log_length; blocks = List.toArray(out) };
  };

  func verifyBlock(token : Principal, index : Nat, e : L.Expect) : async* Check {
    try {
      let g = await* getBlocks(token, index, 1);
      for ((i, b) in g.blocks.values()) { if (i == index) return if (blkMatches(b, e)) #match else #mismatch };
      if (index >= g.tip) #mismatch else #unknown;
    } catch (_) { #unknown };
  };

  /// Where the block search of one pull or leg stands: blocks in [low, top) are proven not to
  /// hold its transfer, and `bottom` is set once that range reaches `created` less the margin. Kept between sweeps
  /// for the item's arguments of `created`; an entry for other arguments starts over.
  type Search = { created : Nat64; var low : Nat; var top : Nat; var bottom : Bool };
  let searches = Map.empty<Nat, Search>();
  let SEARCH_CHUNK = 100; // blocks a call
  let SEARCH_SWEEP = 20_000; // blocks for one item in one sweep

  // ── One shared block reader per token ──
  // Every search of a token's pulls and payouts reads that token's scan, not the ledger: the range [low, top) of the
  // ledger's log read in whole ranges (archived blocks included), and an index, by memo, of every block in that range
  // that carries the memo of one of the exchange's own pulls or payouts. Each block of the log is read once per
  // backlog, whatever the number of items waiting: the cost of a backlog is the log's length, not the log's length
  // times the backlog. `entries` keeps, per item id, the arguments' `created` (the meter and the prune read it).

  /// A token's scan. `oldest` is the oldest timestamp among the blocks read below the range's first top (2^64 until
  /// one is read): every block below a block older than an item's `created` less 120 s is older still, so once such a
  /// block is in the range, the blocks below it cannot hold the item's transfer.
  type Scan = {
    var low : Nat;
    var top : Nat;
    var oldest : Nat;
    idx : Map.Map<Blob, List.List<(Nat, Blk)>>;
  };
  let scans = Map.empty<Principal, Scan>();
  /// The token whose scan an attempt is extending downward now, to when that lease ends. One at a time per token, so a
  /// backlog reads the older blocks once; the others wait for it (#wait), which is not a failure. Transient: no
  /// attempt outlives an upgrade.
  transient let scanDown = Map.empty<Principal, Nat64>();
  transient let SCAN_DOWN_LEASE : Nat64 = 900_000_000_000;
  transient let MEMO_MARGIN_NS : Nat = 120_000_000_000;

  func blkMemo(b : Blk) : ?Blob {
    switch b {
      case (#icrc v) L.blockMemo(v);
      case (#icp x) x.transaction.icrc1_memo;
    };
  };

  /// True for the memo of a pull or payout the exchange holds ("MX", kind P or L, 8-byte id): only those blocks are
  /// indexed, so a ledger full of other transfers, or of made-up exchange memos, adds nothing to the index. An item
  /// that does not exist yet has never been sent, so no block of its own can be skipped by this.
  func ourMemo(m : Blob) : Bool {
    if (m.size() != 11) return false;
    let a = Blob.toArray(m);
    if (a[0] != 0x4D or a[1] != 0x58) return false;
    var id = 0;
    for (k in Nat.range(3, 11)) id := id * 256 + Nat8.toNat(a[k]);
    if (a[2] == 0x50) Map.containsKey(pulls, Nat.compare, id) else if (a[2] == 0x4C) Map.containsKey(legs, Nat.compare, id) else false;
  };

  /// Reads the blocks [lo, hi) of `token` and adds them to its scan, as a whole range or not at all: above the range
  /// (`up`, lo at most top) or below it (hi at least low). Blocks already in the range (another attempt read them while
  /// this one waited for its reply) are not indexed twice. False when the ledger did not return every block.
  func scanRead(token : Principal, sc : Scan, lo : Nat, hi : Nat, up : Bool) : async* Bool {
    let g = await* getBlocks(token, lo, hi - lo : Nat);
    var oldest : Nat = 2 ** 64;
    let seen = Map.empty<Nat, ()>();
    let ours = List.empty<(Nat, Blk)>();
    for ((i, b) in g.blocks.values()) {
      if (i >= lo and i < hi and not Map.containsKey(seen, Nat.compare, i)) {
        Map.add(seen, Nat.compare, i, ());
        switch (blkTs(b)) {
          case (?t) { if (t < oldest) oldest := t };
          case null {};
        };
        switch (blkMemo(b)) {
          case (?m) { if (ourMemo(m)) List.add(ours, (i, b)) };
          case null {};
        };
      };
    };
    // Absence is proven only over a range the ledger returned in full (archived blocks included).
    if (Map.size(seen) < (hi - lo : Nat)) return false;
    if (up) {
      if (lo > sc.top or hi <= sc.top) return true; // another attempt already read past it
      for ((i, b) in List.values(ours)) { if (i >= sc.top) scanIndex(sc, i, b) };
      sc.top := hi;
    } else {
      if (hi < sc.low or lo >= sc.low) return true;
      for ((i, b) in List.values(ours)) { if (i < sc.low) scanIndex(sc, i, b) };
      sc.low := lo;
      if (oldest < sc.oldest) sc.oldest := oldest;
    };
    true;
  };

  func scanIndex(sc : Scan, i : Nat, b : Blk) {
    let ?m = blkMemo(b) else return;
    switch (Map.get(sc.idx, Blob.compare, m)) {
      case (?l) List.add(l, (i, b));
      case null { let l = List.empty<(Nat, Blk)>(); List.add(l, (i, b)); Map.add(sc.idx, Blob.compare, m, l) };
    };
  };

  /// The block in the scan's range that is exactly the expected transfer, if there is one.
  func scanFound(sc : Scan, e : L.Expect) : ?Nat {
    let ?l = Map.get(sc.idx, Blob.compare, e.memo) else return null;
    for ((i, b) in List.values(l)) { if (blkMatches(b, e)) return ?i };
    null;
  };

  /// The range reaches back past `since` less 120 s: the whole log, or a block read below the first top that is older.
  func scanReaches(sc : Scan, since : Nat64) : Bool {
    sc.low == 0 or sc.oldest + MEMO_MARGIN_NS < Nat64.toNat(since);
  };

  /// Looks for the exchange's transfer for item `id` by memo, back to `since` (ns), in its token's scan, extending the
  /// scan as the item needs: the blocks above it first (oldest first, so the range stays whole), then down, by at most
  /// SEARCH_SWEEP blocks in one attempt. Used once a transfer's dedupe window has passed, when the ledger no longer
  /// reports a repeat as a duplicate, and whenever an earlier attempt's outcome is not proven. #absent only when the
  /// range spans `since` less 120 s up to the tip read at the start of this attempt. #wait: the scan is being read
  /// for this item (another attempt holds the downward read, or this attempt's budget ran out with every read whole):
  /// nothing failed, and the caller keeps the item's place in the back-off. #unknown: a read was not whole, the log
  /// was shorter than the range, or a call failed.
  func findByMemo(id : Nat, token : Principal, e : L.Expect, since : Nat64) : async* { #found : Nat; #absent; #unknown; #wait } {
    var holdsDown = false;
    try {
      let tip = (await* getBlocks(token, 0, 0)).tip;
      switch (Map.get(searches, Nat.compare, id)) {
        case (?s) { if (s.created != since) ignore newSearch(id, since, tip) };
        case null ignore newSearch(id, since, tip);
      };
      let sc = switch (Map.get(scans, Principal.compare, token)) {
        case (?x) x;
        case null {
          let x : Scan = { var low = tip; var top = tip; var oldest = 2 ** 64; idx = Map.empty<Blob, List.List<(Nat, Blk)>>() };
          Map.add(scans, Principal.compare, token, x);
          x;
        };
      };
      // a log shorter than the range already read: nothing is proven from this answer.
      if (tip < sc.top) return #unknown;
      switch (scanFound(sc, e)) { case (?b) { Map.remove(searches, Nat.compare, id); return #found(b) }; case null {} };
      var budget = SEARCH_SWEEP;
      while (sc.top < tip and budget > 0) {
        let lo = sc.top;
        let hi = Nat.min(tip, lo + Nat.min(SEARCH_CHUNK, budget));
        if (not (await* scanRead(token, sc, lo, hi, true))) return #unknown;
        budget -= (hi - lo : Nat);
        switch (scanFound(sc, e)) { case (?b) { Map.remove(searches, Nat.compare, id); return #found(b) }; case null {} };
      };
      if (sc.top < tip) return #wait;
      if (not scanReaches(sc, since)) {
        switch (Map.get(scanDown, Principal.compare, token)) {
          case (?until) { if (until > now()) return #wait };
          case null {};
        };
        Map.add(scanDown, Principal.compare, token, now() + SCAN_DOWN_LEASE);
        holdsDown := true;
        while (not scanReaches(sc, since) and budget > 0) {
          let hi = sc.low;
          let lo = if (hi > Nat.min(SEARCH_CHUNK, budget)) hi - Nat.min(SEARCH_CHUNK, budget) : Nat else 0;
          if (not (await* scanRead(token, sc, lo, hi, false))) return #unknown;
          budget -= (hi - lo : Nat);
          switch (scanFound(sc, e)) { case (?b) { Map.remove(searches, Nat.compare, id); return #found(b) }; case null {} };
        };
        if (not scanReaches(sc, since)) return #wait;
      };
      #absent;
    } catch (_) { #unknown } finally {
      if (holdsDown) Map.remove(scanDown, Principal.compare, token);
    };
  };

  /// An attempt whose search waited on the scan: the item keeps the back-off step it had before this attempt (the
  /// sweep moved it one step on when it took it) and is due again at the next pass.
  func scanWaited(id : Nat) {
    let f = tryFails(id);
    tryAt(id, now() + SWEEP_NS, if (f > 0) f - 1 else 0);
  };

  /// The scans no item needs any more (every open item of the token has its search settled, or none has one): the
  /// next backlog starts from the tip again.
  func pruneScans() {
    let need = Set.empty<Principal>();
    for ((id, _) in Map.entries(searches)) {
      switch (Map.get(pulls, Nat.compare, id)) {
        case (?p) Set.add(need, Principal.compare, p.token);
        case null { switch (Map.get(legs, Nat.compare, id)) { case (?g) Set.add(need, Principal.compare, g.token); case null {} } };
      };
    };
    let gone = List.empty<Principal>();
    for (tok in Map.keys(scans)) { if (not Set.contains(need, Principal.compare, tok)) List.add(gone, tok) };
    for (tok in List.values(gone)) Map.remove(scans, Principal.compare, tok);
  };

  func newSearch(id : Nat, created : Nat64, tip : Nat) : Search {
    let s : Search = { created; var low = tip; var top = tip; var bottom = false };
    Map.add(searches, Nat.compare, id, s);
    s;
  };

  /// True while the search entry `id` belongs to an open pull or leg, with the same arguments, still unresolved.
  func searchLive(id : Nat, s : Search) : Bool {
    switch (Map.get(pulls, Nat.compare, id)) {
      case (?p) {
        return Map.get(openPulls, Nat.compare, id) != null and p.created == s.created and (switch (p.state) {
          case (#queued or #unknown or #sending) true;
          case _ false;
        })
      };
      case null {};
    };
    switch (Map.get(legs, Nat.compare, id)) {
      case (?g) {
        Map.get(openLegs, Nat.compare, id) != null and g.created == s.created and (switch (g.state) {
          case (#queued or #unknown or #sending) true;
          case _ false;
        })
      };
      case null false;
    };
  };

  // ── A second block for one transfer ─────────────────────────────
  // Each request runs at most once, so a second block with an item's memo can only come from a repeat sent while an
  // earlier request was still undelivered. An item settled after more than one send that followed doubt is watched
  // until its dedupe window closes; a second block trips the token's breaker.

  type Watch = {
    id : Nat;
    token : Principal;
    kind : { #pull; #leg };
    first : Nat;
    e : L.Expect;
    created : Nat64;
    amount : Nat;
    var low : Nat;
    var top : Nat;
    var bottom : Bool;
    var started : Bool;
  };
  public type DupRecord = {
    item : Nat;
    token : Principal;
    kind : { #pull; #leg };
    first : Nat;
    second : Nat;
    amount : Nat;
    at : Nat64;
  };
  let watches = Map.empty<Nat, Watch>();
  let dupRecords = List.empty<DupRecord>();
  let shortfall = Map.empty<Principal, Nat>(); // per token: what a payout made twice took from the books
  /// Tokens whose ledger module was found not to be on ledgerModules at a repeat after doubt: no repeat is sent
  /// there until governance clears the token's breaker.
  let noRepeat = Map.empty<Principal, Text>();
  var watchCursor : Nat = 0;
  /// The ledger audit: tokens whose audit found the ledger holding less than the books. Their
  /// payouts wait until governance clears the token's breaker.
  let auditStop = Map.empty<Principal, Text>();
  /// Per token, the amount of every pull and payout attempt ever started (state set to sending): the audit's bound
  /// for transfers started while its balance read is out.
  let auditStarted = Map.empty<Principal, Nat>();
  public type TokenAudit = { at : Nat64; ledger : Nat; books : Nat; outFlight : Nat; inFlight : Nat; startedDuring : Nat; verdict : Text };
  let tokenAudits = Map.empty<Principal, TokenAudit>();
  var auditCursor : Nat = 0;
  /// Sends the IC refused before they left (#call_error), per token, and the sweep pass in which a token's last
  /// refusal came: no more sends go to it in that pass.
  let ledgerSendsRefused = Map.empty<Principal, Nat>();
  let sendRefusedPass = Map.empty<Principal, Nat>();
  func refusedThisPass(tok : Principal) : Bool { Map.get(sendRefusedPass, Principal.compare, tok) == ?sweepEpoch };
  func sendRefused(tok : Principal) {
    addTo(ledgerSendsRefused, tok, 1);
    Map.add(sendRefusedPass, Principal.compare, tok, sweepEpoch);
  };
  let WATCH_BUDGET = 2_000; // blocks all watches read in one sweep, together
  let WATCH_EACH = 20; // watches advanced in one sweep
  let DUP_RETURN = "returned: a second transfer of one pull";

  func watchAdd(id : Nat, token : Principal, kind : { #pull; #leg }, first : Nat, e : L.Expect, created : Nat64, amount : Nat) {
    if (Map.containsKey(watches, Nat.compare, id)) return;
    Map.add(watches, Nat.compare, id, { id; token; kind; first; e; created; amount; var low = 0; var top = 0; var bottom = false; var started = false });
  };

  /// As searchChunk, but a match at block `skip` (the item's own block) does not count.
  func chunkOther(token : Principal, e : L.Expect, lo : Nat, hi : Nat, skip : Nat) : async* {
    #found : Nat;
    #clear : Nat;
    #unknown;
  } {
    let g = await* getBlocks(token, lo, hi - lo : Nat);
    var oldest : Nat = 2 ** 64;
    let seen = Map.empty<Nat, ()>();
    for ((i, b) in g.blocks.values()) {
      if (i != skip and blkMatches(b, e)) return #found(i);
      switch (blkTs(b)) {
        case (?t) { if (t < oldest) oldest := t };
        case null {}
      };
      if (i >= lo and i < hi) Map.add(seen, Nat.compare, i, ());
    };
    if (Map.size(seen) < (hi - lo : Nat)) #unknown else #clear(oldest);
  };

  func dupFound(w : Watch, second : Nat) {
    if (not Map.containsKey(watches, Nat.compare, w.id)) return;
    Map.remove(watches, Nat.compare, w.id);
    List.add(dupRecords, { item = w.id; token = w.token; kind = w.kind; first = w.first; second; amount = w.amount; at = now() });
    let what = switch (w.kind) {
      case (#pull) "pull";
      case (#leg) "payout";
    };
    switch (Map.get(tokens, Principal.compare, w.token)) {
      case (?t) trip(t, "two blocks (" # Nat.toText(w.first) # " and " # Nat.toText(second) # ") carry the memo of " # what # " " # Nat.toText(w.id) # ": the ledger applied a repeated transfer");
      case null {};
    };
    switch (w.kind) {
      case (#pull) {
        // The second transfer's amount goes back to the payer, as a payout of the pull's row.
        switch (Map.get(pulls, Nat.compare, w.id)) {
          case (?p) {
            switch (Map.get(rows, Nat.compare, p.row)) {
              case (?r) addLeg(r, p.token, p.from.owner, p.from, p.amount, DUP_RETURN);
              case null {};
            };
          };
          case null {};
        };
      };
      case (#leg) {
        addTo(shortfall, w.token, w.amount);
        // A payout applied twice: the ledger holds less than the books, so the token's payouts stop at once, as
        // after a shortfall found by the audit, until governance clears the breaker.
        Map.add(auditStop, Principal.compare, w.token, "two blocks (" # Nat.toText(w.first) # " and " # Nat.toText(second) # ") pay payout " # Nat.toText(w.id) # ": a repeated transfer was applied");
      };
    };
  };

  /// Advances one watch by at most `budget0` blocks, as findByMemo walks: the new blocks above the range first, then
  /// on down to the item's created_at_time less 120 s. Returns the blocks read.
  func watchOne(w : Watch, budget0 : Nat) : async* Nat {
    var budget = budget0;
    let tip = (await* getBlocks(w.token, 0, 0)).tip;
    if (not w.started) { w.low := tip; w.top := tip; w.started := true };
    if (tip < w.top) return 0;
    while (w.top < tip and budget > 0) {
      let lo = w.top;
      let hi = Nat.min(tip, lo + Nat.min(SEARCH_CHUNK, budget));
      switch (await* chunkOther(w.token, w.e, lo, hi, w.first)) {
        case (#found b) { dupFound(w, b); return (budget0 - budget : Nat) };
        case (#unknown) return (budget0 - budget : Nat);
        case (#clear _) { if (lo <= w.top and hi > w.top) w.top := hi };
      };
      budget -= (hi - lo : Nat);
    };
    while (not w.bottom and w.low > 0 and budget > 0) {
      let hi = w.low;
      let lo = if (hi > Nat.min(SEARCH_CHUNK, budget)) hi - Nat.min(SEARCH_CHUNK, budget) : Nat else 0;
      switch (await* chunkOther(w.token, w.e, lo, hi, w.first)) {
        case (#found b) { dupFound(w, b); return (budget0 - budget : Nat) };
        case (#unknown) return (budget0 - budget : Nat);
        case (#clear oldest) {
          if (hi >= w.low and lo < w.low) w.low := lo;
          if (oldest + 120_000_000_000 < Nat64.toNat(w.created)) w.bottom := true;
        };
      };
      budget -= (hi - lo : Nat);
    };
    if (w.low == 0) w.bottom := true;
    // The watch ends once the item's dedupe window has closed and every block up to the tip has been read.
    if (w.bottom and w.top == tip and now() > w.created + WINDOW + 120_000_000_000) Map.remove(watches, Nat.compare, w.id);
    (budget0 - budget : Nat);
  };

  /// Each sweep: at most WATCH_EACH watches from a cursor, WATCH_BUDGET blocks for all of them.
  func watchSweep() : async* () {
    var budget = WATCH_BUDGET;
    let ids = List.empty<Nat>();
    for ((id, _) in Map.entries(watches)) { if (id >= watchCursor and List.size(ids) < WATCH_EACH) List.add(ids, id) };
    for ((id, _) in Map.entries(watches)) { if (id < watchCursor and List.size(ids) < WATCH_EACH) List.add(ids, id) };
    for (id in List.values(ids)) {
      if (budget == 0) return;
      switch (Map.get(watches, Nat.compare, id)) {
        case (?w) {
          let used = try { await* watchOne(w, budget) } catch (_) { 0 };
          budget -= Nat.min(used, budget);
          watchCursor := id + 1;
        };
        case null {};
      };
    };
  };

  /// What the books hold in `tk`, and the payouts and pulls in it that the ledger may have applied without the books
  /// showing it yet: sending, unknown, or queued in doubt.
  func auditBooks(tk : Principal) : (Nat, Nat, Nat) {
    var res = 0;
    for (x in Map.values(pools)) {
      if (x.token0 == tk) res += x.pool.reserve0;
      if (x.token1 == tk) res += x.pool.reserve1;
    };
    for (l in Map.values(launches)) { res += curveHolds(l, tk) };
    let total = res + get(daoBook, tk) + get(shareTotal, tk) + get(escrow, tk) + get(owed, tk);
    var out = 0;
    for (lid in Map.keys(openLegs)) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) {
          if (g.token == tk) {
            switch (g.state) {
              case (#sending or #unknown) out += g.amount;
              case (#queued) { if (g.doubt) out += g.amount };
              case _ {};
            };
          };
        };
        case null {};
      };
    };
    var inn = 0;
    for (pid in Map.keys(openPulls)) {
      switch (Map.get(pulls, Nat.compare, pid)) {
        case (?p) {
          if (p.token == tk) {
            switch (p.state) {
              case (#sending or #unknown) inn += p.amount;
              case (#queued) { if (p.doubt) inn += p.amount };
              case _ {};
            };
          };
        };
        case null {};
      };
    };
    (total, out, inn);
  };

  /// The ledger audit, one token per sweep pass, in turn. A correct exchange always has
  /// ledger >= books - out - in (auditBooks). The books are read before the balance call; an attempt started while the
  /// call is out can lower that bound by at most its amount, so those amounts are subtracted too, and a transfer
  /// finishing during the call cannot raise a false alarm. Below the bound is a shortfall: the token's breaker trips
  /// and its payouts stop until governance clears the breaker. A surplus is recorded only.
  func auditTaskDo() : async* () {
    let n = Map.size(tokens);
    if (n == 0) return;
    let k = auditCursor % n;
    auditCursor += 1;
    var i = 0;
    var pick : ?Principal = null;
    label find for (tk in Map.keys(tokens)) {
      if (i == k) { pick := ?tk; break find };
      i += 1;
    };
    let ?tk = pick else return;
    await* auditTokenDo(tk);
  };

  /// The audit of one token: the ledger's balance of the exchange against the books.
  func auditTokenDo(tk : Principal) : async* () {
    let ?t = Map.get(tokens, Principal.compare, tk) else return;
    let (books, out, inn) = auditBooks(tk);
    let started0 = get(auditStarted, tk);
    t.inFlight += 1;
    let r = try { #ok(await (with timeout = timeoutSec()) L.actorOf(tk).icrc1_balance_of(main())) } catch (e) {
      #err(Error.message(e));
    } finally { t.inFlight -= 1 };
    let during = get(auditStarted, tk) - started0 : Nat;
    switch r {
      case (#err e) {
        Map.add(tokenAudits, Principal.compare, tk, { at = now(); ledger = 0; books; outFlight = out; inFlight = inn; startedDuring = during; verdict = "unknown: " # e });
      };
      case (#ok bal) {
        let bound : Int = books - out - inn - during;
        let verdict = if (bal < bound) "shortfall" else if (bal > books) "surplus " # Nat.toText(bal - books : Nat) else "ok";
        Map.add(tokenAudits, Principal.compare, tk, { at = now(); ledger = bal; books; outFlight = out; inFlight = inn; startedDuring = during; verdict });
        if (bal < bound) {
          let why = "audit: the ledger holds less than the books: ledger " # Nat.toText(bal) # ", books " # Nat.toText(books) # ", payouts in flight " # Nat.toText(out) # ", pulls in flight " # Nat.toText(inn) # ", started during the read " # Nat.toText(during);
          trip(t, why);
          Map.add(auditStop, Principal.compare, tk, why);
        };
      };
    };
  };

  /// Settling doubt without a vote, for a token in noRepeat only, never one in auditStop. One such
  /// token per sweep pass, in turn:
  /// - its module is read again; back on ledgerModules, the token leaves noRepeat and repeats resume;
  /// - otherwise, once nothing is in flight in the token but its doubtful payouts (every attempt's call has returned;
  ///   an attempt still searching the blocks re-reads the payout's state after each await), the ledger balance is read and d = books - balance. d equal to the sum of the
  ///   doubtful payouts means all of them were applied: each is marked paid (#settled), which moves no token. Any
  ///   other d, d = 0 included, leaves them for governance: the reconciliation never sends a payout.
  /// Every settlement is a journal row with the balance, the books and d; every reading is kept in reconciliations.
  public type Reconciliation = { at : Nat64; balance : Nat; books : Nat; d : Int; doubtful : [Nat]; verdict : Text };
  let reconciliations = Map.empty<Principal, Reconciliation>();
  /// Payouts sent again after doubt (a repeat, or a new transfer once the first one's dedupe window closed): each is
  /// put on the duplicate watch when it is paid.
  let resentAfterDoubt = Set.empty<Nat>();
  var reconCursor : Nat = 0;
  let RECON_WHY = "settled by reconciliation";
  func doubtfulLegs(tk : Principal) : ?[Leg] {
    let out = List.empty<Leg>();
    for (lid in Map.keys(openLegs)) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) {
          if (g.token == tk) {
            switch (g.state) {
              case (#sending) return null;
              case (#unknown) List.add(out, g);
              case (#queued) { if (g.doubt) List.add(out, g) };
              case _ {};
            };
          };
        };
        case null {};
      };
    };
    ?List.toArray(out);
  };
  func reconcileTaskDo() : async* () {
    let n = Map.size(noRepeat);
    if (n == 0) return;
    let k = reconCursor % n;
    reconCursor += 1;
    var i = 0;
    var pick : ?Principal = null;
    label find for (tk in Map.keys(noRepeat)) {
      if (i == k) { pick := ?tk; break find };
      i += 1;
    };
    let ?tk = pick else return;
    if (Map.containsKey(auditStop, Principal.compare, tk)) return;
    switch (await* moduleKnown(tk)) {
      case (#ok((h, name, _))) {
        if (Map.containsKey(noRepeat, Principal.compare, tk)) {
          Map.remove(noRepeat, Principal.compare, tk);
          let r = newRow(self_(), #exit({ position = 0; what = "repeats resumed" }));
          r.result := "the ledger " # Principal.toText(tk) # " runs " # name # " (" # h # "), on ledgerModules again: repeats after doubt resume";
          r.stage := #committed;
          await* advance(r);
        };
        return;
      };
      case (#unknown _) return;
      case (#err _) {};
    };
    // after the await: still a noRepeat token, not stopped by the audit
    if (not Map.containsKey(noRepeat, Principal.compare, tk) or Map.containsKey(auditStop, Principal.compare, tk)) return;
    let ?t = Map.get(tokens, Principal.compare, tk) else return;
    let ?d0 = doubtfulLegs(tk) else return;
    if (d0.size() == 0) return;
    var doubtSum = 0;
    for (g in d0.values()) doubtSum += g.amount;
    let (books, out, inn) = auditBooks(tk);
    // nothing in flight but the doubtful payouts themselves: no call out, no pull open in doubt
    if (t.inFlight > 0 or inn > 0 or out != doubtSum) return;
    let started0 = get(auditStarted, tk);
    t.inFlight += 1;
    let read = try { #ok(await (with timeout = timeoutSec()) L.actorOf(tk).icrc1_balance_of(main())) } catch (e) {
      #err(Error.message(e));
    } finally { t.inFlight -= 1 };
    let ?bal = (switch read { case (#ok b) ?b; case (#err _) null }) else return;
    // the reading counts only if nothing moved while it was out
    if (get(auditStarted, tk) != started0 or auditBooks(tk) != (books, out, inn)) return;
    if (Map.containsKey(auditStop, Principal.compare, tk) or not Map.containsKey(noRepeat, Principal.compare, tk)) return;
    let ?d1 = doubtfulLegs(tk) else return;
    if (Array.map<Leg, Nat>(d1, func(g) { g.id }) != Array.map<Leg, Nat>(d0, func(g) { g.id })) return;
    let d : Int = books - bal;
    let ids = Array.map<Leg, Nat>(d1, func(g) { g.id });
    let all = d == doubtSum and doubtSum > 0;
    let verdict = if (all) "all applied: marked paid" else if (d == 0) "none applied: left for governance, not sent again" else "no rule matches: left for governance";
    Map.add(reconciliations, Principal.compare, tk, { at = now(); balance = bal; books; d; doubtful = ids; verdict });
    if (not all) return;
    let r = newRow(self_(), #exit({ position = 0; what = RECON_WHY }));
    for (g in d1.values()) closePaid(g, #settled(r.id));
    r.result := RECON_WHY # ": token " # Principal.toText(tk) # ", balance " # Nat.toText(bal) # ", books " # Nat.toText(books) # ", d " # Int.toText(d) # ", payouts " # debug_show ids # " marked paid";
    r.stage := #committed;
    for (g in d1.values()) settle(g.row);
    await* advance(r);
  };
  public query func getReconciliations() : async [(Principal, Reconciliation)] { Iter.toArray(Map.entries(reconciliations)) };

  /// Per token, the pull and payout sends the IC refused before they left (each went back to queued, without doubt).
  public query func ledgerSendRefusals() : async [(Principal, Nat)] { Iter.toArray(Map.entries(ledgerSendsRefused)) };

  /// The ledger audit's last result per token, and the tokens whose payouts it stopped.
  public query func ledgerAudits() : async { audits : [(Principal, TokenAudit)]; payoutsStopped : [(Principal, Text)] } {
    { audits = Iter.toArray(Map.entries(tokenAudits)); payoutsStopped = Iter.toArray(Map.entries(auditStop)) };
  };

  public query func duplicates() : async { found : [DupRecord]; watching : Nat; shortfall : [(Principal, Nat)] } {
    { found = List.toArray(dupRecords); watching = Map.size(watches); shortfall = Iter.toArray(Map.entries(shortfall)) };
  };

  /// Drops the search entries of items that have ended or were sent again with new arguments (each sweep).
  func pruneSearches() {
    let gone = List.empty<Nat>();
    for ((id, s) in Map.entries(searches)) { if (not searchLive(id, s)) List.add(gone, id) };
    for (id in List.values(gone)) Map.remove(searches, Nat.compare, id);
    pruneScans();
  };

  let WINDOW : Nat64 = 86_400_000_000_000; // ICRC-1 dedupe window
  let MARGIN : Nat64 = 600_000_000_000; // stop repeating 10 minutes before it closes

  func pullExpect(p : Pull) : L.Expect {
    { from = p.from; to = main(); amount = p.amount; memo = L.memo(0x50, p.id); viaAllowance = true };
  };

  func creditPull(p : Pull, block : Nat) {
    p.state := #credited(block);
    Map.remove(openPulls, Nat.compare, p.id);
    addTo(escrow, p.token, p.amount);
    if (p.doubt and p.attempts >= 2) watchAdd(p.id, p.token, #pull, block, pullExpect(p), p.created, p.amount);
  };

  func failPull(p : Pull, why : Text) { p.state := #failed(why); Map.remove(openPulls, Nat.compare, p.id) };

  /// The pulls and payouts (one id space) an attempt is working on now. An attempt awaits inside its block search
  /// as well as inside its transfer, while the item stays queued or unknown, so the state alone does not keep a
  /// second attempt out: a sweep that started after an earlier one outlasted its lease, or a caller's own message,
  /// could otherwise work the same item at once. Transient: no attempt outlives an upgrade.
  transient let working = Map.empty<Nat, ()>();

  /// One attempt to pull, and only one at a time: the entry check (the state, and no other attempt on this pull)
  /// runs before any await.
  func pullOnce(p : Pull) : async* () {
    switch (p.state) {
      case (#queued or #unknown) {};
      case _ return;
    };
    if (Map.containsKey(working, Nat.compare, p.id)) return;
    Map.add(working, Nat.compare, p.id, ());
    try { await* pullOnceDo(p) } finally { Map.remove(working, Nat.compare, p.id); tryKeep(p.id) };
  };

  /// The attempt itself. Repeats always send identical arguments.
  func pullOnceDo(p : Pull) : async* () {
    let ?t = Map.get(tokens, Principal.compare, p.token) else { failPull(p, "token not listed"); return };
    if (now() > p.created + WINDOW - MARGIN) {
      // The ledger can no longer dedupe a repeat: find out from its blocks instead.
      switch (await* findByMemo(p.id, p.token, pullExpect(p), p.created)) {
        case (#found b) creditPull(p, b);
        case (#absent) failPull(p, "not applied within the dedupe window");
        case (#unknown) {};
        case (#wait) scanWaited(p.id);
      };
      return;
    };
    if (p.doubt or p.state == #unknown) {
      // An earlier attempt's outcome is not proven: the blocks are read before anything is sent again, since a
      // ledger need not refuse an identical request (ICRC-1's deduplication is a SHOULD). With a reply seen, that
      // attempt has ended and a proven absence is enough; with no reply seen (doubt), the IC gives no point after
      // which it can no longer run, and a repeat goes only to a ledger whose module is known to refuse one
      //.
      switch (await* findByMemo(p.id, p.token, pullExpect(p), p.created)) {
        case (#found b) { switch (p.state) {
          case (#queued or #unknown) creditPull(p, b);
          case _ {}
        }; return };
        case (#unknown) return;
        case (#wait) { scanWaited(p.id); return };
        case (#absent) {};
      };
      if (p.doubt) {
        // Proven absent: a ledger already found to run a module not on the list gets no repeat (blocks only).
        if (Map.get(noRepeat, Principal.compare, p.token) != null) return;
        switch (await* moduleKnown(p.token)) {
          case (#ok _) {};
          case (#unknown _) return;
          case (#err e) {
            Map.add(noRepeat, Principal.compare, p.token, e);
            trip(t, "no repeat after doubt: " # e);
            return;
          };
        };
      };
      // Still this item's turn: nothing else settled it during the awaits above.
      switch (p.state) {
        case (#queued or #unknown) {};
        case _ return;
      };
    };
    // A send to this ledger was refused in this pass (its queue is full): this item waits for the next pass.
    if (refusedThisPass(p.token)) return;
    p.state := #sending;
    addTo(auditStarted, p.token, p.amount);
    p.attempts += 1;
    t.inFlight += 1;
    // The outer finally runs on every exit from this attempt, and in the cleanup when any continuation in it
    // traps: an item still #sending then has no call outstanding, so it is released to #unknown with doubt
    // (the reply it saw is lost) and the next attempt repeats the identical arguments.
    try {
      let l = L.actorOf(p.token);
      let args : L.TransferFromArgs = {
        spender_subaccount = null;
        from = p.from;
        to = main();
        amount = p.amount;
        fee = null;
        memo = ?L.memo(0x50, p.id);
        created_at_time = ?p.created;
      };
      // Released in `finally`: it runs on every path, and in the cleanup when the continuation traps.
      let reply = try { #r(await (with timeout = timeoutSec()) l.icrc2_transfer_from(args)) } catch (e) {
        // #call_error: the IC refused to send the call, so the ledger never saw it. Any other error may follow an
        // applied call, and keeps doubt.
        switch (Error.code(e)) {
          case (#call_error _) #s(Error.message(e));
          case _ #x(Error.message(e));
        };
      } finally { t.inFlight -= 1 };
      switch reply {
        case (#s _) { sendRefused(p.token); p.attempts -= 1; p.state := #queued };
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
          // Looks definitive: believed when it repeats for the identical request and the ledger's blocks
          // show no transfer with this memo, while no earlier attempt can still be applied.
          let why = debug_show e;
          switch (p.definitive) {
            case (?prev) {
              if (prev != why) { p.definitive := ?why; p.state := #unknown } else if (p.doubt) { p.state := #unknown } // the dedupe-window path decides
              else {
                switch (await* findByMemo(p.id, p.token, pullExpect(p), p.created)) {
                  case (#found b) creditPull(p, b);
                  case (#absent) failPull(p, why);
                  case (#unknown) { p.state := #unknown };
                  case (#wait) { p.state := #unknown; scanWaited(p.id) };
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

  func legExpect(g : Leg) : L.Expect {
    { from = main(); to = g.to; amount = g.amount - g.fee : Nat; memo = L.memo(0x4C, g.id); viaAllowance = false };
  };

  /// A payout ends paid: by a ledger block (#paid) or by the balance reconciliation (#settled).
  func closePaid(g : Leg, s : LegState) {
    g.state := s;
    Map.remove(openLegs, Nat.compare, g.id);
    subFrom(owed, g.token, g.amount);
    Set.remove(resentAfterDoubt, Nat.compare, g.id);
  };
  func paidLeg(g : Leg, block : Nat) {
    let watch = (g.doubt and g.attempts >= 2) or Set.contains(resentAfterDoubt, Nat.compare, g.id);
    closePaid(g, #paid(block));
    if (watch) watchAdd(g.id, g.token, #leg, block, legExpect(g), g.created, g.amount);
  };

  func newLeg(row : Nat, token : Principal, owner : Principal, to : Account, amount : Nat, why : Text) : Nat {
    let id = newId();
    let fee = switch (Map.get(tokens, Principal.compare, token)) {
      case (?t) t.fee;
      case null 0;
    };
    let g : Leg = {
      id;
      row;
      token;
      owner;
      amount;
      var to = to;
      var created = now();
      var fee = fee;
      var state = #queued;
      var attempts = 0;
      var definitive = null;
      why;
      var doubt = false;
    };
    Map.add(legs, Nat.compare, id, g);
    Map.add(openLegs, Nat.compare, id, ());
    tryAt(id, now() + SWEEP_NS, 0);
    legHint := true;
    addTo(owed, token, amount);
    let l = switch (Map.get(legsByOwner, Principal.compare, owner)) {
      case (?l) l;
      case null { let n = List.empty<Nat>(); Map.add(legsByOwner, Principal.compare, owner, n); n };
    };
    List.add(l, id);
    id;
  };

  /// One attempt to pay a leg, and only one at a time: the entry check (the state, and no other attempt on this
  /// leg) runs before any await.
  func payOnce(g : Leg) : async* () {
    switch (g.state) {
      case (#queued or #unknown) {};
      case _ return;
    };
    // The token's audit found the ledger holding less than the books: no payout in it until governance clears the
    // breaker.
    if (Map.containsKey(auditStop, Principal.compare, g.token)) return;
    if (Map.containsKey(working, Nat.compare, g.id)) return;
    Map.add(working, Nat.compare, g.id, ());
    try { await* payOnceDo(g) } finally { Map.remove(working, Nat.compare, g.id); tryKeep(g.id) };
  };

  /// The attempt itself. Repeats send identical arguments; arguments change only after the earlier ones are proven
  /// not applied.
  func payOnceDo(g : Leg) : async* () {
    let ?t = Map.get(tokens, Principal.compare, g.token) else { g.state := #claim("token not listed"); return };
    if (g.amount <= g.fee) { g.state := #claim(BELOW_FEE); return };
    if (now() > g.created + WINDOW - MARGIN) {
      let found = await* findByMemo(g.id, g.token, legExpect(g), g.created);
      switch (g.state) {
        case (#queued or #unknown) {};
        case _ return;
      };
      switch found {
        case (#found b) paidLeg(g, b);
        case (#absent) {
          let doubtful = g.doubt or g.state == #unknown;
          // After doubt, a ledger whose module is not on ledgerModules gets no new transfer of this payout from the
          // exchange: it may still apply the first one. The payout waits for the module path or for governance.
          if (doubtful and Map.containsKey(noRepeat, Principal.compare, g.token)) return;
          if (doubtful) Set.add(resentAfterDoubt, Nat.compare, g.id);
          g.created := now();
          g.fee := t.fee;
          g.definitive := null;
          g.doubt := false;
          g.state := #queued;
        };
        case (#unknown) {};
        case (#wait) scanWaited(g.id);
      };
      return;
    };
    if (g.doubt or g.state == #unknown) {
      // As for a pull: the blocks first for every outcome not proven, and after doubt a repeat only to a ledger
      // whose module is known to refuse one.
      switch (await* findByMemo(g.id, g.token, legExpect(g), g.created)) {
        case (#found b) { switch (g.state) {
          case (#queued or #unknown) paidLeg(g, b);
          case _ {}
        }; return };
        case (#unknown) return;
        case (#wait) { scanWaited(g.id); return };
        case (#absent) {};
      };
      if (g.doubt) {
        // Proven absent: a ledger already found to run a module not on the list gets no repeat (blocks only).
        if (Map.get(noRepeat, Principal.compare, g.token) != null) return;
        switch (await* moduleKnown(g.token)) {
          case (#ok _) {};
          case (#unknown _) return;
          case (#err e) {
            Map.add(noRepeat, Principal.compare, g.token, e);
            trip(t, "no repeat after doubt: " # e);
            return;
          };
        };
      };
      // Still this item's turn: nothing else settled it during the awaits above.
      switch (g.state) {
        case (#queued or #unknown) {};
        case _ return;
      };
    };
    if (t.inFlight >= settings.maxInFlightPerToken) return;
    // A send to this ledger was refused in this pass (its queue is full): this item waits for the next pass.
    if (refusedThisPass(g.token)) return;
    if (g.doubt) Set.add(resentAfterDoubt, Nat.compare, g.id); // a repeat after doubt
    g.state := #sending;
    addTo(auditStarted, g.token, g.amount);
    g.attempts += 1;
    t.inFlight += 1;
    // The outer finally runs on every exit from this attempt, and in the cleanup when any continuation in it
    // traps: an item still #sending then has no call outstanding, so it is released to #unknown with doubt
    // (the reply it saw is lost) and the next attempt repeats the identical arguments.
    try {
      let l = L.actorOf(g.token);
      let args : L.TransferArgs = {
        from_subaccount = null;
        to = g.to;
        amount = g.amount - g.fee : Nat;
        fee = ?g.fee;
        memo = ?L.memo(0x4C, g.id);
        created_at_time = ?g.created;
      };
      let reply = try { #r(await (with timeout = timeoutSec()) l.icrc1_transfer(args)) } catch (e) {
        // #call_error: the IC refused to send the call, so the ledger never saw it. Any other error may follow an
        // applied call, and keeps doubt.
        switch (Error.code(e)) {
          case (#call_error _) #s(Error.message(e));
          case _ #x(Error.message(e));
        };
      } finally { t.inFlight -= 1 };
      switch reply {
        case (#s _) { sendRefused(g.token); g.attempts -= 1; g.state := #queued };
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
              if (prev != why) { g.definitive := ?why; g.state := #unknown } else if (g.doubt) { g.state := #unknown } // the dedupe-window path decides
              else {
                // The same refusal twice: believed only if the ledger's blocks show no transfer with this memo.
                switch (await* findByMemo(g.id, g.token, legExpect(g), g.created)) {
                  case (#found b) paidLeg(g, b);
                  case (#unknown) { g.state := #unknown };
                  case (#wait) { g.state := #unknown; scanWaited(g.id) };
                  case (#absent) {
                    // Proven: these exact arguments were not applied, and no attempt can still apply them.
                    switch e {
                      case (#BadFee({ expected_fee })) {
                        t.fee := expected_fee;
                        g.fee := expected_fee;
                        g.created := now();
                        g.definitive := null;
                        g.state := #queued;
                      };
                      case (#TooOld) { g.created := now(); g.definitive := null; g.state := #queued };
                      case (#InsufficientFunds _) {
                        trip(t, "ledger says the exchange lacks funds the books hold");
                        g.state := #claim(why);
                      };
                      case _ { g.state := #claim(why) };
                    };
                  };
                };
              };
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
    let r : Row = {
      id = newId();
      caller;
      created = now();
      kind;
      var stage = #pulling;
      var pulls = [];
      var legs = [];
      var busyUntil = 0;
      var result = "";
    };
    Map.add(rows, Nat.compare, r.id, r);
    r;
  };

  func newPull(r : Row, token : Principal, from : Account, amount : Nat) : Pull {
    let p : Pull = {
      id = newId();
      row = r.id;
      token;
      from;
      amount;
      created = now();
      var state = #queued;
      var attempts = 0;
      var definitive = null;
      var doubt = false;
    };
    Map.add(pulls, Nat.compare, p.id, p);
    Map.add(openPulls, Nat.compare, p.id, ());
    tryAt(p.id, now() + SWEEP_NS, 0);
    r.pulls := Array.concat(r.pulls, [p.id]);
    p;
  };

  func pullOf(id : Nat) : Pull {
    switch (Map.get(pulls, Nat.compare, id)) {
      case (?p) p;
      case null Runtime.trap("pull");
    };
  };

  /// Where money a row returns to its caller goes: the `from` of the row's pull in that token, else
  /// (a leftover in an intermediate token of a route) the `from` of the row's first pull. A row with no pull record
  /// returns to the caller's default account.
  func backTo(r : Row, token : Principal) : Account {
    // a standing order's execution row: the account its order was pulled from.
    switch (standingFrom(r.id)) {
      case (?a) return a;
      case null {}
    };
    var first : ?Account = null;
    for (pid in r.pulls.values()) {
      switch (Map.get(pulls, Nat.compare, pid)) {
        case (?p) { if (p.token == token) return p.from; if (first == null) first := ?p.from };
        case null {};
      };
    };
    switch first {
      case (?a) a;
      case null { { owner = r.caller; subaccount = null } }
    };
  };

  /// The ledger fee of a listed token (0 for a token the exchange does not list).
  func ledgerFee(token : Principal) : Nat {
    switch (Map.get(tokens, Principal.compare, token)) {
      case (?t) t.fee;
      case null 0;
    };
  };

  let BELOW_FEE = "below the ledger fee";
  let BELOW_IN_MSG = "an amount at or below the ledger fee cannot be returned";
  let BELOW_OUT_MSG = "an output at or below the ledger fee cannot be paid";
  /// Each owner's open legs below the ledger fee. Rebuilt from the open legs at every upgrade.
  let dustLegs = Map.empty<Principal, List.List<Nat>>();

  /// A leg kept because the ledger fee would take all of it. It is never sent alone.
  func dustOpen(g : Leg) : Bool {
    switch (g.state) {
      case (#claim w) w == BELOW_FEE;
      case _ false;
    };
  };

  /// Writes a payout. The owner's open legs below the ledger fee in the same token, to the same account, are folded
  /// into it before it is first sent: no send of theirs can be running, since one is never sent alone. A result
  /// still at or below the fee is kept as one such leg. Fee forwarding to the splitter keeps its own rule.
  func addLeg(r : Row, token : Principal, owner : Principal, to : Account, amount : Nat, why : Text) {
    let user = why != FORWARD_WHY;
    writeLeg(r, token, owner, to, amount, why, user, user);
  };

  /// `fold`: take the owner's open legs below the fee in this token and account into this one. `keep`: a leg at or
  /// below the fee is kept as a claim and listed in dustLegs.
  func writeLeg(r : Row, token : Principal, owner : Principal, to : Account, amount : Nat, why : Text, fold : Bool, keep : Bool) {
    if (amount == 0) return;
    var extra = 0;
    let taken = List.empty<Leg>();
    if (fold) {
      switch (Map.get(dustLegs, Principal.compare, owner)) {
        case (?l) {
          for (lid in List.values(l)) {
            switch (Map.get(legs, Nat.compare, lid)) {
              case (?g) {
                if (g.token == token and g.to == to and dustOpen(g)) {
                  extra += g.amount;
                  List.add(taken, g);
                };
              };
              case null {};
            };
          };
        };
        case null {};
      };
    };
    for (g in List.values(taken)) {
      Map.remove(openLegs, Nat.compare, g.id);
      subFrom(owed, g.token, g.amount);
    };
    let id = newLeg(r.id, token, owner, to, amount + extra, why);
    r.legs := Array.concat(r.legs, [id]);
    for (g in List.values(taken)) g.state := #merged(id);
    let small = keep and amount + extra <= ledgerFee(token);
    if (small) {
      switch (Map.get(legs, Nat.compare, id)) {
        case (?g) g.state := #claim(BELOW_FEE);
        case null {};
      };
    };
    if (List.size(taken) > 0 or small) {
      let still = List.empty<Nat>();
      switch (Map.get(dustLegs, Principal.compare, owner)) {
        case (?l) {
          for (lid in List.values(l)) {
            switch (Map.get(legs, Nat.compare, lid)) {
              case (?g) { if (dustOpen(g)) List.add(still, lid) };
              case null {};
            };
          };
        };
        case null {};
      };
      if (small) List.add(still, id);
      if (List.size(still) == 0) Map.remove(dustLegs, Principal.compare, owner) else Map.add(dustLegs, Principal.compare, owner, still);
    };
  };

  /// Moves a row forward as far as it can: pulls, commit, payouts. Safe to call again at any time.
  func advance(r : Row) : async* () {
    // a row is worked on by one caller at a time; the mark expires so a trapped attempt cannot block it.
    if (r.busyUntil > now()) { kick<system>(); return };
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
            // only where its second half runs is.
            if (seen == null and p.state == #unknown and not p.doubt) {
              switch (p.definitive) {
                case (?w) { if (w != "too old") await* pullOnce(p) };
                case null {}
              };
            };
          };
        };
        var waiting = false;
        for (pid in r.pulls.values()) {
          switch (pullOf(pid).state) {
            case (#credited _ or #failed _) {};
            case _ waiting := true;
          };
        };
        if (not waiting) commit(r); // synchronous, after the last await
      };
      if (r.stage != #pulling) {
        for (lid in r.legs.values()) {
          switch (Map.get(legs, Nat.compare, lid)) {
            case (?g) { if (g.state == #queued or g.state == #unknown) await* payOnce(g) };
            case null {};
          };
        };
        var open = false;
        for (lid in r.legs.values()) {
          switch (Map.get(legs, Nat.compare, lid)) {
            case (?g) { switch (g.state) {
              case (#paid _ or #settled _ or #claim _ or #returned) {};
              case _ open := true;
            } };
            case null {};
          };
        };
        if (not open and r.stage == #committed) r.stage := #done;
      };
    } catch (e) { r.result := "advance: " # Error.message(e) };
    r.busyUntil := 0;
    // what the row left for the timers: a payout to retry, a round it joined, a price it moved
    for (lid in r.legs.values()) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) { if (legActionable(g)) legHint := true };
        case null {};
      };
    };
    kick<system>();
  };

  /// The reply to an entry whose row was refused because its payment did not arrive, when nothing is held for the
  /// caller (no leg): an error with the ledger's reason. A row with a refund leg keeps its receipt, which says where.
  func notPaid(r : Row) : ?Text {
    let refusal = switch (r.stage) {
      case (#refused t) t;
      case _ return null;
    };
    if (r.legs.size() > 0) return null;
    for (pid in r.pulls.values()) {
      switch (Map.get(pulls, Nat.compare, pid)) {
        case (?p) { switch (p.state) {
          case (#failed why) return ?("payment did not arrive: " # why);
          case _ {}
        } };
        case null {};
      };
    };
    // a row forgotten at commit (it moved no money) carries the reply in its refusal; its pulls are gone.
    switch (Map.get(rows, Nat.compare, r.id)) {
      case null ?refusal;
      case (?_) null;
    };
  };
  func entryReply(r : Row) : { #ok : Receipt; #err : Text } {
    switch (notPaid(r)) {
      case (?e) #err(RC.coded(e));
      case null #ok(receipt(r));
    };
  };

  /// Option 3b: before anything is written, the caller's allowance to the exchange and balance are read on each
  /// ledger the entry pulls from, all calls started at once, and the request is refused when either is below the
  /// amount plus the ledger fee, or cannot be read. An expired allowance counts as none.
  func payable(needs0 : [(Principal, Account, Nat)]) : async* ?Text {
    // one check per token and account: two pulls of one token (a pool fee in a token of the pool) need both amounts
    // and both ledger fees
    let needs = List.empty<(Principal, Account, Nat, Nat)>();
    for ((tok, from, amount) in needs0.values()) {
      let ?t = Map.get(tokens, Principal.compare, tok) else return ?"token not listed";
      switch (List.findIndex<(Principal, Account, Nat, Nat)>(needs, func(n) { n.0 == tok and n.1 == from })) {
        case (?i) { let n = List.at(needs, i); List.put(needs, i, (tok, from, n.2 + amount, n.3 + t.fee)) };
        case null List.add(needs, (tok, from, amount, t.fee));
      };
    };
    let reads = List.empty<(Text, Nat, async { allowance : Nat; expires_at : ?Nat64 }, async Nat)>();
    for ((tok, from, amount, fees) in List.values(needs)) {
      let ?t = Map.get(tokens, Principal.compare, tok) else return ?"token not listed";
      let l = L.actorOf(tok);
      try {
        let fa = (with timeout = timeoutSec()) l.icrc2_allowance({ account = from; spender = main() });
        let fb = (with timeout = timeoutSec()) l.icrc1_balance_of(from);
        List.add(reads, (t.symbol, amount + fees, fa, fb));
      } catch (_) { return ?"token busy, try again" };
    };
    for ((sym, need, fa, fb) in List.values(reads)) {
      let a = try { await fa } catch (e) {
        return ?("could not read the allowance on " # sym # ": " # Error.message(e));
      };
      let b = try { await fb } catch (e) { return ?("could not read the balance on " # sym # ": " # Error.message(e)) };
      let have = switch (a.expires_at) {
        case (?x) { if (x <= now()) 0 else a.allowance };
        case null a.allowance;
      };
      if (have < need) return ?("allowance on " # sym # " is " # Nat.toText(have) # ", below amount + fee " # Nat.toText(need));
      if (b < need) return ?("balance on " # sym # " is " # Nat.toText(b) # ", below amount + fee " # Nat.toText(need));
    };
    null;
  };

  /// Removes a row that moved no money, with its pulls (all final and failed). Its ids are not reused.
  func forget(r : Row) {
    for (pid in r.pulls.values()) { Map.remove(pulls, Nat.compare, pid); Map.remove(openPulls, Nat.compare, pid) };
    opDropRow(r);
    Map.remove(rows, Nat.compare, r.id);
    forgottenCount += 1;
  };

  /// Commit: one synchronous step. Every check is here, after the last await.
  func commit(r : Row) {
    let cl = List.empty<(Principal, Nat)>();
    var allOk = true;
    for (pid in r.pulls.values()) {
      let p = pullOf(pid);
      switch (p.state) {
        case (#credited _) List.add(cl, (p.token, p.amount));
        case _ allOk := false;
      };
    };
    let credited = List.toArray(cl);
    // Refund helper: everything credited goes back to the caller.
    func refundAll(why : Text) {
      for ((tok, amt) in credited.values()) {
        subFrom(escrow, tok, amt);
        addLeg(r, tok, r.caller, backTo(r, tok), amt, "refund");
      };
      r.stage := #refused(why);
    };
    if (not allOk) {
      refundAll("payment did not arrive");
      Map.remove(increaseOf, Nat.compare, r.id);
      Map.remove(openFees, Nat.compare, r.id);
      launchFeeRefused(r);
      standingRefused(r);
      // a request that moved no money leaves nothing: every pull failed on the doubt rule's proof that it
      // moved nothing, none was credited, no leg was written (a launch-fee row stays: its launch names it).
      if (credited.size() == 0 and r.legs.size() == 0 and (switch (r.kind) {
        case (#launchFee _) false;
        case _ true;
      })) {
        // The entry still replies from this row once it is forgotten: the reply goes into its refusal first.
        switch (notPaid(r)) {
          case (?why) r.stage := #refused(why);
          case null {}
        };
        forget(r);
      };
      return;
    };
    switch (r.kind) {
      case (#swap(q)) commitSwap(r, q, refundAll);
      case (#add(q)) commitAdd(r, q, refundAll);
      // a standing order's placement: its pulled input becomes the order's escrow.
      case (#exit { position; what }) {
        if (what == STANDING_PLACE) commitStanding(r, position, refundAll) else r.stage := #committed;
      };
      case (#launchFee id) commitLaunchFee(r, id, refundAll);
      case (#launchBuy q) commitLaunchBuy(r, q, refundAll);
      case (#launchSell q) commitLaunchSell(r, q, refundAll);
    };
  };

  // ── Swaps ──────────────────────────────────────────────────────────────────────────

  type Hop = { rec : PoolRec; plan : P.Plan; tokenIn : Principal; tokenOut : Principal };

  /// Plans a route against current state. Pure: writes nothing.
  func planRoute(tokenIn : Principal, amountIn : Nat, route : [Nat], limit : ?Nat) : {
    #ok : ([Hop], Nat, [(Principal, Nat)]);
    #err : Text;
  } {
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
      let lim = switch (limit) {
        case (?l) { if (i == 0) l else extreme(z) };
        case null extreme(z);
      };
      switch (P.planSwap(rec.pool, z, amt, lim, settings.tickCap)) {
        case (#err e) return #err("pool " # Nat.toText(pid) # ": " # e);
        case (#ok pl) {
          let used = P.planIn(pl);
          if (used < amt) leftovers := Array.concat(leftovers, [(tok, amt - used : Nat)]);
          let out = P.planOut(pl);
          let tOut = if (z) rec.token1 else rec.token0;
          hops := Array.concat(hops, [{ rec; plan = pl; tokenIn = tok; tokenOut = tOut }]);
          tok := tOut;
          amt := out;
        };
      };
      i += 1;
    };
    #ok((hops, amt, leftovers));
  };

  func extreme(z : Bool) : Nat { if (z) TM.MIN_SQRT_RATIO + 1 else TM.MAX_SQRT_RATIO - 1 };

  func tokenOpen(t : Principal) : ?Text {
    switch (Map.get(tokens, Principal.compare, t)) {
      case null ?"token not listed";
      case (?i) {
        if (i.delisted) ?"token delisted" else if (i.breaker) ?("token stopped: " # i.breakerReason) else null;
      };
    };
  };

  func poolStopped(pid : Nat) : ?Text {
    switch (Map.get(poolBreakers, Nat.compare, pid)) {
      case (?w) ?("pool stopped: " # w);
      case null null;
    };
  };

  func commitSwap(r : Row, q : SwapReq, refundAll : Text -> ()) {
    if (paused) return refundAll("trading paused");
    if (now() > q.deadline) return refundAll("deadline passed");
    for (pid in q.route.values()) {
      switch (Map.get(pools, Nat.compare, pid)) {
        case (?rec) {
          switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) {
            case (null, null) {};
            case (?e, _) return refundAll(e);
            case (_, ?e) return refundAll(e);
          };
          switch (poolStopped(pid)) {
            case (?e) return refundAll(e);
            case null {}
          };
        };
        case null return refundAll("no pool");
      };
    };
    switch (planRoute(q.tokenIn, q.amountIn, q.route, q.sqrtPriceLimitX96)) {
      case (#err e) refundAll(e);
      case (#ok((hops, out, leftovers))) {
        if (hops[hops.size() - 1].tokenOut != q.tokenOut) return refundAll("route ends in another token");
        // Nothing to fill: refuse and write nothing (a swap through a price range with no liquidity
        // would otherwise move the price for free and get all its input back).
        if (out == 0) return refundAll("nothing to fill at this price");
        // a large order, or an instant swap past the open round's band, joins its first pool's round; a small
        // swap going an open round's way waits for the round after it.
        switch (if (forceRound) #round else lane(hops)) {
          case (#instant) {};
          case (#round) {
            switch (joinRound(r, hops[0].rec.pool, hops[0].plan.zeroForOne, q.amountIn, routeDue(q.route) + 1)) {
              case (?e) return refundAll(e);
              case null {};
            };
            meterCommit := Prim.performanceCounter(0);
            if (meterCommit > meterCommitMax) meterCommitMax := meterCommit;
            return;
          };
          case (#wait) {
            switch (waitRound(r, q, hops[0].rec.pool, hops[0].plan.zeroForOne)) {
              case (?e) return refundAll(e);
              case null {};
            };
            meterCommit := Prim.performanceCounter(0);
            if (meterCommit > meterCommitMax) meterCommitMax := meterCommit;
            return;
          };
        };
        if (out < q.minOut) return refundAll("output below your minimum");
        if (out <= ledgerFee(q.tokenOut)) return refundAll(BELOW_OUT_MSG);
        for (h in hops.values()) {
          let reserveOut = if (h.plan.zeroForOne) h.rec.pool.reserve1 else h.rec.pool.reserve0;
          if (P.planOut(h.plan) > reserveOut) return refundAll("pool reserves short");
          let reserveIn = if (h.plan.zeroForOne) h.rec.pool.reserve0 else h.rec.pool.reserve1;
          if (reserveIn + P.planIn(h.plan) >= P.RESERVE_CAP) return refundAll("pool at its reserve cap");
        };
        // All checks passed: write everything.
        for (h in hops.values()) { if (not applyCounted(h.rec.pool, h.plan, r.id)) Runtime.trap("apply after check") };
        subFrom(escrow, q.tokenIn, q.amountIn);
        addLeg(r, q.tokenOut, r.caller, q.to, out, "swap output");
        for ((tok, amt) in leftovers.values()) {
          // Unused input of the first hop is still escrow; unused intermediate output came out of a pool.
          addLeg(r, tok, r.caller, backTo(r, tok), amt, "unfilled part");
        };
        r.result := "out " # Nat.toText(out) # unfilledText(leftovers);
        r.stage := #committed;
        meterCommit := Prim.performanceCounter(0);
        if (meterCommit > meterCommitMax) meterCommitMax := meterCommit;
      };
    };
  };

  /// Position caps the DAO set for single owners (dao_set_position_cap, function 1209); an owner without one has
  /// maxPositionsPerOwner.
  let ownerCap = Map.empty<Principal, Nat>();
  /// The largest cap the DAO may set for one owner. Every read over one owner's positions is paged (myPositions) and
  /// ownedCount is a set's size, measured at this many positions (test/py/a58_cap.py).
  let POSITION_CAP_MAX = 100_000;
  func capOf(owner : Principal) : Nat {
    switch (Map.get(ownerCap, Principal.compare, owner)) {
      case (?c) c;
      case null settings.maxPositionsPerOwner;
    };
  };
  func ownedCount(owner : Principal) : Nat {
    switch (Map.get(ownerPositions, Principal.compare, owner)) {
      case (?s) Set.size(s);
      case null 0;
    };
  };

  /// A new position: filed under its owner, with what its mint used.
  func own(owner : Principal, id : Nat, put0 : Nat, put1 : Nat) {
    let s = switch (Map.get(ownerPositions, Principal.compare, owner)) {
      case (?s) s;
      case null { let s = Set.empty<Nat>(); Map.add(ownerPositions, Principal.compare, owner, s); s };
    };
    Set.add(s, Nat.compare, id);
    Map.add(positionBasis, Nat.compare, id, { var put0; var put1; var back0 = 0; var back1 = 0; var fees0Paid = 0; var fees1Paid = 0 });
  };

  /// A position dropped by its last remove.
  func disown(owner : Principal, id : Nat) {
    switch (Map.get(ownerPositions, Principal.compare, owner)) {
      case (?s) {
        Set.remove(s, Nat.compare, id);
        if (Set.size(s) == 0) Map.remove(ownerPositions, Principal.compare, owner);
      };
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
    let g = switch (Map.get(activity, Nat.compare, pid)) {
      case (?g) g;
      case null { let g = newRings(t); Map.add(activity, Nat.compare, pid, g); g };
    };
    func put(b : Bucket, start : Nat64) {
      if (b.start != start) { b.start := start; b.in0 := 0; b.in1 := 0; b.lpFee0 := 0; b.lpFee1 := 0 };
      b.in0 += in0;
      b.in1 += in1;
      b.lpFee0 += fee0;
      b.lpFee1 += fee1;
    };
    let h = t / HOUR_NS;
    let d = t / DAY_NS;
    put(g.hours[Nat64.toNat(h % 24)], h * HOUR_NS);
    put(g.days[Nat64.toNat(d % 30)], d * DAY_NS);
  };

  /// P.applySwap, with the step noted in the pool's activity.
  func applyCounted(p : P.Pool, pl : P.Plan, row : Nat) : Bool {
    let (l0, l1) = (p.lpFeesPaid0, p.lpFeesPaid1);
    noteMove(p);
    if (not P.applySwap(p, pl)) return false;
    let n = P.planIn(pl);
    let (in0, in1) = if (pl.zeroForOne) (n, 0) else (0, n);
    noteSwap(p.id, in0, in1, p.lpFeesPaid0 - l0 : Nat, p.lpFeesPaid1 - l1 : Nat);
    logStep(p, #swap, row, pl.zeroForOne, pl.amount0, pl.amount1, in0, in1, p.lpFeesPaid0 - l0 : Nat, p.lpFeesPaid1 - l1 : Nat);
    true;
  };

  /// A step into the kept log and the open candles: the pool's state after it.
  func logStep(p : P.Pool, kind : { #swap; #round }, row : Nat, z : Bool, a0 : Int, a1 : Int, in0 : Nat, in1 : Nat, fee0 : Nat, fee1 : Nat) {
    let st : H.Step = {
      kind;
      pool = p.id;
      row;
      time = now();
      zeroForOne = z;
      amount0 = a0;
      amount1 = a1;
      sqrtPriceX96 = p.sqrtPriceX96;
      tick = p.tick;
      liquidity = p.liquidity;
      in0;
      in1;
      fee0;
      fee1;
      reserve0 = p.reserve0;
      reserve1 = p.reserve1;
    };
    ignore H.putStep(swapLog, st);
    H.candleStep(candleLog, openCandles, st, #hour);
    H.candleStep(candleLog, openCandles, st, #day);
  };

  /// Price move in basis points between two sqrt prices (price = sqrt^2).
  func moveBps(a : Nat, b : Nat) : Nat {
    let pa = a * a;
    let pb = b * b;
    if (pa == 0) return 10_000;
    ((if (pb > pa) pb - pa else pa - pb : Nat) * 10_000) / pa;
  };

  type Lane = { #instant; #round; #wait };

  /// A large order (S.Rounds): its output on this hop's pool is at least roundEntryBps of what the pool holds of the
  /// coin taken out (the pool's reserve of it: every position, in range or not).
  func isLarge(h : Hop) : Bool {
    let held = if (h.plan.zeroForOne) h.rec.pool.reserve1 else h.rec.pool.reserve0;
    held > 0 and P.planOut(h.plan) * 10_000 >= held * roundsSet.roundEntryBps;
  };

  /// Which lane a swap takes. Large (its output on the first pool is at least roundEntryBps of that pool's reserve of
  /// the coin taken out, isLarge): the first pool's open round. Otherwise, for every pool on the route with an open
  /// round: a swap going a way that round has had waits for the round after it; a swap the other way that would take
  /// the pool further than instantCapBps from the round's opening price joins the first pool's open round. Otherwise
  /// instant. Pure: reads only.
  func lane(hops : [Hop]) : Lane {
    if (isLarge(hops[0])) return #round;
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
    if (past) #round else #instant;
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
              if (x == rd.pool) {
                let n = roundNet(rec.pool.fee, grossOf(r, q));
                if (q.tokenIn == rec.token0) fl.n0 += n else fl.n1 += n;
              };
            };
            case _ {};
          };
        };
        case null {};
      };
    };
    markWay(rd, fl);
    fl;
  };

  func flowView(rd : RoundRec) : RoundFlow {
    switch (Map.get(flows, Nat.compare, rd.pool)) {
      case (?fl) fl;
      case null flowFromOrders(rd);
    };
  };

  func flowStored(rd : RoundRec) : RoundFlow {
    switch (Map.get(flows, Nat.compare, rd.pool)) {
      case (?fl) fl;
      case null { let fl = flowFromOrders(rd); Map.add(flows, Nat.compare, rd.pool, fl); fl };
    };
  };

  /// The latest due time of the open rounds on a route's pools after the first (0 when none).
  func routeDue(route : [Nat]) : Nat64 {
    var due : Nat64 = 0;
    var i = 1;
    while (i < route.size()) {
      switch (Map.get(rounds, Nat.compare, route[i])) {
        case (?rd) { if (rd.dueAt > due) due := rd.dueAt };
        case null {};
      };
      i += 1;
    };
    due;
  };

  /// Joins the open round of pool p, opening it when there is none, due no earlier than dueMin.
  func joinRound(r : Row, p : P.Pool, z : Bool, gross : Nat, dueMin : Nat64) : ?Text {
    let rd = switch (Map.get(rounds, Nat.compare, p.id)) {
      case (?x) x;
      case null {
        let x : RoundRec = {
          pool = p.id;
          openSqrt = p.sqrtPriceX96;
          dueAt = Nat64.max(now() + Nat64.fromNat(settings.roundSec * 1_000_000_000), dueMin);
          orders = List.empty<Nat>();
        };
        Map.add(rounds, Nat.compare, p.id, x);
        Map.add(flows, Nat.compare, p.id, { var n0 = 0; var n1 = 0; var way0 = false; var way1 = false });
        x;
      };
    };
    if (List.size(rd.orders) >= settings.maxOrdersPerRound) return ?"the next round is full, try again after it clears";
    let fl = flowStored(rd);
    List.add(rd.orders, r.id);
    if (z) fl.n0 += roundNet(p.fee, gross) else fl.n1 += roundNet(p.fee, gross);
    markWay(rd, fl);
    r.stage := #inRound(p.id);
    r.result := "in the round of pool " # Nat.toText(p.id) # ", clears at " # Nat64.toText(rd.dueAt);
    null;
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
        null;
      };
      case null joinRound(r, p, z, q.amountIn, routeDue(q.route) + 1);
    };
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
        case (?r) {
          switch (r.kind) {
            case (#swap q) { let d = routeDue(q.route); if (d >= due) due := d + 1 };
            case _ {}
          };
        };
        case null {};
      };
    };
    let rd : RoundRec = { pool = pid; openSqrt = rec.pool.sqrtPriceX96; dueAt = due; orders = w };
    Map.add(rounds, Nat.compare, pid, rd);
    Map.add(flows, Nat.compare, pid, flowFromOrders(rd));
    for (id in List.values(w)) {
      switch (Map.get(rows, Nat.compare, id)) {
        case (?r) {
          switch (r.stage) {
            case (#inRound x) {
              if (x == pid) r.result := "in the round of pool " # Nat.toText(pid) # ", clears at " # Nat64.toText(due);
            };
            case _ {};
          };
        };
        case null {};
      };
    };
  };

  public type SwapArgs = {
    tokenIn : Principal;
    amountIn : Nat;
    route : [Nat];
    tokenOut : Principal;
    minOut : Nat;
    sqrtPriceLimitX96 : ?Nat;
    deadlineSec : ?Nat;
    to : ?Account;
    fromSubaccount : ?Blob;
    /// the caller's key for this operation: a repeat with the same key gets the first reply
    opId : ?Blob;
  };
  /// `status` and `outcome` are the typed forms of `stage` and `result` (docs/DESIGN.md §2, "Replies"). Both are
  /// options: a variant case a client does not know decodes to null there, so cases can be added afterwards.
  public type Receipt = {
    row : Nat;
    stage : Text;
    result : Text;
    legs : [LegView];
    compacted : ?{ chainIndex : Nat };
    status : ?Stage;
    outcome : ?OutcomeView;
  };
  public type LegView = { id : Nat; token : Principal; amount : Nat; to : Account; state : Text; why : Text; status : ?LegState };
  public type RefuseCode = RC.RefuseCode;
  public type Outcome = {
    #added : { position : Nat; liquidity : Nat; used0 : Nat; used1 : Nat };
    #removed : { position : Nat; liquidity : Nat; amount0 : Nat; amount1 : Nat; fees0 : Nat; fees1 : Nat };
    #collected : { position : Nat; fees0 : Nat; fees1 : Nat };
    #swapped : { tokenIn : Principal; amountIn : Nat; tokenOut : Principal; amountOut : Nat };
    #refused : RefuseCode;
  };
  /// The outcome of each committed add, removal and fee collection, written in its commit; removed with its row.
  /// A swap's outcome is read from its legs; a refused row's from its refusal.
  let outcomes = Map.empty<Nat, Outcome>();
  /// A receipt's outcome: the stored outcomes, and a position's transfer (acceptPosition), whose rows keep it in
  /// transferOutcomes beside outcomes. An older reader decodes #transferred as null (the outcome is an opt).
  public type OutcomeView = {
    #added : { position : Nat; liquidity : Nat; used0 : Nat; used1 : Nat };
    #removed : { position : Nat; liquidity : Nat; amount0 : Nat; amount1 : Nat; fees0 : Nat; fees1 : Nat };
    #collected : { position : Nat; fees0 : Nat; fees1 : Nat };
    #swapped : { tokenIn : Principal; amountIn : Nat; tokenOut : Principal; amountOut : Nat };
    #refused : RefuseCode;
    #transferred : { position : Nat; from : Principal; to : Principal };
  };
  let transferOutcomes = Map.empty<Nat, { position : Nat; from : Principal; to : Principal }>();

  // ── Operation ids (docs/DESIGN.md §2, "Exactly once") ──
  /// A caller's key for one operation: a second call with the same key does nothing new and gets the first call's
  /// reply. Kept while the operation's row (or, for takeClaim, the claim's row) is kept.
  public type OpRef = { #row : Nat; #leg : Nat };
  let opIds = Map.empty<Text, OpRef>();
  let opOfRow = Map.empty<Nat, Text>();
  let opOfLeg = Map.empty<Nat, [Text]>();
  let OPID_MSG = "an opId is 1 to 32 bytes";
  let OPID_OTHER_MSG = "this opId was used by another kind of call";
  func opOk(op : ?Blob) : Bool {
    switch op {
      case (?b) b.size() >= 1 and b.size() <= 32;
      case null true;
    };
  };
  func opKey(caller : Principal, b : Blob) : Text { Principal.toText(caller) # "/" # hex(b) };
  func opFind(caller : Principal, op : ?Blob) : ?OpRef {
    let ?b = op else return null;
    Map.get(opIds, Text.compare, opKey(caller, b));
  };
  func opBindRow(caller : Principal, op : ?Blob, row : Nat) {
    let ?b = op else return;
    let k = opKey(caller, b);
    Map.add(opIds, Text.compare, k, #row row);
    Map.add(opOfRow, Nat.compare, row, k);
  };
  func opBindLeg(caller : Principal, op : ?Blob, leg : Nat) {
    let ?b = op else return;
    let k = opKey(caller, b);
    if (Map.get(opIds, Text.compare, k) != null) return;
    Map.add(opIds, Text.compare, k, #leg leg);
    let was = switch (Map.get(opOfLeg, Nat.compare, leg)) {
      case (?l) l;
      case null [];
    };
    Map.add(opOfLeg, Nat.compare, leg, Array.concat(was, [k]));
  };
  /// A row leaves the journal (compacted or forgotten): its operation id, its claims' ids and its outcome go too.
  func opDropRow(r : Row) {
    switch (Map.take(opOfRow, Nat.compare, r.id)) {
      case (?k) Map.remove(opIds, Text.compare, k);
      case null {};
    };
    for (lid in r.legs.values()) {
      switch (Map.take(opOfLeg, Nat.compare, lid)) {
        case (?ks) { for (k in ks.values()) Map.remove(opIds, Text.compare, k) };
        case null {};
      };
    };
    Map.remove(outcomes, Nat.compare, r.id);
    Map.remove(transferOutcomes, Nat.compare, r.id);
  };
  /// The reply of the call that made row `id`, for a repeat with the same opId.
  func opReplay(id : Nat) : { #ok : Receipt; #err : Text } {
    switch (Map.get(rows, Nat.compare, id)) {
      case (?r) entryReply(r);
      case null #err(RC.coded("no row " # Nat.toText(id)));
    };
  };
  /// The same reply without a call: the receipt of the operation `opId` of `caller`, while its row is kept.
  public query func getByOp(caller : Principal, opId : Blob) : async ?Receipt {
    switch (Map.get(opIds, Text.compare, opKey(caller, opId))) {
      case (?#row id) { switch (Map.get(rows, Nat.compare, id)) { case (?r) ?receipt(r); case null null } };
      case (?#leg l) {
        switch (Map.get(legs, Nat.compare, l)) {
          case (?g) { switch (Map.get(rows, Nat.compare, g.row)) { case (?r) ?receipt(r); case null null } };
          case null null;
        };
      };
      case null null;
    };
  };

  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {
    if (not opOk(a.opId)) return #err(RC.coded(OPID_MSG));
    switch (opFind(caller, a.opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    switch (B.first([(B.amount(a.amountIn), B.AMOUNT_MSG), (B.amount(a.minOut), B.AMOUNT_MSG), (B.ids(a.route), B.ID_MSG), (B.optSqrtPrice(a.sqrtPriceLimitX96), B.PRICE_MSG), (B.deadline(a.deadlineSec), B.DEADLINE_MSG)])) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    if (not subOk(a.fromSubaccount) or not acctOk(a.to)) return #err(RC.coded(SUB_MSG));
    if (paused) return #err(RC.coded("trading paused"));
    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));
    if (a.amountIn == 0) return #err(RC.coded("amount is zero"));
    if (a.amountIn <= ledgerFee(a.tokenIn)) return #err(RC.coded(BELOW_IN_MSG));
    switch (tokenOpen(a.tokenIn)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    switch (tokenOpen(a.tokenOut)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    // The route: the one given, or the best one found now (fixed in the row; re-planned at commit).
    let route = if (a.route.size() > 0) a.route else {
      let r = search(a.tokenIn, a.amountIn, a.tokenOut, ROUTE_BUDGET);
      switch (r.best) {
        case (?(rt, _)) rt;
        case null return #err(RC.coded(if (r.complete) "no route" else "no route found within the search budget: name a route, or swap a smaller amount"));
      };
    };
    for (pid in route.values()) { switch (poolStopped(pid)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    } };
    // Plan first (pure), so a request that cannot work never pulls anything.
    switch (planRoute(a.tokenIn, a.amountIn, route, a.sqrtPriceLimitX96)) {
      case (#err e) return #err(RC.coded(e));
      case (#ok((hops, out, _))) {
        if (hops[hops.size() - 1].tokenOut != a.tokenOut) return #err(RC.coded("route ends in another token"));
        if (out == 0) return #err(RC.coded("nothing to fill at this price"));
        if (out <= ledgerFee(a.tokenOut)) return #err(RC.coded(BELOW_OUT_MSG));
        let instant = switch (lane(hops)) {
          case (#instant) true;
          case _ false;
        };
        if (out < a.minOut and instant) return #err(RC.coded("output below your minimum (quote " # Nat.toText(out) # ")"));
      };
    };
    meterEntry := Prim.performanceCounter(0);
    if (meterEntry > meterEntryMax) meterEntryMax := meterEntry;
    let ?t = Map.get(tokens, Principal.compare, a.tokenIn) else return #err(RC.coded("token not listed"));
    if (t.inFlight >= settings.maxInFlightPerToken) return #err(RC.coded("token busy, try again"));
    switch (await* payable([(a.tokenIn, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn)])) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    // The checks that guard writing, again after the reads.
    if (paused) return #err(RC.coded("trading paused"));
    switch (tokenOpen(a.tokenIn)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    switch (tokenOpen(a.tokenOut)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    if (t.inFlight >= settings.maxInFlightPerToken) return #err(RC.coded("token busy, try again"));
    let deadline = now() + Nat64.fromNat(Nat.min(switch (a.deadlineSec) {
      case (?d) d;
      case null settings.defaultDeadlineSec;
    }, 86_400) * 1_000_000_000);
    // a repeat that arrived while the first call awaited: one row per opId
    switch (opFind(caller, a.opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    let r = newRow(caller, #swap({ tokenIn = a.tokenIn; amountIn = a.amountIn; route; tokenOut = a.tokenOut; minOut = a.minOut; sqrtPriceLimitX96 = a.sqrtPriceLimitX96; deadline; to = switch (a.to) {
      case (?x) x;
      case null { { owner = caller; subaccount = null } }
    } }));
    opBindRow(caller, a.opId, r.id);
    ignore newPull(r, a.tokenIn, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn);
    await* advance(r);
    entryReply(r);
  };

  // ── Routing: every path of at most three pools through the hub tokens ────────────

  let ALL_FEES : [Nat] = [500, 3000, 10000];

  func pairPools(a : Principal, b : Principal) : [Nat] { poolsBetween(a, b) };

  func poolsBetween(a : Principal, b : Principal) : [Nat] {
    let (x, y) = if (Principal.compare(a, b) == #less) (a, b) else (b, a);
    Array.filterMap<Nat, Nat>(ALL_FEES, func(f) { Map.get(pairs, Text.compare, pairKey(x, y, f)) });
  };

  /// Candidate routes in a fixed order: direct, one hub, two hubs.
  func candidates(tin : Principal, tout : Principal) : [[Nat]] {
    // a stopped pool is never a candidate.
    func poolsBetween(a : Principal, b : Principal) : [Nat] {
      Array.filter<Nat>(pairPools(a, b), func(id) { poolStopped(id) == null });
    };
    // a pool under routeMinUsd is a candidate only on its own (a direct trade), never a hop of a longer route
    let memo = Map.empty<Principal, ?UsdPrice>();
    func hops(a : Principal, b : Principal) : [Nat] {
      Array.filter<Nat>(poolsBetween(a, b), func(id) { not thinPool(id, memo) });
    };
    let out = List.empty<[Nat]>();
    for (p in poolsBetween(tin, tout).values()) List.add(out, [p]);
    let hubs = Array.filter<Principal>(settings.hubs, func(h) { h != tin and h != tout });
    for (h in hubs.values()) {
      for (p1 in hops(tin, h).values()) { for (p2 in hops(h, tout).values()) List.add(out, [p1, p2]) };
    };
    for (h1 in hubs.values()) {
      for (h2 in hubs.values()) {
        if (h1 != h2) {
          for (p1 in hops(tin, h1).values()) {
            for (p2 in hops(h1, h2).values()) {
              for (p3 in hops(h2, tout).values()) List.add(out, [p1, p2, p3]);
            };
          };
        };
      };
    };
    List.toArray(out);
  };

  /// Instructions the route search may use: 15 B in an update message (37.5% of the 40 B limit), and the same share
  /// of the 5 B query limit in the bestRoute query.
  let ROUTE_BUDGET : Nat64 = 15_000_000_000;
  let ROUTE_BUDGET_QUERY : Nat64 = 1_875_000_000;
  /// A bound on the instructions an exact plan uses per hop and per tick it may cross. The measured cost is 260,000
  /// to 280,000.
  let PLAN_TICK_COST : Nat64 = 400_000;

  /// The output of a route if every hop's input stayed within its pool's current tick at the pool's current
  /// liquidity: one constant-cost step per hop, with no tick walk. It orders candidates and never prices a trade.
  func estimate(tin : Principal, amt : Nat, route : [Nat]) : Nat {
    var tok = tin;
    var a = amt;
    for (pid in route.values()) {
      let ?rec = Map.get(pools, Nat.compare, pid) else return 0;
      let z = if (tok == rec.token0) true else if (tok == rec.token1) false else return 0;
      let p = rec.pool;
      let net = a * (1_000_000 - p.fee : Nat) / 1_000_000;
      let ?next = SP.getNextSqrtPriceFromInput(p.sqrtPriceX96, p.liquidity, net, z) else return 0;
      let out = if (z) SP.getAmount1Delta(next, p.sqrtPriceX96, p.liquidity, false) else SP.getAmount0Delta(p.sqrtPriceX96, next, p.liquidity, false);
      let ?o = out else return 0;
      a := o;
      tok := if (z) rec.token1 else rec.token0;
    };
    a;
  };

  public type RouteSearch = { best : ?([Nat], Nat); shortlist : [[Nat]]; complete : Bool };

  /// The route search. Every candidate is ranked by its estimate (ties: the earlier candidate); the best routePlans
  /// of them are planned exactly, in candidate order, and the plan with the most output is chosen (ties: fewer
  /// pools, then the earlier candidate). Before each exact plan the instruction counter is read, and the search
  /// stops when that plan could take it past the budget; complete is false when it stopped.
  func search(tin : Principal, amt : Nat, tout : Principal, budget : Nat64) : RouteSearch {
    let cands = candidates(tin, tout);
    let scored = Prim.Array_tabulate<(Nat, Nat)>(cands.size(), func(i) { (i, estimate(tin, amt, cands[i])) });
    let ranked = Array.sort<(Nat, Nat)>(scored, func(a, b) { if (a.1 > b.1) #less else if (a.1 < b.1) #greater else Nat.compare(a.0, b.0) });
    let k = Nat.min(routePlans, ranked.size());
    let picked = Array.sort<Nat>(Prim.Array_tabulate<Nat>(k, func(j) { ranked[j].0 }), Nat.compare);
    let shortlist = Array.map<Nat, [Nat]>(picked, func(i) { cands[i] });
    var top : ?([Nat], Nat) = null;
    var complete = true;
    label plans for (rt in shortlist.values()) {
      let next = Nat64.fromNat(rt.size() * (settings.tickCap + 1)) * PLAN_TICK_COST;
      if (Prim.performanceCounter(0) + next > budget) {
        complete := false;
        break plans;
      };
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
    { best = top; shortlist; complete };
  };

  /// The route an unrouted swap of this size would take now, with the shortlist the search planned. complete is
  /// false when the query's budget stopped the search; a swap's own search has the larger update budget.
  public shared query ({ caller }) func bestRoute(tokenIn : Principal, amountIn : Nat, tokenOut : Principal) : async ?{
    route : [Nat];
    out : Nat;
    shortlist : [[Nat]];
    complete : Bool;
  } {
    heavyRead(caller);
    bestRouteRead(tokenIn, amountIn, tokenOut);
  };
  func bestRouteRead(tokenIn : Principal, amountIn : Nat, tokenOut : Principal) : ?{
    route : [Nat];
    out : Nat;
    shortlist : [[Nat]];
    complete : Bool;
  } {
    if (not B.amount(amountIn)) return null;
    let r = search(tokenIn, amountIn, tokenOut, ROUTE_BUDGET_QUERY);
    switch (r.best) {
      case (?(rt, o)) ?{ route = rt; out = o; shortlist = r.shortlist; complete = r.complete };
      case null null;
    };
  };

  /// The route search's settings: the plan count, its pending value, and the two budgets.
  public query func getRouteSettings() : async { routePlans : Nat; pending : ?Nat; budget : Nat64; queryBudget : Nat64 } {
    { routePlans; pending = pendingRoutePlans; budget = ROUTE_BUDGET; queryBudget = ROUTE_BUDGET_QUERY };
  };
  public shared query ({ caller }) func routeCandidates(tokenIn : Principal, tokenOut : Principal) : async [[Nat]] {
    heavyRead(caller);
    routeCandidatesRead(tokenIn, tokenOut);
  };
  func routeCandidatesRead(tokenIn : Principal, tokenOut : Principal) : [[Nat]] {
    candidates(tokenIn, tokenOut);
  };

  // ── Batch rounds ────────────────────────────────────────────────────────────────────

  /// Cancel a large order before its round clears; the input comes back through the journal.
  /// An exit: no pause check.
  public shared ({ caller }) func cancelOrder(row : Nat) : async { #ok : Receipt; #err : Text } {
    if (not B.id(row)) return #err(RC.coded(B.ID_MSG));
    let ?r = Map.get(rows, Nat.compare, row) else return #err(RC.coded("no order"));
    if (r.caller != caller) return #err(RC.coded("not your order"));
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
    let pid = switch (r.stage) {
      case (#inRound p) p;
      case _ return #err(RC.coded("not waiting in a round"));
    };
    let #swap(q) = r.kind else return #err(RC.coded("not a swap"));
    // Design P: in an open round, and trading not paused, the order takes its fill at the round's clear and its rest
    // comes back right after; in the waiting lane, or while paused, it is cancelled at once
    // The cancel waits for the clear only while the round can clear: not when trading is paused, not
    // when the round cannot clear: a stopped pool (the clear pass skips it) or a round a full period past due (its
    // clear has failed). Then it is immediate, as before design P.
    let clearable = switch (Map.get(rounds, Nat.compare, pid)) {
      case (?rd) poolStopped(pid) == null and now() <= rd.dueAt + Nat64.fromNat(settings.roundSec * 1_000_000_000);
      case null false;
    };
    if (not paused and clearable) {
      switch (Map.get(rounds, Nat.compare, pid)) {
        case (?rd) {
          if (List.find<Nat>(rd.orders, func(id) { id == row }) != null) {
            Set.add(cancelsAtClear, Nat.compare, row);
            r.result := "cancelled at this round's clear";
            return #ok(receipt(r));
          };
        };
        case null {};
      };
    };
    switch (Map.get(rounds, Nat.compare, pid)) {
      case (?rd) {
        if (List.find<Nat>(rd.orders, func(id) { id == row }) != null) {
          let rest = List.filter<Nat>(rd.orders, func(id) { id != row });
          List.clear(rd.orders);
          for (id in List.values(rest)) List.add(rd.orders, id);
          // The flow and both marks again from the orders left: a cancelled order marks no way.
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
    Set.remove(cancelsAtClear, Nat.compare, row);
    returnRest(r, q, "cancelled");
    await* advance(r);
    #ok(receipt(r));
  };

  /// The smallest output a fill accepts in a round: at least 1, and, when the order gave a price limit, the
  /// amount the fill's input (`input`: what the round takes, its fee included) buys at that price (checked on the
  /// first pool's output). The order's minOut is checked on its output separately.
  func roundFloor(q : SwapReq, zeroForOne : Bool, input : Nat) : Nat {
    switch (q.sqrtPriceLimitX96) {
      case (?l) {
        let lim = if (zeroForOne) (input * l * l) / (U.Q96 * U.Q96) else (input * U.Q96 * U.Q96) / (l * l);
        Nat.max(1, lim);
      };
      case null 1;
    };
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
      switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) {
        case (null, null) {};
        case _ return null;
      };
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
    ?(amt, List.toArray(left));
  };

  type Live = { r : Row; q : SwapReq; z : Bool; g : Nat };

  /// An order leaves its round: what is left of its input comes back whole. An order with earlier fills ends
  /// committed (its outputs are paid); one with none ends refused.
  func returnRest(r : Row, q : SwapReq, why : Text) {
    let left = grossOf(r, q);
    // a standing order's execution: the rest goes back to its order, or out with the order's whole rest.
    let (amount, pay) = switch (standingBack(r, q, left, why)) {
      case (#none) (left, true);
      case (#kept) (0, false);
      case (#out x) (left + x, true);
    };
    if (pay) subFrom(escrow, q.tokenIn, amount);
    switch (Map.take(carries, Nat.compare, r.id)) {
      case (?c) {
        payOut(r, q, 0);
        if (pay) addLeg(r, q.tokenIn, r.caller, backTo(r, q.tokenIn), amount, "unfilled part");
        r.result := carryText(c) # "; " # why # (if (pay) ", the rest returned" else ", the rest kept by its standing order");
        r.stage := #committed;
      };
      case null {
        if (pay) addLeg(r, q.tokenIn, r.caller, backTo(r, q.tokenIn), amount, "refund");
        r.stage := #refused(why);
      };
    };
  };

  /// The order's minOut, prorated to the input a fill uses (rounded up): ceil(minOut * input / amountIn).
  func minShare(q : SwapReq, input : Nat) : Nat {
    if (q.amountIn == 0) q.minOut else (q.minOut * input + q.amountIn - 1) / q.amountIn;
  };

  /// An order's last clear (S.Rounds): what is left of it, g of its input (in escrow), trades as one swap of its own on
  /// its route, the first pool down to the order's own price limit, before the round's batch. Its output joins what
  /// earlier rounds gave it; input the swap cannot take at its price comes back with it. Every check runs before
  /// anything is written; a refused rest comes back whole (returnRest: a fill from earlier rounds is paid, an order
  /// with none is refused).
  func restSwap(r : Row, q : SwapReq, g : Nat) {
    for (pid in q.route.values()) {
      switch (Map.get(pools, Nat.compare, pid)) {
        case (?rec) {
          switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) {
            case (null, null) {};
            case (?e, _) return returnRest(r, q, e);
            case (_, ?e) return returnRest(r, q, e);
          };
          switch (poolStopped(pid)) {
            case (?e) return returnRest(r, q, e);
            case null {}
          };
        };
        case null return returnRest(r, q, "no pool");
      };
    };
    switch (planRoute(q.tokenIn, g, q.route, q.sqrtPriceLimitX96)) {
      case (#err e) returnRest(r, q, "the rest could not trade: " # e);
      case (#ok((hops, out, leftovers))) {
        if (hops[hops.size() - 1].tokenOut != q.tokenOut) return returnRest(r, q, "route ends in another token");
        // planRoute lists the first pool's unused input first; what follows came out of a pool on the way
        let used0 = P.planIn(hops[0].plan);
        let leftIn = g - used0 : Nat;
        let mids = if (leftIn > 0) Array.sliceToArray<(Principal, Nat)>(leftovers, 1, leftovers.size()) else leftovers;
        if (used0 == 0 or out == 0) return returnRest(r, q, "nothing more fills within your price");
        if (out < Nat.max(minShare(q, used0), 1)) return returnRest(r, q, "the rest's output below your minimum");
        if (heldOf(r.id) + out <= ledgerFee(q.tokenOut)) return returnRest(r, q, BELOW_OUT_MSG);
        for (h in hops.values()) {
          let reserveOut = if (h.plan.zeroForOne) h.rec.pool.reserve1 else h.rec.pool.reserve0;
          if (P.planOut(h.plan) > reserveOut) return returnRest(r, q, "pool reserves short");
          let reserveIn = if (h.plan.zeroForOne) h.rec.pool.reserve0 else h.rec.pool.reserve1;
          if (reserveIn + P.planIn(h.plan) >= P.RESERVE_CAP) return returnRest(r, q, "pool at its reserve cap");
        };
        // All checks passed: write everything.
        for (h in hops.values()) { if (not applyCounted(h.rec.pool, h.plan, r.id)) Runtime.trap("apply after check") };
        subFrom(escrow, q.tokenIn, used0);
        for ((tok, amt) in mids.values()) addLeg(r, tok, r.caller, backTo(r, tok), amt, "unfilled part");
        addTo(escrow, q.tokenOut, out);
        Map.add(heldOut, Nat.compare, r.id, heldOf(r.id) + out);
        let c = switch (Map.get(carries, Nat.compare, r.id)) {
          case (?c) c;
          case null { let c : Carry = { var left = 0; var out = 0; var rounds = 0 }; c };
        };
        c.out += out;
        c.rounds += 1;
        c.left := leftIn;
        Map.add(carries, Nat.compare, r.id, c);
        if (leftIn > 0) return returnRest(r, q, "the rest past your price limit");
        Map.remove(carries, Nat.compare, r.id);
        payOut(r, q, 0);
        r.result := "out " # Nat.toText(c.out) # unfilledText(mids) # " (" # carryText(c) # ", the last as its own swap)";
        r.stage := #committed;
        standingFilled(r, 0);
      };
    };
  };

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
                let closed = switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) {
                  case (null, null) null;
                  case (?e, _) ?e;
                  case (_, ?e) ?e;
                };
                switch closed {
                  case (?e) List.add(refunds, (r, q, e));
                  case null {
                    if (now() > q.deadline) List.add(refunds, (r, q, "deadline passed")) else List.add(live, { r; q; z; g = grossOf(r, q) });
                  };
                };
              };
            };
            case _ {};
          };
        };
        case null {};
      };
    };
    // An order at its last clear (S.Rounds.maxRounds): before the batch, what is left of it trades as one swap of its
    // own, in arrival order (restSwap). Nobody shares that swap's price, so joining the round gains nothing from it, and
    // the batch that follows starts from the price it leaves (proof M9 bounds the batch). An order cancelled during
    // this round stays in the batch and its rest comes back at this clear (design P).
    do {
      let stay = List.empty<Live>();
      for (o in List.values(live)) {
        let met = switch (Map.get(carries, Nat.compare, o.r.id)) {
          case (?c) c.rounds;
          case null 0;
        };
        if (met + 1 >= roundsSet.maxRounds and not Set.contains(cancelsAtClear, Nat.compare, o.r.id)) restSwap(o.r, o.q, o.g)
        else List.add(stay, o);
      };
      live := stay;
    };
    // Solve; while some order misses its minimum, the newest such order leaves and the round is solved
    // again (Tachyon's rule). Past the instruction budget, all such orders leave at once.
    var result : ?(R.Result, [(Nat, [(Principal, Nat)])], RoundLeg) = null;
    label fix while (List.size(live) > 0) {
      let arr = List.toArray(live);
      let res = R.solve(p, Array.map<Live, R.Order>(arr, func(o) { { id = o.r.id; zeroForOne = o.z; gross = o.g } }), settings.tickCap);
      let overlay = Map.empty<Nat, P.Pool>();
      func view(id : Nat) : ?P.Pool {
        switch (Map.get(overlay, Nat.compare, id)) {
          case (?s) ?s;
          case null {
            switch (Map.get(pools, Nat.compare, id)) {
              case (?x) { let s = P.scratch(x.pool); Map.add(overlay, Nat.compare, id, s); ?s };
              case null null;
            };
          };
        };
      };
      let finals = List.empty<(Nat, [(Principal, Nat)])>();
      let failing = List.empty<Nat>();
      var k = 0;
      for (o in arr.values()) {
        let fl = res.fills[k];
        let floor = roundFloor(o.q, o.z, o.g - fl.refund : Nat);
        var fin = fl.out;
        var left : [(Principal, Nat)] = [];
        // The order's own floor bounds the payout; the band floor (Round.solve) bounds the round's rate for this fill,
        // whatever the order's floor: no fill clears at a rate below the band's edge.
        var ok = fl.out >= floor and fl.atRate >= fl.bandFloor;
        // Design P: an order that gets nothing only because earlier orders took the band waits whole, in its place.
        let queued = fl.sideA and res.scaled and fl.used == 0;
        if (ok and not queued and o.q.route.size() > 1) {
          let mid = if (o.z) rec.token1 else rec.token0;
          switch (tail(mid, fl.out, Array.sliceToArray<Nat>(o.q.route, 1, o.q.route.size()), view, P.applyScratch)) {
            case (?(f, l)) { fin := f; left := l };
            case null ok := false;
          };
        };
        if (not queued and (not ok or fin < Nat.max(minShare(o.q, o.g - fl.refund : Nat), 1) or fin <= ledgerFee(o.q.tokenOut))) List.add(failing, o.r.id);
        List.add(finals, (fin, left));
        k += 1;
      };
      // The leg as it applies: planned on the pool after the round's fees are credited, since crediting moves
      // the fee growth that the leg carries and records at each tick it crosses.
      let leg = roundLeg(p, res);
      if (not res.consistent or (switch leg {
        case (#bad) true;
        case _ false;
      })) {
        // The engine's plan disagrees with the quotes it was solved on: apply nothing, return every order.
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
    // Apply: refunds, fees, the pool leg, dust, payouts.
    for ((r, q, why) in List.values(refunds)) { Set.remove(cancelsAtClear, Nat.compare, r.id); returnRest(r, q, why) };
    let carried = List.empty<Nat>();
    switch result {
      case null {};
      case (?(res, finals, leg)) {
        let arr = List.toArray(live);
        // What each order uses leaves escrow; its unfilled part stays there for its next round.
        var k0 = 0;
        for (o in arr.values()) { subFrom(escrow, o.q.tokenIn, o.g - res.fills[k0].refund : Nat); k0 += 1 };
        let (lp0, lp1) = (p.lpFeesPaid0, p.lpFeesPaid1);
        P.addFees(p, res.zeroIn, res.feeA);
        P.addFees(p, not res.zeroIn, res.feeB);
        switch (leg) {
          case (#leg pl) { noteMove(p); if (not P.applySwap(p, pl)) Runtime.trap("round leg after check") };
          case (#none or #bad) {};
        };
        P.addFees(p, res.zeroIn, res.dustA);
        P.addFees(p, not res.zeroIn, res.dustB);
        do {
          var in0 = 0;
          var in1 = 0;
          var kk = 0;
          for (o in arr.values()) {
            let fl = res.fills[kk];
            if (o.z) in0 += fl.fee + fl.used else in1 += fl.fee + fl.used;
            kk += 1;
          };
          noteSwap(p.id, in0, in1, p.lpFeesPaid0 - lp0 : Nat, p.lpFeesPaid1 - lp1 : Nat);
          // One log row per cleared round: the pool leg's amounts (zero when the orders met inside the round).
          let (z, a0, a1) = switch (leg) {
            case (#leg pl) (pl.zeroForOne, pl.amount0, pl.amount1);
            case (#none or #bad) (res.zeroIn, 0, 0);
          };
          logStep(p, #round, if (arr.size() > 0) arr[0].r.id else 0, z, a0, a1, in0, in1, p.lpFeesPaid0 - lp0 : Nat, p.lpFeesPaid1 - lp1 : Nat);
        };
        var k = 0;
        for (o in arr.values()) {
          let fl = res.fills[k];
          let (fin0, _) = finals[k];
          let mid = if (o.z) rec.token1 else rec.token0;
          var unfilled : [(Principal, Nat)] = [];
          var fin = fl.out;
          if (o.q.route.size() > 1 and not (fl.sideA and res.scaled and fl.used == 0)) {
            let rest = Array.sliceToArray<Nat>(o.q.route, 1, o.q.route.size());
            func poolOf(id : Nat) : ?P.Pool {
              switch (Map.get(pools, Nat.compare, id)) {
                case (?x) ?x.pool;
                case null null;
              };
            };
            switch (tail(mid, fl.out, rest, poolOf, func(x : P.Pool, y : P.Plan) : Bool { applyCounted(x, y, o.r.id) })) {
              case (?(f, left)) {
                fin := f;
                for ((t, a) in left.values()) addLeg(o.r, t, o.r.caller, backTo(o.r, t), a, "unfilled part");
                unfilled := Array.concat(unfilled, left);
              };
              case null Runtime.trap("round route after check");
            };
            if (fin != fin0) Runtime.trap("round route differs from its check");
          };
          let line = "round rate " # Nat.toText(res.rNum) # "/" # Nat.toText(res.rDen) # ", out " # Nat.toText(fin) # unfilledText(unfilled);
          let c = switch (Map.get(carries, Nat.compare, o.r.id)) {
            case (?c) c;
            case null { let c : Carry = { var left = 0; var out = 0; var rounds = 0 }; c };
          };
          c.out += fin;
          c.rounds += 1;
          if (fl.refund > 0) {
            // The unfilled part waits for this pool's next round; the row stays in the round. The output is held for
            // the row, in escrow, and paid with the rest of its output when the order ends.
            addTo(escrow, o.q.tokenOut, fin);
            Map.add(heldOut, Nat.compare, o.r.id, heldOf(o.r.id) + fin);
            c.left := fl.refund;
            Map.add(carries, Nat.compare, o.r.id, c);
            if (Set.contains(cancelsAtClear, Nat.compare, o.r.id)) {
              // Design P: cancelled while in this round: its fill stands, and its rest comes back whole now.
              Set.remove(cancelsAtClear, Nat.compare, o.r.id);
              returnRest(o.r, o.q, "cancelled");
            } else {
              List.add(carried, o.r.id);
              o.r.result := line # "; " # Nat.toText(fl.refund) # " left, in the next round (" # carryText(c) # ")";
            };
          } else {
            Set.remove(cancelsAtClear, Nat.compare, o.r.id);
            Map.remove(carries, Nat.compare, o.r.id);
            payOut(o.r, o.q, fin);
            o.r.result := line # (if (c.rounds > 1) " (" # carryText(c) # ")" else "");
            o.r.stage := #committed;
            standingFilled(o.r, 0);
          };
          k += 1;
        };
      };
    };
    // Carried orders join the waiting ones for the next round, in id order (Round.solve takes increasing ids).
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
    };
  };

  /// The rounds to clear now, in due-time order, then pool id: a round opened behind another (an order whose route
  /// crosses it) clears after it. A stopped pool's round waits for its breaker to be cleared.
  func dueRounds() : [Nat] {
    if (paused) return [];
    let due = List.empty<(Nat64, Nat)>();
    for ((pid, rd) in Map.entries(rounds)) {
      if (rd.dueAt <= now() and poolStopped(pid) == null) List.add(due, (rd.dueAt, pid));
    };
    let ordered = Array.sort<(Nat64, Nat)>(List.toArray(due), func(a, b) { switch (Nat64.compare(a.0, b.0)) {
      case (#equal) Nat.compare(a.1, b.1);
      case o o;
    } });
    Array.map<(Nat64, Nat), Nat>(ordered, func(x) { x.1 });
  };

  func openingDue(l : LaunchRec) : Bool {
    l.stage == #opening and now() >= l.openingEnds and Map.get(openingBreakers, Nat.compare, l.id) == null
  };

  /// The openings to settle now, by launch id.
  func dueOpenings() : [Nat] {
    if (paused) return [];
    let out = List.empty<Nat>();
    for (l in Map.values(launches)) { if (openingDue(l)) List.add(out, l.id) };
    List.toArray(out);
  };

  /// One clearing pass: every due round, then every due opening, each in its own message. A
  /// trap in one undoes only that one; the pass stops its pool (or its opening) with the reason, and goes on.
  func clearPassDo() : async* () {
    if (clearing) return;
    let ds = dueRounds();
    let os = dueOpenings();
    if (ds.size() == 0 and os.size() == 0) return; // an idle tick makes no call
    clearing := true;
    passesNow += 1;
    if (passesNow > meterPassesMax) meterPassesMax := passesNow;
    try {
      // The mark is set here and committed at the await that starts the clear's message: a trap in the clear undoes the
      // clear and leaves the mark, and the pool stops. A start the IC refuses (#call_error) ran nothing: no mark, no stop,
      // and the pass ends (the round stays due). A clear the IC rejects without running it (the exchange is stopping)
      // answers like a trap; only then, an empty message tells the two apart: rejected as well, the exchange is stopping
      // and the pass ends with the round due; taken, the clear trapped.
      label rs for (pid in ds.values()) {
        clearStarted := ?pid;
        try { await clearOne(pid) } catch (e) {
          switch (Error.code(e)) { case (#call_error _) { clearStarted := null; break rs }; case _ {} };
          if (not (await* running())) { clearStarted := null; break rs };
          if (clearStarted == ?pid) tripRound(pid, "the round's clear failed: " # Error.message(e));
        };
        clearStarted := null;
      };
      label os_ for (lid in os.values()) {
        settleStarted := ?lid;
        try { await settleOne(lid) } catch (e) {
          switch (Error.code(e)) { case (#call_error _) { settleStarted := null; break os_ }; case _ {} };
          if (not (await* running())) { settleStarted := null; break os_ };
          if (settleStarted == ?lid) tripOpening(lid, "the opening's settle failed: " # Error.message(e));
        };
        settleStarted := null;
      };
    } finally {
      clearing := false;
      passesNow -= 1;
    };
  };

  func meterClearPeak() {
    let c = Prim.performanceCounter(0);
    meterLastClear := c;
    if (c > meterClearMax) meterClearMax := c;
  };
  /// Whether the exchange still takes its own messages: false while it is stopping (an empty message to itself is
  /// rejected). Sent only after a clear or a settle came back with an error.
  func running() : async* Bool {
    try { await (async ()); true } catch (_) { false };
  };
  /// Governance at any time, anyone else while the exchange is behind (`behind`): runs a clearing pass now (the same
  /// pass as the timer's; it returns at once while one runs).
  public shared ({ caller }) func clearRounds() : async () {
    if (not isGov(caller) and not behind()) return;
    await* clearPassDo();
    kick<system>();
  };

  /// One round's clear, in a message of its own. Only the exchange calls it; the round must still be due.
  public shared ({ caller }) func clearOne(pid : Nat) : async () {
    if (caller != self_()) Runtime.trap("only the exchange clears a round");
    let still = switch (Map.get(rounds, Nat.compare, pid)) {
      case (?rd) rd.dueAt <= now() and poolStopped(pid) == null and not paused;
      case null false;
    };
    // the mark (clearStarted = pid) was set and committed by the pass that started this message
    if (not still) { clearStarted := null; meterClearSkips += 1; return };
    clearRound(pid);
    clearStarted := null;
    meterClears += 1;
    meterClearPeak();
  };

  /// One launch opening's settle, in a message of its own. Only the exchange calls it; it must still be due.
  public shared ({ caller }) func settleOne(lid : Nat) : async () {
    if (caller != self_()) Runtime.trap("only the exchange settles an opening");
    let ?l = Map.get(launches, Nat.compare, lid) else { settleStarted := null; meterClearSkips += 1; return };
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
    { pools = Iter.toArray(Map.entries(poolBreakers)); openings = Iter.toArray(Map.entries(openingBreakers)) };
  };

  public type RoundView = { pool : Nat; openSqrt : Nat; dueAt : Nat64; orders : [Nat] };
  public type NextRoundView = { waiting : [Nat]; way0 : Bool; way1 : Bool; n0 : Nat; n1 : Nat };
  /// The orders waiting for the round after the open one on a pool, and the open round's flow and ways.
  public query func getNextRound(pid : Nat) : async NextRoundView {
    if (not B.id(pid)) return { waiting = []; way0 = false; way1 = false; n0 = 0; n1 = 0 };
    let w = switch (Map.get(waiting, Nat.compare, pid)) {
      case (?x) List.toArray(x);
      case null [];
    };
    switch (Map.get(rounds, Nat.compare, pid)) {
      case (?rd) { let fl = flowView(rd); { waiting = w; way0 = fl.way0; way1 = fl.way1; n0 = fl.n0; n1 = fl.n1 } };
      case null { { waiting = w; way0 = false; way1 = false; n0 = 0; n1 = 0 } };
    };
  };
  public query func getRound(pid : Nat) : async ?RoundView {
    if (not B.id(pid)) return null;
    switch (Map.get(rounds, Nat.compare, pid)) {
      case (?rd) ?{ pool = rd.pool; openSqrt = rd.openSqrt; dueAt = rd.dueAt; orders = List.toArray(rd.orders) };
      case null null;
    };
  };

  // ── Liquidity ──────────────────────────────────────────────────────────────────────

  // a caller-supplied subaccount is exactly 32 bytes (ICRC-1); anything else is refused before any write.
  func subOk(b : ?Blob) : Bool { switch b {
    case (?x) x.size() == 32;
    case null true;
  } };
  func acctOk(a : ?Account) : Bool { switch a {
    case (?x) subOk(x.subaccount);
    case null true;
  } };
  let SUB_MSG = "a subaccount is 32 bytes";

  /// ", unfilled <amount> <symbol>" for each part returned unfilled, in the order the legs were written.
  func unfilledText(xs : [(Principal, Nat)]) : Text {
    var t = "";
    for ((tok, amt) in xs.values()) {
      let sym = switch (Map.get(tokens, Principal.compare, tok)) {
        case (?i) i.symbol;
        case null Principal.toText(tok);
      };
      t #= ", unfilled " # Nat.toText(amt) # " " # sym;
    };
    t;
  };

  func pairKey(t0 : Principal, t1 : Principal, fee : Nat) : Text {
    Principal.toText(t0) # "|" # Principal.toText(t1) # "|" # Nat.toText(fee);
  };

  /// periphery LiquidityAmounts.getLiquidityForAmounts (same rounding as Uniswap v3-periphery).
  func liquidityForAmounts(sp : Nat, sa : Nat, sb : Nat, a0 : Nat, a1 : Nat) : Nat {
    let (lo, hi) = if (sa > sb) (sb, sa) else (sa, sb);
    func l0(x : Nat, y : Nat, amt : Nat) : Nat { let i = (x * y) / U.Q96; if (y == x) 0 else (amt * i) / (y - x) };
    func l1(x : Nat, y : Nat, amt : Nat) : Nat { if (y == x) 0 else (amt * U.Q96) / (y - x) };
    if (sp <= lo) l0(lo, hi, a0) else if (sp < hi) Nat.min(l0(sp, hi, a0), l1(lo, sp, a1)) else l1(lo, hi, a1);
  };

  /// Sizes a new position (pure): the largest liquidity whose rounded-up amounts fit in what is paid,
  /// and every size check. Used at entry (before any payment) and again at commit.
  /// cap: the owner's position cap applies (a new position); an increase of an existing position makes none.
  func sizeAdd(p : P.Pool, token0 : Principal, token1 : Principal, lower : Int, upper : Int, amount0 : Nat, amount1 : Nat, minLiquidity : Nat, owner : Principal, cap : Bool) : {
    #ok : Nat;
    #err : Text;
  } {
    let sl = switch (TM.getSqrtRatioAtTick(lower)) {
      case (?v) v;
      case null return #err("bad lower tick");
    };
    let su = switch (TM.getSqrtRatioAtTick(upper)) {
      case (?v) v;
      case null return #err("bad upper tick");
    };
    if (lower >= upper or lower % p.spacing != 0 or upper % p.spacing != 0) return #err("bad tick range");
    var liq = liquidityForAmounts(p.sqrtPriceX96, sl, su, amount0, amount1);
    if (liq >= 2 ** 127) liq := 2 ** 127 - 1;
    // The rounded-up amounts must fit in what was paid: step down until they do (at most a few steps).
    var tries = 0;
    label fit while (liq > 0 and tries < 8) {
      let (n0, n1) = amountsFor(p, lower, upper, sl, su, liq);
      if (n0 <= amount0 and n1 <= amount1) break fit;
      liq -= 1;
      tries += 1;
    };
    if (liq == 0 or liq < minLiquidity) return #err("liquidity below your minimum");
    let (n0, n1) = amountsFor(p, lower, upper, sl, su, liq);
    if (n0 > amount0 or n1 > amount1) return #err("amounts do not fit");
    let ?ti0 = Map.get(tokens, Principal.compare, token0) else return #err("token not listed");
    let ?ti1 = Map.get(tokens, Principal.compare, token1) else return #err("token not listed");
    if (n0 < ti0.minPosition and n1 < ti1.minPosition) return #err("position below the minimum size");
    if (p.reserve0 + n0 >= P.RESERVE_CAP or p.reserve1 + n1 >= P.RESERVE_CAP) return #err("pool at its reserve cap");
    if (cap and ownedCount(owner) >= capOf(owner)) return #err("too many positions");
    #ok liq;
  };

  func commitAdd(r : Row, q : AddReq, refundAll : Text -> ()) {
    // the share this opening asks for: taken here, so a refund below leaves no entry behind
    let shareAsk = Map.take(openShares, Nat.compare, r.id);
    let incr = Map.take(increaseOf, Nat.compare, r.id);
    // the pool fee this row pulled: the DAO's if the row opens the pool, back to the caller otherwise (refundAll
    // returns it with the deposits: every credited pull of the row goes back)
    let feeHeld = Map.take(openFees, Nat.compare, r.id);
    if (paused) return refundAll("deposits paused");
    if (now() > q.deadline) return refundAll("deadline passed");
    // Find or open the pool (opening happens here, after payment, so a failed payment leaves nothing).
    var fresh = false; // a new pool is registered only once the position fits
    let rec : PoolRec = switch (q.pool, q.open) {
      case (?pid, _) {
        switch (Map.get(pools, Nat.compare, pid)) {
          case (?x) x;
          case null return refundAll("no pool");
        };
      };
      case (null, ?o) {
        switch (Map.get(pairs, Text.compare, pairKey(o.token0, o.token1, o.fee))) {
          case (?pid) {
            if (shareAsk != null) return refundAll("this pool was opened by another call first; a share is named only by the call that opens the pool");
            switch (Map.get(pools, Nat.compare, pid)) {
              case (?x) x;
              case null return refundAll("no pool");
            };
          };
          case null {
            switch (shareRefusal(r.caller, shareAsk)) {
              case (?e) return refundAll(e);
              case null {};
            };
            if (not S.hasTier(settings, o.fee)) return refundAll("fee level not open");
            if (onCurve(o.token0) or onCurve(o.token1)) return refundAll("a launch token trades on its curve until it graduates");
            // a reservation made after the entry check (while the payment was pulled) holds here as well
            switch (reserveRefusal(r.caller, o.token0, o.token1)) {
              case (?e) return refundAll(e);
              case null {};
            };
            let ?pool = P.create(newId(), o.fee, o.sqrtPriceX96, settings.daoFeeDen) else return refundAll("bad price");
            fresh := true;
            { pool; token0 = o.token0; token1 = o.token1 };
          };
        };
      };
      case (null, null) return refundAll("no pool given");
    };
    switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) {
      case (null, null) {};
      case (?e, _) return refundAll(e);
      case (_, ?e) return refundAll(e);
    };
    switch incr {
      case (?pos) return commitIncrease(r, q, rec, pos, refundAll);
      case null {};
    };
    let p = rec.pool;
    let liq = switch (sizeAdd(p, rec.token0, rec.token1, q.lower, q.upper, q.amount0, q.amount1, q.minLiquidity, r.caller, true)) {
      case (#ok l) l;
      case (#err e) return refundAll(e);
    };
    if (fresh) {
      // the opening's checks again, on the prices as they are now (the last await is behind)
      switch (openMinRefusal(p, rec.token0, rec.token1, q.lower, q.upper, liq)) {
        case (?e) return refundAll(e);
        case null {};
      };
      // a row that pulled no fee opens a pool only while opening has none (the fee came on after its entry: ask again)
      if (feeHeld == null) {
        switch (poolFeeQuote()) {
          case (#none) {};
          case (#fee _) return refundAll("opening a pool now has a pool fee: read poolOpenTerms and ask again");
          case (#err e) return refundAll(e);
        };
      };
    };
    let posId = newId();
    switch (P.mint(p, posId, q.lower, q.upper, liq)) {
      case (#err e) return refundAll("mint: " # e);
      case (#ok((a0, a1))) {
        if (fresh) {
          Map.add(pools, Nat.compare, p.id, rec);
          Map.add(rings, Nat.compare, p.id, SO.newRing(sec(now())));
          Map.add(activity, Nat.compare, p.id, newRings(now()));
          Map.add(pairs, Text.compare, pairKey(rec.token0, rec.token1, p.fee), p.id);
          switch shareAsk {
            case (?sh) { Map.add(poolShare, Nat.compare, p.id, sh); indexSharePool(sh.to.owner, p.id) };
            case null {};
          };
        };
        Map.add(positions, Nat.compare, posId, { owner = r.caller; pool = p.id; locked = false });
        own(r.caller, posId, a0, a1);
        subFrom(escrow, rec.token0, q.amount0);
        subFrom(escrow, rec.token1, q.amount1);
        addLeg(r, rec.token0, r.caller, backTo(r, rec.token0), q.amount0 - a0 : Nat, "unused deposit");
        addLeg(r, rec.token1, r.caller, backTo(r, rec.token1), q.amount1 - a1 : Nat, "unused deposit");
        r.result := "position " # Nat.toText(posId) # " liquidity " # Nat.toText(liq);
        switch feeHeld {
          case (?(ft, fa)) {
            subFrom(escrow, ft, fa);
            if (fresh) {
              addTo(daoBook, ft, fa);
              r.result #= "; pool fee " # Nat.toText(fa) # " paid";
            } else {
              addLeg(r, ft, r.caller, backTo(r, ft), fa, "pool fee returned: the pool was opened first by another call");
              r.result #= "; pool fee returned";
            };
          };
          case null {};
        };
        Map.add(outcomes, Nat.compare, r.id, #added({ position = posId; liquidity = liq; used0 = a0; used1 = a1 }));
        r.stage := #committed;
      };
    };
  };

  func amountsFor(p : P.Pool, lower : Int, upper : Int, sl : Nat, su : Nat, liq : Nat) : (Nat, Nat) {
    func u(x : ?Nat) : Nat { switch x {
      case (?v) v;
      case null U.MAX_U256;
    } };
    if (p.tick < lower) (u(SP.getAmount0Delta(sl, su, liq, true)), 0) else if (p.tick < upper) (u(SP.getAmount0Delta(p.sqrtPriceX96, su, liq, true)), u(SP.getAmount1Delta(sl, p.sqrtPriceX96, liq, true))) else (0, u(SP.getAmount1Delta(sl, su, liq, true)));
  };

  /// The add rows of increaseLiquidity: row -> the position it adds to, until the row commits or is refused. The row
  /// itself is an ordinary #add row on the position's pool and range.
  let increaseOf = Map.empty<Nat, Nat>();
  let INC_LAUNCH_MSG = "a launch's locked position takes no more liquidity";

  public type IncreaseArgs = {
    position : Nat;
    amount0 : Nat;
    amount1 : Nat;
    minLiquidity : Nat;
    deadlineSec : ?Nat;
    fromSubaccount : ?Blob;
    /// the caller's key for this operation
    opId : ?Blob;
  };

  /// Add liquidity to one of your positions, on its pool and range, as v3's increaseLiquidity: the fees it earned up
  /// to then are credited to it first, and no new position is made (no position cap applies). The same payment, size
  /// and commit path as addLiquidity. Allowed under an owner lock; refused on a launch's locked position, and while
  /// deposits are paused, a token is delisted or stopped, or the pool is stopped.
  public shared ({ caller }) func increaseLiquidity(a : IncreaseArgs) : async { #ok : Receipt; #err : Text } {
    if (not opOk(a.opId)) return #err(RC.coded(OPID_MSG));
    switch (opFind(caller, a.opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    switch (
      B.first([
        (B.id(a.position), B.ID_MSG),
        (B.amount(a.amount0), B.AMOUNT_MSG),
        (B.amount(a.amount1), B.AMOUNT_MSG),
        (B.amount(a.minLiquidity), B.AMOUNT_MSG),
        (B.deadline(a.deadlineSec), B.DEADLINE_MSG),
      ])
    ) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    if (not subOk(a.fromSubaccount)) return #err(RC.coded(SUB_MSG));
    if (paused) return #err(RC.coded("deposits paused"));
    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));
    let ?pr = Map.get(positions, Nat.compare, a.position) else return #err(RC.coded("no position"));
    if (pr.owner != caller) return #err(RC.coded("not your position"));
    if (pr.locked) return #err(RC.coded(INC_LAUNCH_MSG));
    let ?rec = Map.get(pools, Nat.compare, pr.pool) else return #err(RC.coded("no pool"));
    let ?pq = Map.get(rec.pool.positions, Nat.compare, a.position) else return #err(RC.coded("no position"));
    switch (poolStopped(pr.pool)) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) {
      case (null, null) {};
      case (?e, _) return #err(RC.coded(e));
      case (_, ?e) return #err(RC.coded(e));
    };
    if (a.amount0 == 0 and a.amount1 == 0) return #err(RC.coded("nothing to add"));
    switch (sizeAdd(rec.pool, rec.token0, rec.token1, pq.lower, pq.upper, a.amount0, a.amount1, a.minLiquidity, caller, false)) {
      case (#err e) return #err(RC.coded(e));
      case (#ok _) {};
    };
    let payFrom = { owner = caller; subaccount = a.fromSubaccount };
    let needs = Array.concat<(Principal, Account, Nat)>(if (a.amount0 > 0)[(rec.token0, payFrom, a.amount0)] else [], if (a.amount1 > 0)[(rec.token1, payFrom, a.amount1)] else []);
    switch (await* payable(needs)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    // asked again after the awaits: the position may have moved to another owner or been removed meanwhile
    if (paused) return #err(RC.coded("deposits paused"));
    switch (Map.get(positions, Nat.compare, a.position)) {
      case (?now0) { if (now0.owner != caller) return #err(RC.coded("not your position")) };
      case null return #err(RC.coded("no position"));
    };
    switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) {
      case (null, null) {};
      case (?e, _) return #err(RC.coded(e));
      case (_, ?e) return #err(RC.coded(e));
    };
    let deadline = now() + Nat64.fromNat(Nat.min(switch (a.deadlineSec) {
      case (?d) d;
      case null settings.defaultDeadlineSec;
    }, 86_400) * 1_000_000_000);
    switch (opFind(caller, a.opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    let r = newRow(caller, #add({ pool = ?pr.pool; open = null; lower = pq.lower; upper = pq.upper; amount0 = a.amount0; amount1 = a.amount1; minLiquidity = a.minLiquidity; deadline }));
    opBindRow(caller, a.opId, r.id);
    Map.add(increaseOf, Nat.compare, r.id, a.position);
    if (a.amount0 > 0) ignore newPull(r, rec.token0, payFrom, a.amount0);
    if (a.amount1 > 0) ignore newPull(r, rec.token1, payFrom, a.amount1);
    await* advance(r);
    entryReply(r);
  };

  /// The commit of an increaseLiquidity row: the same checks as an add, on the position as it is now.
  func commitIncrease(r : Row, q : AddReq, rec : PoolRec, pos : Nat, refundAll : Text -> ()) {
    let ?pr = Map.get(positions, Nat.compare, pos) else return refundAll("no position");
    if (pr.owner != r.caller) return refundAll("not your position");
    if (pr.locked) return refundAll(INC_LAUNCH_MSG);
    if (pr.pool != rec.pool.id) return refundAll("no position");
    switch (poolStopped(pr.pool)) {
      case (?e) return refundAll(e);
      case null {};
    };
    let p = rec.pool;
    let liq = switch (sizeAdd(p, rec.token0, rec.token1, q.lower, q.upper, q.amount0, q.amount1, q.minLiquidity, r.caller, false)) {
      case (#ok l) l;
      case (#err e) return refundAll(e);
    };
    // Pool.modify credits the fees earned up to now to the position before the liquidity changes (v3 _updatePosition)
    switch (P.mint(p, pos, q.lower, q.upper, liq)) {
      case (#err e) return refundAll("mint: " # e);
      case (#ok((a0, a1))) {
        switch (Map.get(positionBasis, Nat.compare, pos)) {
          case (?b) { b.put0 += a0; b.put1 += a1 };
          case null {};
        };
        subFrom(escrow, rec.token0, q.amount0);
        subFrom(escrow, rec.token1, q.amount1);
        addLeg(r, rec.token0, r.caller, backTo(r, rec.token0), q.amount0 - a0 : Nat, "unused deposit");
        addLeg(r, rec.token1, r.caller, backTo(r, rec.token1), q.amount1 - a1 : Nat, "unused deposit");
        r.result := "position " # Nat.toText(pos) # " increased by liquidity " # Nat.toText(liq);
        Map.add(outcomes, Nat.compare, r.id, #added({ position = pos; liquidity = liq; used0 = a0; used1 = a1 }));
        r.stage := #committed;
      };
    };
  };

  public type AddArgs = {
    pool : ?Nat;
    /// open a pool; a registered launcher may name a share of the DAO's part of its fees
    open : ?{ tokenA : Principal; tokenB : Principal; fee : Nat; sqrtPriceX96 : Nat; share : ?Share };
    lower : Int;
    upper : Int;
    amount0 : Nat;
    amount1 : Nat;
    minLiquidity : Nat;
    deadlineSec : ?Nat;
    fromSubaccount : ?Blob;
    /// the caller's key for this operation
    opId : ?Blob;
    /// opening a pool: the most pool fee the caller accepts, in the fee token (poolOpenTerms); null: any
    maxPoolFee : ?Nat;
  };

  /// Add liquidity to a pool, or open a pool and add its first liquidity, in one call. Opening a pool pays the pool
  /// fee (poolOpenTerms) to the DAO, once, and its first position must hold poolOpenMinUsd when a coin of it is
  /// priced; a call that ends up joining a pool another call opened first gets the fee back.
  /// For `open`, token0/token1 are tokenA/tokenB sorted by ledger id, and amount0/amount1 follow that order.
  public shared ({ caller }) func addLiquidity(a : AddArgs) : async { #ok : Receipt; #err : Text } {
    if (not opOk(a.opId)) return #err(RC.coded(OPID_MSG));
    switch (opFind(caller, a.opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    let feeOk = switch (a.open) {
      case (?o) B.amount(o.fee);
      case null true;
    };
    let priceOk = switch (a.open) {
      case (?o) B.sqrtPrice(o.sqrtPriceX96);
      case null true;
    };
    switch (
      B.first([
        (B.optId(a.pool), B.ID_MSG),
        (B.amount(a.amount0), B.AMOUNT_MSG),
        (B.amount(a.amount1), B.AMOUNT_MSG),
        (B.amount(a.minLiquidity), B.AMOUNT_MSG),
        (B.tick(a.lower), B.TICK_MSG),
        (B.tick(a.upper), B.TICK_MSG),
        (B.deadline(a.deadlineSec), B.DEADLINE_MSG),
        (feeOk, B.AMOUNT_MSG),
        (priceOk, B.PRICE_MSG),
      ])
    ) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    if (not subOk(a.fromSubaccount)) return #err(RC.coded(SUB_MSG));
    if (paused) return #err(RC.coded("deposits paused"));
    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));
    let shareAsk : ?Share = switch (a.pool, a.open) {
      case (null, ?o) o.share;
      case (?_, ?o) { if (o.share != null) return #err(RC.coded("a share is named only by the call that opens the pool")) else null };
      case _ null;
    };
    switch (shareRefusal(caller, shareAsk)) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    let (t0, t1, open0) = switch (a.pool, a.open) {
      case (?pid, _) {
        let ?rec = Map.get(pools, Nat.compare, pid) else return #err(RC.coded("no pool"));
        (rec.token0, rec.token1, null);
      };
      case (null, ?o) {
        if (o.tokenA == o.tokenB) return #err(RC.coded("same token"));
        let (x, y) = if (Principal.compare(o.tokenA, o.tokenB) == #less) (o.tokenA, o.tokenB) else (o.tokenB, o.tokenA);
        if (not S.hasTier(settings, o.fee)) return #err(RC.coded("fee level not open"));
        if (onCurve(o.tokenA) or onCurve(o.tokenB)) return #err(RC.coded("a launch token trades on its curve until it graduates"));
        if (Map.get(pairs, Text.compare, pairKey(x, y, o.fee)) == null) {
          switch (reserveRefusal(caller, x, y)) {
            case (?e) return #err(RC.coded(e));
            case null {};
          };
        };
        if (TM.getTickAtSqrtRatio(o.sqrtPriceX96) == null) return #err(RC.coded("bad price"));
        (x, y, ?{ token0 = x; token1 = y; fee = o.fee; sqrtPriceX96 = o.sqrtPriceX96 });
      };
      case (null, null) return #err(RC.coded("give a pool or open one"));
    };
    switch (tokenOpen(t0), tokenOpen(t1)) {
      case (null, null) {};
      case (?e, _) return #err(RC.coded(e));
      case (_, ?e) return #err(RC.coded(e));
    };
    if (a.amount0 == 0 and a.amount1 == 0) return #err(RC.coded("nothing to add"));
    // Opening a new pool reads the prices now (readPrices). A new pool of two coins that both have a market price
    // opens at that price (openAtMarket), whatever price the call names; the named price is used only when a coin of
    // the pair has none, and then the first deposit sets it.
    let opening = switch (a.pool, open0) {
      case (null, ?o) Map.get(pairs, Text.compare, pairKey(o.token0, o.token1, o.fee)) == null;
      case _ false;
    };
    if (opening) await* readPrices();
    let open = switch (open0) {
      case (?o) {
        if (not opening) open0 else switch (openAtMarket(o.token0, o.token1)) {
          case (#own) open0;
          case (#market sp) ?{ o with sqrtPriceX96 = sp };
          case (#err e) return #err(RC.coded(e));
        };
      };
      case null null;
    };
    // Size it now against the current state, so a request that cannot work never pulls anything.
    let view : ?P.Pool = switch (a.pool, open) {
      case (?pid, _) { switch (Map.get(pools, Nat.compare, pid)) {
        case (?x) ?x.pool;
        case null null;
      } };
      case (null, ?o) {
        switch (Map.get(pairs, Text.compare, pairKey(o.token0, o.token1, o.fee))) {
          case (?pid) { switch (Map.get(pools, Nat.compare, pid)) {
            case (?x) ?x.pool;
            case null null;
          } };
          case null P.create(0, o.fee, o.sqrtPriceX96, settings.daoFeeDen);
        };
      };
      case (null, null) null;
    };
    let ?pv = view else return #err(RC.coded("no pool"));
    let liqAsk = switch (sizeAdd(pv, t0, t1, a.lower, a.upper, a.amount0, a.amount1, a.minLiquidity, caller, true)) {
      case (#err e) return #err(RC.coded(e));
      case (#ok l) l;
    };
    // Opening a new pool: its least value and its fee, on the prices read above, before anything is pulled.
    var feeAsk : ?(Principal, Nat) = null;
    if (opening) {
      switch (openMinRefusal(pv, t0, t1, a.lower, a.upper, liqAsk)) {
        case (?e) return #err(RC.poolTooSmall(e));
        case null {};
      };
      switch (poolFeeQuote()) {
        case (#none) {};
        case (#err e) return #err(RC.coded(e));
        case (#fee q) {
          switch (tokenOpen(q.token)) {
            case (?e) return #err(RC.coded(e));
            case null {};
          };
          switch (a.maxPoolFee) {
            case (?m) { if (q.amount > m) return #err(RC.coded("the pool fee is " # Nat.toText(q.amount) # ", above your maxPoolFee " # Nat.toText(m) # "; read poolOpenTerms again")) };
            case null {};
          };
          feeAsk := ?(q.token, q.amount);
        };
      };
    };
    let payFrom = { owner = caller; subaccount = a.fromSubaccount };
    let needs0 = Array.concat<(Principal, Account, Nat)>(if (a.amount0 > 0)[(t0, payFrom, a.amount0)] else [], if (a.amount1 > 0)[(t1, payFrom, a.amount1)] else []);
    let needs = switch feeAsk {
      case (?(ft, fa)) Array.concat<(Principal, Account, Nat)>(needs0, [(ft, payFrom, fa)]);
      case null needs0;
    };
    switch (await* payable(needs)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    if (paused) return #err(RC.coded("deposits paused"));
    switch (tokenOpen(t0), tokenOpen(t1)) {
      case (null, null) {};
      case (?e, _) return #err(RC.coded(e));
      case (_, ?e) return #err(RC.coded(e));
    };
    switch (shareRefusal(caller, shareAsk)) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    let deadline = now() + Nat64.fromNat(Nat.min(switch (a.deadlineSec) {
      case (?d) d;
      case null settings.defaultDeadlineSec;
    }, 86_400) * 1_000_000_000);
    // a repeat that arrived while the first call awaited: one row per opId
    switch (opFind(caller, a.opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    // a pool opened by another call while this one waited is joined, and joining pays no fee
    let feePull : ?(Principal, Nat) = switch (feeAsk, open) {
      case (?f, ?o) { if (Map.get(pairs, Text.compare, pairKey(o.token0, o.token1, o.fee)) == null) ?f else null };
      case _ null;
    };
    let r = newRow(caller, #add({ pool = a.pool; open; lower = a.lower; upper = a.upper; amount0 = a.amount0; amount1 = a.amount1; minLiquidity = a.minLiquidity; deadline }));
    opBindRow(caller, a.opId, r.id);
    switch shareAsk {
      case (?sh) Map.add(openShares, Nat.compare, r.id, { to = normAccount(sh.to); bps = sh.bps });
      case null {};
    };
    let from = { owner = caller; subaccount = a.fromSubaccount };
    if (a.amount0 > 0) ignore newPull(r, t0, from, a.amount0);
    if (a.amount1 > 0) ignore newPull(r, t1, from, a.amount1);
    switch feePull {
      case (?(ft, fa)) { Map.add(openFees, Nat.compare, r.id, (ft, fa)); ignore newPull(r, ft, from, fa) };
      case null {};
    };
    await* advance(r);
    entryReply(r);
  };

  // ── Launches: bonding curve, ICRC-ME ledger factory, graduation ──

  type Mgmt = actor {
    create_canister : shared { settings : ?{ controllers : ?[Principal] } } -> async { canister_id : Principal };
    install_code : shared { mode : { #install }; canister_id : Principal; wasm_module : Blob; arg : Blob } -> async ();
    update_settings : shared { canister_id : Principal; settings : { controllers : ?[Principal] } } -> async ();
    canister_status : shared { canister_id : Principal } -> async {
      module_hash : ?Blob;
      settings : { controllers : [Principal] };
    };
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
    name : Text;
    symbol : Text;
    decimals : Nat8;
    fee : Nat;
    minting_account : L.Account;
    initial_balances : [(L.Account, Nat)];
    max_memo_length : ?Nat;
    max_supply : ?Nat;
  };

  let MAX_BUILDING = 10; // launches being built at once
  let BUILD_ATTEMPTS = 8; // failed management or ledger calls before a launch is given up

  /// The minter of every launch ledger: the management canister id, which nobody can send as.
  func minter() : L.Account { { owner = Principal.fromText("aaaaa-aa"); subaccount = null } };

  func launchController() : Principal { switch (settings.launchController) {
    case (?p) p;
    case null switch (snsRoot) {
      case (?r) r;
      case null init.governance;
    };
  } };

  /// Why opening a pool of these two tokens is refused to this caller by a reservation that holds now, or null.
  func reserveRefusal(caller : Principal, a : Principal, b : Principal) : ?Text {
    for (t in [a, b].values()) {
      switch (Map.get(reservations, Principal.compare, t)) {
        case (?rv) {
          if (secNow() < rv.until and caller != rv.holder) {
            return ?("the token " # Principal.toText(t) # " is reserved until second " # Nat64.toText(rv.until) # ": only " # Principal.toText(rv.holder) # " opens its pools until then");
          };
        };
        case null {};
      };
    };
    null;
  };
  /// The reservation of a token while it holds.
  func liveReservation(t : Principal) : ?Reservation {
    switch (Map.get(reservations, Principal.compare, t)) {
      case (?rv) { if (secNow() < rv.until) ?rv else null };
      case null null;
    };
  };

  func onCurve(t : Principal) : Bool {
    switch (Map.get(launchByLedger, Principal.compare, t)) {
      case (?id) { switch (Map.get(launches, Nat.compare, id)) {
        case (?l) l.stage != #graduated;
        case null false;
      } };
      case null false;
    };
  };

  /// What a launch holds in token `tk` outside escrow and owed: the curve's real quote reserve and the
  /// tokens not yet sold. Nothing once graduated (both moved into the pool).
  func curveHolds(l : LaunchRec, tk : Principal) : Nat {
    switch (l.stage) {
      case (#opening or #live) {
        if (tk == l.quote) C.realQuote(l.curve) else if (?tk == l.ledger) (C.supply(l.curve) - l.curve.sold : Nat) + pricedOut(l) else 0;
      };
      case _ 0;
    };
  };

  func validName(t : Text) : Bool {
    if (t.size() == 0 or t.size() > 32) return false;
    for (c in t.chars()) {
      if (not ((c >= 'a' and c <= 'z') or (c >= 'A' and c <= 'Z') or (c >= '0' and c <= '9') or c == ' ' or c == '-' or c == '.')) return false;
    };
    true;
  };
  func validSymbol(t : Text) : Bool {
    if (t.size() < 2 or t.size() > 8) return false;
    for (c in t.chars()) { if (not ((c >= 'A' and c <= 'Z') or (c >= '0' and c <= '9'))) return false };
    true;
  };

  public type LaunchArgs = { name : Text; symbol : Text; tokenFee : Nat; fromSubaccount : ?Blob };

  /// Starts a launch: pulls the launch fee, then creates, installs, checks and hands over its ledger.
  public shared ({ caller }) func launch(a : LaunchArgs) : async { #ok : LaunchView; #err : Text } {
    if (not B.amount(a.tokenFee)) return #err(RC.coded(B.AMOUNT_MSG));
    if (not subOk(a.fromSubaccount)) return #err(RC.coded(SUB_MSG));
    if (paused) return #err(RC.coded("trading paused"));
    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));
    if (Principal.isAnonymous(caller)) return #err(RC.coded("sign in first"));
    if (launchWasm == null) return #err(RC.coded("launch ledger not set"));
    if (wasmReady != null) return #err(RC.coded("the launch ledger module is being updated; try again in a minute"));
    if (not validName(a.name)) return #err(RC.coded("name: 1 to 32 letters, digits, spaces, '-' or '.'"));
    if (not validSymbol(a.symbol)) return #err(RC.coded("symbol: 2 to 8 capital letters or digits"));
    if (a.tokenFee == 0 or a.tokenFee > 100_000_000) return #err(RC.coded("ledger fee: 1 to 100000000 units"));
    let quote = settings.launchQuote;
    switch (tokenOpen(quote)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    var building = 0;
    for (l in Map.values(launches)) {
      switch (l.stage) {
        case (#paying or #creating or #installing _ or #verifying _ or #handing _) building += 1;
        case _ {};
      };
    };
    if (building >= MAX_BUILDING) return #err(RC.coded("too many launches being built, try again"));
    // The cycles floor, before anything is pulled: nobody pays for a launch the exchange cannot build now.
    if (cyclesShort()) return #err(RC.coded(LOW_CYCLES_MSG));
    switch (await* payable([(quote, { owner = caller; subaccount = a.fromSubaccount }, settings.launchFee)])) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    if (paused) return #err(RC.coded("trading paused"));
    switch (tokenOpen(quote)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    if (quote != settings.launchQuote) return #err(RC.coded("the launch quote token changed, try again"));
    var stillBuilding = 0;
    for (l in Map.values(launches)) {
      switch (l.stage) {
        case (#paying or #creating or #installing _ or #verifying _ or #handing _) stillBuilding += 1;
        case _ {};
      };
    };
    if (stillBuilding >= MAX_BUILDING) return #err(RC.coded("too many launches being built, try again"));
    if (cyclesShort()) return #err(RC.coded(LOW_CYCLES_MSG));
    let (q0, t0, s) = C.params(settings.graduationTarget, settings.launchSupply);
    let curve = C.new(q0, t0, s, settings.curveFeeBps);
    let x = (s * settings.openingMaxBps) / 10_000;
    let xc = (s * settings.creatorMaxBuyBps) / 10_000;
    let id = newId();
    let r = newRow(caller, #launchFee(id));
    let l : LaunchRec = {
      id;
      creator = caller;
      name = a.name;
      symbol = a.symbol;
      tokenFee = a.tokenFee;
      quote;
      curve;
      var stage = #paying;
      var ledger = null;
      var openingEnds = 0;
      opening = List.empty<Nat>();
      var openingNet = 0;
      var creatorNet = 0;
      var pool = null;
      var position = null;
      created = now();
      var busyUntil = 0;
      var attempts = 0;
      openingCapNet = (q0 * x) / (t0 - x : Nat);
      creatorCapNet = (xc * q0) / t0;
      feeRow = r.id;
      feePaid = settings.launchFee;
    };
    Map.add(launches, Nat.compare, id, l);
    buildHint := true; // its build steps run from the sweep once its fee is paid
    Map.add(launchFeeFrom, Nat.compare, id, { owner = caller; subaccount = a.fromSubaccount });
    ignore newPull(r, quote, { owner = caller; subaccount = a.fromSubaccount }, settings.launchFee);
    await* advance(r);
    // The ledger is built by the sweep's launch message (buildTask), never in this call: a build step cannot undo
    // the fee this call has taken.
    #ok(launchView(l));
  };

  /// A launch whose fee did not arrive fails (nothing was credited, so nothing goes back).
  func launchFeeRefused(r : Row) {
    switch (r.kind) {
      case (#launchFee id) {
        switch (Map.get(launches, Nat.compare, id)) {
          case (?l) { if (l.stage == #paying) l.stage := #failed("launch fee not paid") };
          case null {};
        };
      };
      case _ {};
    };
  };

  func commitLaunchFee(r : Row, id : Nat, refundAll : Text -> ()) {
    let ?l = Map.get(launches, Nat.compare, id) else return refundAll("no launch");
    // The fee stays in escrow until the launch opens (then it is the DAO's) or fails (then it goes back).
    l.stage := #creating;
    r.result := "launch " # Nat.toText(id) # " fee held";
    r.stage := #committed;
  };

  /// Gives a launch up: the held launch fee goes back to the creator. A ledger already created stays
  /// with the exchange as its only controller (recorded in the launch).
  func failLaunch(l : LaunchRec, why : Text) {
    Map.remove(launchWaiting, Nat.compare, l.id);
    l.stage := #failed(why);
    subFrom(escrow, l.quote, l.feePaid);
    let r = newRow(l.creator, #exit({ position = 0; what = "launch fee refund" }));
    r.stage := #committed;
    let back = switch (Map.take(launchFeeFrom, Nat.compare, l.id)) {
      case (?a) a;
      case null {
        switch (Map.get(rows, Nat.compare, l.feeRow)) {
          case (?fr) backTo(fr, l.quote);
          case null { { owner = l.creator; subaccount = null } };
        };
      };
    };
    addLeg(r, l.quote, l.creator, back, l.feePaid, "launch fee refund");
  };

  func retryOrFail(l : LaunchRec, why : Text) { l.attempts += 1; if (l.attempts >= BUILD_ATTEMPTS) failLaunch(l, why) };

  func meInitArg(l : LaunchRec) : Blob {
    let supply = C.supply(l.curve);
    let a : MeInit = {
      name = l.name;
      symbol = l.symbol;
      decimals = 8;
      fee = l.tokenFee;
      minting_account = minter();
      initial_balances = [(main(), supply)];
      max_memo_length = null;
      max_supply = ?supply;
    };
    to_candid (a);
  };

  /// Moves a launch through its build stages as far as it can. Safe to call again at any time.
  let LOW_CYCLES_MSG = "the exchange is low on cycles; try again after a top-up";
  /// Under the floor: the balance cannot pay a ledger's cycles and keep the reserve.
  func cyclesShort() : Bool { Cycles.balance() < settings.launchCycles + cyclesReserve };

  /// The launch steps of one sweep, in a message of their own (started by the sweep and never awaited there).
  func buildTask() : async () {
    for (l in buildingLaunches().values()) await* buildLaunch(l);
  };

  func buildLaunch(l : LaunchRec) : async* () {
    // One build per launch at a time. The lease alone is not a guard: management calls have no timeout and can
    // outlast it. The set is left in `finally`, which also runs when a continuation traps.
    if (Set.contains(launchBuilding, Nat.compare, l.id)) return;
    if (l.busyUntil > now()) return;
    l.busyUntil := now() + 900_000_000_000;
    Set.add(launchBuilding, Nat.compare, l.id);
    let mgmt : Mgmt = actor ("aaaaa-aa");
    try {
      label steps loop {
        switch (l.stage) {
          case (#creating) {
            switch (Map.get(launchCreated, Nat.compare, l.id)) {
              // a create already answered: its canister is the ledger, and no second create is sent
              case (?c) { l.ledger := ?c; l.stage := #installing(c) };
              case null {
                // A call attaching more cycles than the exchange holds traps (it cannot be caught), so the balance is
                // read first. Under the floor the launch waits here, its fee held, and the step is tried on the next pass.
                if (cyclesShort()) { Map.add(launchWaiting, Nat.compare, l.id, "the exchange is low on cycles"); break steps };
                Map.remove(launchWaiting, Nat.compare, l.id);
                launchCountUp(launchCreatesSent, l.id); // committed with the call below
                let r = try {
                  #ok(await (with cycles = settings.launchCycles) mgmt.create_canister({ settings = ?{ controllers = ?[self_()] } }));
                } catch (e) { #err(Error.message(e)) };
                launchCountUp(launchCreatesAnswered, l.id);
                switch r {
                  case (#ok c) {
                    Map.add(launchCreated, Nat.compare, l.id, c.canister_id);
                    cyclesSpentByLaunches += settings.launchCycles;
                    l.ledger := ?c.canister_id;
                    l.stage := #installing(c.canister_id);
                  };
                  case (#err e) { retryOrFail(l, "ledger not created: " # e); break steps };
                };
              };
            };
          };
          case (#installing c) {
            let ?w = launchWasm else { failLaunch(l, "launch ledger not set"); break steps };
            let r = try {
              await mgmt.install_code({ mode = #install; canister_id = c; wasm_module = w; arg = meInitArg(l) });
              #ok;
            } catch (e) { #err(Error.message(e)) };
            switch r {
              case (#ok) l.stage := #verifying(c);
              case (#err e) {
                // Was it installed after all? canister_status decides before any second attempt.
                let st = try { ?(await mgmt.canister_status({ canister_id = c })) } catch (_) { null };
                switch st {
                  case (?s) {
                    if (s.module_hash != null) l.stage := #verifying(c) else {
                      retryOrFail(l, "install: " # e);
                      break steps;
                    };
                  };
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
              #ok((s, total, bal, fee, dec, admin, mint));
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
                  switch mint {
                    case (?m) { if (not L.sameAccount(m, minter())) bad #= " minter;" };
                    case null bad #= " minter;";
                  };
                  if (bad != "") { failLaunch(l, "ledger check failed:" # bad); break steps };
                  switch (s.module_hash) {
                    case (?h) Map.add(launchModules, Nat.compare, l.id, h);
                    case null {}
                  };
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
              #ok;
            } catch (e) { #err(Error.message(e)) };
            switch r {
              case (#err e) { retryOrFail(l, "hand over: " # e); break steps };
              case (#ok) { Map.add(launchHanded, Nat.compare, l.id, (to, snsRoot == ?to)); openLaunch(l, c); break steps };
            };
          };
          case _ break steps;
        };
      };
      l.busyUntil := 0;
    } finally { Set.remove(launchBuilding, Nat.compare, l.id) };
  };

  /// The part of SNS root's interface the exchange reads (root.did, get_sns_canisters_summary); Candid ignores the
  /// fields left out.
  type SnsRootRead = actor {
    get_sns_canisters_summary : shared ({ update_canister_list : ?Bool }) -> async {
      dapps : [{ canister_id : ?Principal; status : ?{ cycles : Nat } }];
    };
  };
  func rootReadDue() : Bool {
    if (now() < rootReadNext) return false;
    for ((_, (_, viaRoot)) in Map.entries(launchHanded)) { if (viaRoot) return true };
    false;
  };
  /// Reads, from each SNS root a ledger was handed to, whether the ledger is one of its registered dapps and the
  /// ledger's cycles. Its own message, which the sweep starts and never awaits. A root that does
  /// not answer leaves the last read, with its time.
  func rootReadTask() : async () {
    let roots = Map.empty<Principal, ()>();
    for ((_, (to, viaRoot)) in Map.entries(launchHanded)) { if (viaRoot) Map.add(roots, Principal.compare, to, ()) };
    for (r in Map.keys(roots)) {
      let root : SnsRootRead = actor (Principal.toText(r));
      let got = try {
        ?(await (with timeout = timeoutSec()) root.get_sns_canisters_summary({ update_canister_list = null }));
      } catch (_) { null };
      switch got {
        case (?sum) {
          let at = now();
          for ((id, (to, viaRoot)) in Map.entries(launchHanded)) {
            if (viaRoot and to == r) {
              let led = switch (Map.get(launches, Nat.compare, id)) {
                case (?l) l.ledger;
                case null null;
              };
              switch led {
                case (?c) {
                  var registered = false;
                  var cycles : ?Nat = null;
                  for (d in sum.dapps.values()) {
                    if (d.canister_id == ?c) {
                      registered := true;
                      cycles := switch (d.status) { case (?st) ?st.cycles; case null null };
                    };
                  };
                  Map.add(launchRootRead, Nat.compare, id, { registered; cycles; at });
                };
                case null {};
              };
            };
          };
        };
        case null {};
      };
    };
  };
  /// Who can upgrade launch l's ledger now, in words.
  func launchRegistration(l : LaunchRec) : Text {
    switch (Map.get(launchHanded, Nat.compare, l.id)) {
      case (?(to, true)) {
        switch (Map.get(launchRootRead, Nat.compare, l.id)) {
          case (?r) { if (r.registered) return "registered with SNS root " # Principal.toText(to) # ": the ledger is upgraded only by an adopted SNS proposal" };
          case null {};
        };
        "handed to SNS root " # Principal.toText(to) # ", not registered with it yet: until the SNS proposal that registers it (RegisterDappCanisters) passes, no one can upgrade this ledger";
      };
      case (?(to, false)) "controlled by " # Principal.toText(to) # ": that principal alone can upgrade this ledger, to any code";
      case null {
        switch (l.stage) {
          case (#paying or #creating or #installing _ or #verifying _ or #handing _) "being built: the exchange controls the ledger until the hand-over";
          case (#failed _) "not handed over: the launch failed, and the exchange controls its ledger if one was created";
          case _ "handed over before the exchange recorded to whom";
        };
      };
    };
  };

  /// Who launch ledgers are handed to: the principal in force, the setting, snsRoot and its
  /// pending value.
  public query func getLaunchControl() : async {
    launchController : Principal;
    launchControllerSetting : ?Principal;
    snsRoot : ?Principal;
    pendingSnsRoot : ??Principal;
  } {
    { launchController = launchController(); launchControllerSetting = settings.launchController; snsRoot; pendingSnsRoot };
  };

  /// The ledger is handed over: list the token, give the held fee to the DAO, open the opening round.
  func openLaunch(l : LaunchRec, c : Principal) {
    let qmin = switch (Map.get(tokens, Principal.compare, l.quote)) {
      case (?t) t.minPosition;
      case null 0;
    };
    Map.add(
      tokens,
      Principal.compare,
      c,
      {
        ledger = c;
        var fee = l.tokenFee;
        var decimals = 8 : Nat8;
        var symbol = l.symbol;
        var minPosition = (qmin * C.poolTokens(l.curve)) / settings.graduationTarget;
        var breaker = false;
        var breakerReason = "";
        var delisted = false;
        var inFlight = 0;
      },
    );
    Map.add(launchByLedger, Principal.compare, c, l.id);
    subFrom(escrow, l.quote, l.feePaid);
    addTo(daoBook, l.quote, l.feePaid);
    Map.remove(launchFeeFrom, Nat.compare, l.id);
    l.openingEnds := now() + Nat64.fromNat(settings.openingSec * 1_000_000_000);
    l.stage := #opening;
    Set.add(openingIds, Nat.compare, l.id);
  };

  func buildingLaunches() : [LaunchRec] {
    Iter.toArray(
      Iter.filter<LaunchRec>(
        Map.values(launches),
        func(l) {
          switch (l.stage) {
            case (#creating or #installing _ or #verifying _ or #handing _) true;
            case _ false;
          };
        },
      )
    );
  };

  // ── Buying and selling on the curve ──

  public type LaunchBuyArgs = {
    launch : Nat;
    amountIn : Nat;
    minOut : Nat;
    deadlineSec : ?Nat;
    to : ?Account;
    fromSubaccount : ?Blob;
  };
  public type LaunchSellArgs = {
    launch : Nat;
    amount : Nat;
    minOut : Nat;
    deadlineSec : ?Nat;
    to : ?Account;
    fromSubaccount : ?Blob;
  };

  func deadlineOf(d : ?Nat) : Nat64 {
    now() + Nat64.fromNat(Nat.min(switch d {
      case (?x) x;
      case null settings.defaultDeadlineSec;
    }, 86_400) * 1_000_000_000);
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
        switch (l.ledger) {
          case (?x) { if (b.out <= ledgerFee(x)) return ?BELOW_OUT_MSG };
          case null {};
        };
        null;
      };
      case (#graduated) ?"graduated: it trades in its pool";
      case _ ?"launch not open";
    };
  };

  public shared ({ caller }) func launchBuy(a : LaunchBuyArgs) : async { #ok : Receipt; #err : Text } {
    switch (B.first([(B.id(a.launch), B.ID_MSG), (B.amount(a.amountIn), B.AMOUNT_MSG), (B.amount(a.minOut), B.AMOUNT_MSG), (B.deadline(a.deadlineSec), B.DEADLINE_MSG)])) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    if (not subOk(a.fromSubaccount) or not acctOk(a.to)) return #err(RC.coded(SUB_MSG));
    if (paused) return #err(RC.coded("trading paused"));
    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));
    if (a.amountIn == 0) return #err(RC.coded("amount is zero"));
    let ?l = Map.get(launches, Nat.compare, a.launch) else return #err(RC.coded("no launch"));
    if (a.amountIn <= ledgerFee(l.quote)) return #err(RC.coded(BELOW_IN_MSG));
    switch (tokenOpen(l.quote)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    switch (buyCheck(l, caller, a.amountIn, a.minOut)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    let ?t = Map.get(tokens, Principal.compare, l.quote) else return #err(RC.coded("token not listed"));
    if (t.inFlight >= settings.maxInFlightPerToken) return #err(RC.coded("token busy, try again"));
    switch (await* payable([(l.quote, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn)])) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    if (paused) return #err(RC.coded("trading paused"));
    switch (tokenOpen(l.quote)) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    if (t.inFlight >= settings.maxInFlightPerToken) return #err(RC.coded("token busy, try again"));
    let r = newRow(caller, #launchBuy({ launch = a.launch; amountIn = a.amountIn; minOut = a.minOut; deadline = deadlineOf(a.deadlineSec); to = switch (a.to) {
      case (?x) x;
      case null { { owner = caller; subaccount = null } }
    } }));
    ignore newPull(r, l.quote, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn);
    await* advance(r);
    entryReply(r);
  };

  /// Selling back to the curve is an exit: no pause check, no breaker check.
  public shared ({ caller }) func launchSell(a : LaunchSellArgs) : async { #ok : Receipt; #err : Text } {
    switch (B.first([(B.id(a.launch), B.ID_MSG), (B.amount(a.amount), B.AMOUNT_MSG), (B.amount(a.minOut), B.AMOUNT_MSG), (B.deadline(a.deadlineSec), B.DEADLINE_MSG)])) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    if (not subOk(a.fromSubaccount) or not acctOk(a.to)) return #err(RC.coded(SUB_MSG));
    if (a.amount == 0) return #err(RC.coded("amount is zero"));
    let ?l = Map.get(launches, Nat.compare, a.launch) else return #err(RC.coded("no launch"));
    let ?led = l.ledger else return #err(RC.coded("launch not open"));
    if (a.amount <= ledgerFee(led)) return #err(RC.coded(BELOW_IN_MSG));
    switch (l.stage) {
      case (#live) {
        let ?s = C.planSell(l.curve, a.amount) else return #err(RC.coded("more than the curve has sold"));
        if (s.out == 0) return #err(RC.coded("nothing to fill"));
        if (s.out < a.minOut) return #err(RC.coded("output below your minimum (quote " # Nat.toText(s.out) # ")"));
        if (s.out <= ledgerFee(l.quote)) return #err(RC.coded(BELOW_OUT_MSG));
      };
      case (#opening) { if (now() < l.openingEnds) return #err(RC.coded("the opening round has not cleared")) };
      case (#graduated) return #err(RC.coded("graduated: it trades in its pool"));
      case _ return #err(RC.coded("launch not open"));
    };
    switch (await* payable([(led, { owner = caller; subaccount = a.fromSubaccount }, a.amount)])) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    let r = newRow(caller, #launchSell({ launch = a.launch; amount = a.amount; minOut = a.minOut; deadline = deadlineOf(a.deadlineSec); to = switch (a.to) {
      case (?x) x;
      case null { { owner = caller; subaccount = null } }
    } }));
    ignore newPull(r, led, { owner = caller; subaccount = a.fromSubaccount }, a.amount);
    await* advance(r);
    entryReply(r);
  };

  func buyReq(r : Row) : ?LaunchBuyReq { switch (r.kind) {
    case (#launchBuy q) ?q;
    case _ null;
  } };

  func commitLaunchBuy(r : Row, q : LaunchBuyReq, refundAll : Text -> ()) {
    if (paused) return refundAll("trading paused");
    if (now() > q.deadline) return refundAll("deadline passed");
    let ?l = Map.get(launches, Nat.compare, q.launch) else return refundAll("no launch");
    switch (tokenOpen(l.quote)) {
      case (?e) return refundAll(e);
      case null {}
    };
    switch (Map.get(openingBreakers, Nat.compare, l.id)) {
      case (?w) return refundAll("launch stopped: " # w);
      case null {};
    };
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
        if (b.out <= ledgerFee(led)) return refundAll(BELOW_OUT_MSG);
        // a buy that sells the last of S graduates the launch in this same step; build that first.
        let grad = if (b.graduates) {
          switch (planGraduation(l, led, C.realQuote(l.curve) + b.used - b.fee)) {
            case (#ok g) ?g;
            case (#err e) return refundAll("graduation: " # e);
          };
        } else null;
        subFrom(escrow, l.quote, q.amountIn);
        C.applyBuy(l.curve, b);
        addTo(daoBook, l.quote, b.fee);
        addLeg(r, led, r.caller, q.to, b.out, "tokens bought");
        addLeg(r, l.quote, r.caller, backTo(r, l.quote), b.back, "unused input");
        switch grad {
          case (?g) graduate(l, g);
          case null {}
        };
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
    switch (Map.get(openingBreakers, Nat.compare, l.id)) {
      case (?w) return refundAll("launch stopped: " # w);
      case null {};
    };
    if (l.stage == #opening and now() >= l.openingEnds and not paused) { clearOpening(l); meterClearPeak() };
    let ?led = l.ledger else return refundAll("launch not open");
    if (l.stage != #live) return refundAll(if (l.stage == #graduated) "graduated: it trades in its pool" else "launch not open");
    let ?s = C.planSell(l.curve, q.amount) else return refundAll("more than the curve has sold");
    if (s.out == 0) return refundAll("nothing to fill");
    if (s.out < q.minOut) return refundAll("output below your minimum");
    if (s.out <= ledgerFee(l.quote)) return refundAll(BELOW_OUT_MSG);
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
    let tokenFee = switch (l.ledger) {
      case (?x) ledgerFee(x);
      case null 0;
    };
    label fix loop {
      var failing : ?Nat = null;
      var k = 0;
      for ((_, got, _) in plan.fills.values()) { if (got == 0 or got < orders[k].1.minOut or got <= tokenFee) failing := ?k; k += 1 };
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
  type Graduation = {
    pool : P.Pool;
    token0 : Principal;
    token1 : Principal;
    position : Nat;
    lower : Int;
    upper : Int;
    left0 : Nat;
    left1 : Nat;
    put0 : Nat;
    put1 : Nat;
    side : ?{ position : Nat; lower : Int; upper : Int; put0 : Nat; put1 : Nat };
  };

  func floorTick(a : Int, b : Int) : Int { let q = a / b; if (a % b != 0 and ((a < 0) != (b < 0))) q - 1 else q };

  /// Mints the priced-out tokens `n` of the launch token `led` as a locked position wholly on that token's side of
  /// the pool's price: from the next tick boundary past the price to the end of the full range. The price does not
  /// move. Returns the position (or none, when no liquidity fits) and the units it leaves unused.
  func mintSide(pool : P.Pool, led : Principal, t0 : Principal, n : Nat, lower : Int, upper : Int) : {
    #ok : (?{ position : Nat; lower : Int; upper : Int; put0 : Nat; put1 : Nat }, Nat, Nat);
    #err : Text;
  } {
    if (n == 0) return #ok((null, 0, 0));
    let isZero = t0 == led;
    let (lo, hi) = if (isZero) ((floorTick(pool.tick, pool.spacing) + 1) * pool.spacing, upper) else (lower, floorTick(pool.tick, pool.spacing) * pool.spacing);
    // Within the settings' bounds the graduation price is far inside the tick range, so lo < hi.
    if (lo >= hi) return #err("no room beside the price");
    let ?sl = TM.getSqrtRatioAtTick(lo) else return #err("tick");
    let ?su = TM.getSqrtRatioAtTick(hi) else return #err("tick");
    var liq = liquidityForAmounts(pool.sqrtPriceX96, sl, su, if (isZero) n else 0, if (isZero) 0 else n);
    if (liq >= 2 ** 127) liq := 2 ** 127 - 1;
    var tries = 0;
    label fit while (liq > 0 and tries < 8) {
      let (n0, n1) = amountsFor(pool, lo, hi, sl, su, liq);
      if ((if (isZero) n0 else n1) <= n and (if (isZero) n1 else n0) == 0) break fit;
      liq -= 1;
      tries += 1;
    };
    if (liq == 0) return #ok((null, if (isZero) n else 0, if (isZero) 0 else n));
    let posId = newId();
    switch (P.mint(pool, posId, lo, hi, liq)) {
      case (#err e) #err("side mint: " # e);
      case (#ok((u0, u1))) {
        if ((if (isZero) u1 else u0) != 0 or (if (isZero) u0 else u1) > n) return #err("side amounts do not fit");
        let used = if (isZero) u0 else u1;
        #ok((?{ position = posId; lower = lo; upper = hi; put0 = u0; put1 = u1 }, if (isZero) n - used : Nat else 0, if (isZero) 0 else n - used : Nat));
      };
    };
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
      liq -= 1;
      tries += 1;
    };
    if (liq == 0) return #err("no liquidity");
    let posId = newId();
    switch (P.mint(pool, posId, lower, upper, liq)) {
      case (#err e) #err("mint: " # e);
      case (#ok((u0, u1))) {
        if (u0 > a0 or u1 > a1) return #err("amounts do not fit");
        switch (mintSide(pool, led, t0, pricedOut(l), lower, upper)) {
          case (#err e) #err(e);
          case (#ok((side, s0, s1))) #ok({
            pool;
            token0 = t0;
            token1 = t1;
            position = posId;
            lower;
            upper;
            left0 = a0 - u0 + s0 : Nat;
            left1 = a1 - u1 + s1 : Nat;
            put0 = u0;
            put1 = u1;
            side;
          });
        };
      };
    };
  };

  /// Registers the graduation pool and its locked position (synchronous, after the buy is applied).
  func graduate(l : LaunchRec, g : Graduation) {
    // Units the full-range position could not use go into the pool as fees.
    P.addFees(g.pool, true, g.left0);
    P.addFees(g.pool, false, g.left1);
    let rec : PoolRec = { pool = g.pool; token0 = g.token0; token1 = g.token1 };
    Map.add(pools, Nat.compare, g.pool.id, rec);
    Map.add(rings, Nat.compare, g.pool.id, SO.newRing(sec(now())));
    Map.add(pairs, Text.compare, pairKey(g.token0, g.token1, g.pool.fee), g.pool.id);
    Map.add(activity, Nat.compare, g.pool.id, newRings(now()));
    Map.add(positions, Nat.compare, g.position, { owner = self_(); pool = g.pool.id; locked = true });
    own(self_(), g.position, g.put0, g.put1);
    switch (g.side) {
      case (?s) {
        Map.add(positions, Nat.compare, s.position, { owner = self_(); pool = g.pool.id; locked = true });
        Map.add(sidePositions, Nat.compare, l.id, s.position);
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
    if (not B.id(id)) return #err(RC.coded(B.ID_MSG));
    let ?l = Map.get(launches, Nat.compare, id) else return #err(RC.coded("no launch"));
    let (?pid, ?posId) = (l.pool, l.position) else return #err(RC.coded("not graduated"));
    let ?rec = Map.get(pools, Nat.compare, pid) else return #err(RC.coded("no pool"));
    // The full-range position, and the side position when the opening round priced tokens out.
    let ids = switch (Map.get(sidePositions, Nat.compare, id)) {
      case (?s) [posId, s];
      case null [posId];
    };
    // Every position is checked before any is touched, so a refusal leaves the pool as it was.
    for (p in ids.values()) { if (Map.get(rec.pool.positions, Nat.compare, p) == null) return #err(RC.coded("no position")) };
    // a token's fees are taken only when the creator's share of them (the whole, at creatorFeeBps 0) is above its
    // ledger fee: the rest stays in the positions and keeps adding up. Read before any write.
    var e0 = 0;
    var e1 = 0;
    for (p in ids.values()) { let (a, b) = P.earned(rec.pool, p); e0 += a; e1 += b };
    func above(e : Nat, token : Principal) : Bool {
      let share = if (settings.creatorFeeBps == 0) e else (e * settings.creatorFeeBps) / 10_000;
      share > feeOf(token);
    };
    let take0 = above(e0, rec.token0);
    let take1 = above(e1, rec.token1);
    if (not take0 and not take1) return #err(RC.coded("the fees are below the ledger fee; they stay in the pool's positions and keep adding up")); // nothing is written
    var c0 = 0;
    var c1 = 0;
    for (p in ids.values()) {
      switch (P.burn(rec.pool, p, 0)) {
        case (#err e) Runtime.trap("update: " # e);
        case (#ok _) {}
      };
      switch (P.collect(rec.pool, p, if take0 U.MAX_U128 else 0, if take1 U.MAX_U128 else 0)) {
        case (#ok((a, b))) { c0 += a; c1 += b; paid(p, 0, 0, a, b) };
        case (#err e) Runtime.trap("collect: " # e);
      };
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
    #ok(receipt(r));
  };

  // ── Launch views ──

  public type LaunchView = {
    id : Nat;
    creator : Principal;
    name : Text;
    symbol : Text;
    ledger : ?Principal;
    quote : Principal;
    stage : Text;
    q0 : Nat;
    t0 : Nat;
    s : Nat;
    supply : Nat;
    poolTokens : Nat;
    q : Nat;
    t : Nat;
    sold : Nat;
    realQuote : Nat;
    feeBps : Nat;
    openingEnds : Nat64;
    openingNet : Nat;
    openingCapNet : Nat;
    creatorNet : Nat;
    creatorCapNet : Nat;
    // Always true: the creator's cap and "buys only in the opening round" bind the creator's principal, not the
    // person, who can buy through other principals. openingCapNet binds every buyer.
    creatorLimitsPerPrincipal : Bool;
    openingOrders : [Nat];
    pool : ?Nat;
    position : ?Nat;
    attempts : Nat;
    pricedOut : Nat;
    sidePosition : ?Nat;
    waiting : ?Text; // why a launch being built waits at its step (the cycles floor)
    createsSent : Nat; // create_canister calls sent for this launch
    createsLost : Nat; // of those, the ones whose answer was never seen: each may have left an unused canister
    controller : ?Principal; // whom the ledger was handed to (null before the hand-over, or if not recorded)
    registration : Text; // who can upgrade the ledger now
    ledgerCycles : ?Nat; // the ledger's cycles as its SNS root last reported them
    rootReadAt : ?Nat64; // when that root was last read for this ledger
  };

  func launchStage(s : LaunchStage) : Text {
    switch s {
      case (#paying) "paying";
      case (#creating) "creating";
      case (#installing _) "installing";
      case (#verifying _) "verifying";
      case (#handing _) "handing over";
      case (#opening) "opening round";
      case (#live) "live";
      case (#graduated) "graduated";
      case (#failed w) "failed: " # w;
    };
  };

  func launchView(l : LaunchRec) : LaunchView {
    let c = l.curve;
    {
      id = l.id;
      creator = l.creator;
      name = l.name;
      symbol = l.symbol;
      ledger = l.ledger;
      quote = l.quote;
      stage = launchStage(l.stage);
      q0 = c.q0;
      t0 = c.t0;
      s = c.s;
      supply = C.supply(c);
      poolTokens = C.poolTokens(c);
      q = c.q;
      t = c.t;
      sold = c.sold;
      realQuote = C.realQuote(c);
      feeBps = c.feeBps;
      openingEnds = l.openingEnds;
      openingNet = l.openingNet;
      openingCapNet = l.openingCapNet;
      creatorNet = l.creatorNet;
      creatorCapNet = l.creatorCapNet;
      creatorLimitsPerPrincipal = true;
      openingOrders = List.toArray(l.opening);
      pool = l.pool;
      position = l.position;
      attempts = l.attempts;
      pricedOut = pricedOut(l);
      sidePosition = Map.get(sidePositions, Nat.compare, l.id);
      waiting = Map.get(launchWaiting, Nat.compare, l.id);
      createsSent = launchCount(launchCreatesSent, l.id);
      createsLost = launchCreatesLost(l);
      controller = switch (Map.get(launchHanded, Nat.compare, l.id)) {
        case (?(p, _)) ?p;
        case null null;
      };
      registration = launchRegistration(l);
      ledgerCycles = switch (Map.get(launchRootRead, Nat.compare, l.id)) {
        case (?r) r.cycles;
        case null null;
      };
      rootReadAt = switch (Map.get(launchRootRead, Nat.compare, l.id)) {
        case (?r) ?r.at;
        case null null;
      };
    };
  };

  public query func getLaunch(id : Nat) : async ?LaunchView {
    if (not B.id(id)) return null;
    switch (Map.get(launches, Nat.compare, id)) {
      case (?l) ?launchView(l);
      case null null;
    };
  };
  public shared query ({ caller }) func listLaunches() : async [LaunchView] {
    unpagedRead(caller);
    Iter.toArray(Iter.map<LaunchRec, LaunchView>(Map.values(launches), launchView));
  };
  public shared query ({ caller }) func launchQuoteBuy(id : Nat, gross : Nat) : async ?C.Buy {
    heavyRead(caller);
    launchQuoteBuyRead(id, gross);
  };
  func launchQuoteBuyRead(id : Nat, gross : Nat) : ?C.Buy {
    if (not B.id(id) or not B.amount(gross)) return null;
    switch (Map.get(launches, Nat.compare, id)) {
      case (?l) ?C.planBuy(l.curve, gross);
      case null null;
    };
  };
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
    ?{ tokens; fee; roundNet; fits = roundNet <= l.openingCapNet };
  };
  public query func launchQuoteSell(id : Nat, n : Nat) : async ?C.Sell {
    if (not B.id(id) or not B.amount(n)) return null;
    switch (Map.get(launches, Nat.compare, id)) {
      case (?l) C.planSell(l.curve, n);
      case null null;
    };
  };
  public query func daoBookView() : async [(Principal, Nat)] { Iter.toArray(Map.entries(daoBook)) };
  public query func getLaunchWasmHash() : async ?Blob { launchWasmHash };

  // ── DAO functions: each SNS generic function is a target that traps when it refuses and a validator ──
  // That returns #Ok with the change in plain words, or #Err. Both run the same check.

  public type Validation = { #Ok : Text; #Err : Text };
  func val(r : { #ok : Text; #err : Text }) : Validation { switch r {
    case (#ok t) #Ok(t);
    case (#err e) #Err(e);
  } };
  func requireGov(caller : Principal) { if (not isGov(caller)) Runtime.trap("governance only") };

  /// Every rule a full settings record must meet: the hard bounds and the launch quote token rule.
  func settingsRefusal(s : S.Settings) : ?Text {
    switch (S.check(s)) {
      case (?e) return ?e;
      case null {}
    };
    if (s.launchController == ?self_()) return ?"launchController may not be the exchange itself";
    if (s.launchQuote != settings.launchQuote) {
      // a new launch quote token must be listed (launch() also refuses while it is not listed and open).
      switch (Map.get(tokens, Principal.compare, s.launchQuote)) {
        case (?t) { if (t.delisted) return ?"launch quote token is delisted" };
        case null return ?"launch quote token is not listed";
      };
      if (Map.get(launchByLedger, Principal.compare, s.launchQuote) != null) return ?"a launch token cannot be the launch quote token";
    };
    null;
  };

  func schedule<system>(s : S.Settings) : Nat64 {
    let at = now() + Nat64.fromNat(settings.settingsDelaySec * 1_000_000_000);
    pendingSettings := ?{ settings = s; at };
    kick<system>(); // the sweep's timer is set for the second the change comes into force
    at;
  };

  /// The large-order settings a change is applied over: the pending ones when there are some.
  func roundsBase() : S.Rounds {
    switch (pendingRounds) {
      case (?v) v;
      case null roundsSet;
    };
  };
  /// The large-order settings after a change (null when it changes none), checked against their bounds.
  func roundsPlan(c : S.Change) : { #ok : ?S.Rounds; #err : Text } {
    if (not S.roundsChanged(c)) return #ok(null);
    let v = S.roundsMerge(roundsBase(), c);
    switch (S.roundsCheck(v)) {
      case (?e) #err(e);
      case null #ok(?v);
    };
  };

  /// The pool-opening settings a change is applied over: the pending ones when there are some.
  func poolOpenBase() : S.PoolOpen {
    switch (pendingPoolOpen) {
      case (?v) v;
      case null poolOpenSet;
    };
  };
  /// The pool-opening settings after a change (null when it changes none), checked against their bounds.
  func poolOpenPlan(c : S.Change) : { #ok : ?S.PoolOpen; #err : Text } {
    if (not S.poolOpenChanged(c)) return #ok(null);
    let v = S.poolOpenMerge(poolOpenBase(), c);
    switch (S.poolOpenCheck(v)) {
      case (?e) #err(e);
      case null #ok(?v);
    };
  };

  /// A change is applied over the pending settings when there are some, otherwise over the current ones.
  func changePlan(c : S.Change, money : Bool) : {
    #ok : (S.Settings, ?Nat, ?S.Standing, ?[S.LedgerModule], Text);
    #err : Text;
  } {
    if (S.isEmpty(c)) return #err("nothing to change");
    if (c.largeOrderBps != null) return #err("largeOrderBps is retired: a large order is set by roundEntryBps (a share of the first pool's reserve)");
    if (money and S.hasTrading(c)) return #err("this change has trading settings: they go through dao_settings");
    if (not money and S.hasMoney(c)) return #err("this change moves money or charges: it goes through dao_fee_settings");
    let base = switch (pendingSettings) {
      case (?ps) ps.settings;
      case null settings;
    };
    let s = S.merge(base, c);
    switch (settingsRefusal(s)) {
      case (?e) return #err(e);
      case null {}
    };
    let baseRet = switch (pendingRetentionSec) {
      case (?v) v;
      case null retentionSec;
    };
    let ret : ?Nat = switch (c.retentionSec) {
      case (?v) { switch (S.retentionCheck(v)) {
        case (?e) return #err(e);
        case null {}
      }; ?v };
      case null pendingRetentionSec;
    };
    switch (c.routePlans) {
      case (?v) { switch (S.routePlansCheck(v)) {
        case (?e) return #err(e);
        case null {}
      } };
      case null {};
    };
    switch (c.cyclesReserve) {
      case (?v) { switch (S.cyclesReserveCheck(v)) {
        case (?e) return #err(e);
        case null {}
      } };
      case null {};
    };
    switch (c.standingCheckBudget) {
      case (?v) { switch (S.standingCheckBudgetCheck(v)) {
        case (?e) return #err(e);
        case null {}
      } };
      case null {};
    };
    switch (c.snsRoot) {
      case (?v) { switch (S.snsRootCheck(v)) {
        case (?e) return #err(e);
        case null {}
      } };
      case null {};
    };
    switch (c.maxLauncherShareBps) {
      case (?v) { switch (S.maxLauncherShareBpsCheck(v)) {
        case (?e) return #err(e);
        case null {}
      } };
      case null {};
    };
    switch (c.maxLaunchListingsPerDay) {
      case (?v) { switch (S.maxLaunchListingsPerDayCheck(v)) {
        case (?e) return #err(e);
        case null {}
      } };
      case null {};
    };
    switch (c.maxReserveSec) {
      case (?v) { switch (S.maxReserveSecCheck(v)) {
        case (?e) return #err(e);
        case null {}
      } };
      case null {};
    };
    switch (c.upgradeNoticeSec) {
      case (?v) { switch (S.upgradeNoticeSecCheck(v)) {
        case (?e) return #err(e);
        case null {}
      } };
      case null {};
    };
    switch (c.historyArchiveBytes) {
      case (?v) { switch (S.historyArchiveBytesCheck(v)) {
        case (?e) return #err(e);
        case null {}
      } };
      case null {};
    };
    let baseStd = switch (pendingStanding) {
      case (?v) v;
      case null standingSet;
    };
    let std : ?S.Standing = if (S.standingChanged(c)) {
      let v = S.standingMerge(baseStd, c);
      switch (S.standingCheck(v)) {
        case (?e) return #err(e);
        case null {}
      };
      ?v;
    } else pendingStanding;
    let baseMods = switch (pendingModules) {
      case (?v) v;
      case null ledgerModules;
    };
    let mods : ?[S.LedgerModule] = switch (c.ledgerModules) {
      case (?v) {
        switch (S.modulesCheck(v)) {
          case (?e) return #err(e);
          case null {}
        };
        switch (modulesRemovalRefusal(v)) {
          case (?e) return #err(e);
          case null {}
        };
        ?v;
      };
      case null pendingModules;
    };
    let d0 = do {
      let a = S.describe(base, c);
      let b = S.standingDescribe(baseStd, c);
      if (a == "") b else if (b == "") a else a # "; " # b;
    };
    let d1m = do { let m = S.modulesDescribe(baseMods, c); if (m == "") d0 else if (d0 == "") m else d0 # "; " # m };
    let d1p = switch (poolOpenPlan(c)) {
      case (#err e) return #err(e);
      case (#ok null) d1m;
      case (#ok(?_)) {
        let m = S.poolOpenDescribe(poolOpenBase(), c);
        if (d1m == "") m else d1m # "; " # m;
      };
    };
    let d1 = switch (roundsPlan(c)) {
      case (#err e) return #err(e);
      case (#ok null) d1p;
      case (#ok(?_)) {
        let m = S.roundsDescribe(roundsBase(), c);
        if (d1p == "") m else d1p # "; " # m;
      };
    };
    let d = switch (c.retentionSec) {
      case (?v) {
        let t = "retentionSec " # Nat.toText(baseRet) # " -> " # Nat.toText(v);
        if (d1 == "") t else d1 # "; " # t;
      };
      case null d1;
    };
    let d2 = switch (c.routePlans) {
      case (?v) {
        let was = switch (pendingRoutePlans) {
          case (?p) p;
          case null routePlans;
        };
        let t = "routePlans " # Nat.toText(was) # " -> " # Nat.toText(v);
        if (d == "") t else d # "; " # t;
      };
      case null d;
    };
    let note = switch (pendingSettings) {
      case (?_) " (applied over the settings already waiting; their delay starts again)";
      case null "";
    };
    let d3 = switch (c.cyclesReserve) {
      case (?v) {
        let was = switch (pendingCyclesReserve) {
          case (?p) p;
          case null cyclesReserve;
        };
        let t = "cyclesReserve " # Nat.toText(was) # " -> " # Nat.toText(v);
        if (d2 == "") t else d2 # "; " # t;
      };
      case null d2;
    };
    let d4 = switch (c.standingCheckBudget) {
      case (?v) {
        let was = switch (pendingStandingCheckBudget) {
          case (?p) p;
          case null standingCheckBudget;
        };
        let t = "standingCheckBudget " # Nat.toText(was) # " -> " # Nat.toText(v);
        if (d3 == "") t else d3 # "; " # t;
      };
      case null d3;
    };
    let d5 = switch (c.snsRoot) {
      case (?v) {
        let was = switch (pendingSnsRoot) {
          case (?p) p;
          case null snsRoot;
        };
        func show(x : ?Principal) : Text { switch x { case (?p) Principal.toText(p); case null "none" } };
        let t = "snsRoot " # show(was) # " -> " # show(v);
        if (d4 == "") t else d4 # "; " # t;
      };
      case null d4;
    };
    let d6 = switch (c.maxLauncherShareBps) {
      case (?v) {
        let was = switch (pendingMaxLauncherShareBps) {
          case (?p) p;
          case null maxLauncherShareBps;
        };
        let t = "maxLauncherShareBps " # Nat.toText(was) # " -> " # Nat.toText(v);
        if (d5 == "") t else d5 # "; " # t;
      };
      case null d5;
    };
    let d7 = switch (c.historyArchiveBytes) {
      case (?v) {
        let was = switch (pendingHistoryArchiveBytes) {
          case (?p) p;
          case null historyArchiveBytes;
        };
        let t = "historyArchiveBytes " # Nat.toText(was) # " -> " # Nat.toText(v);
        if (d6 == "") t else d6 # "; " # t;
      };
      case null d6;
    };
    let d8 = switch (c.maxLaunchListingsPerDay) {
      case (?v) {
        let was = switch (pendingMaxLaunchListingsPerDay) {
          case (?p) p;
          case null maxLaunchListingsPerDay;
        };
        let t = "maxLaunchListingsPerDay " # Nat.toText(was) # " -> " # Nat.toText(v);
        if (d7 == "") t else d7 # "; " # t;
      };
      case null d7;
    };
    let d9 = switch (c.maxReserveSec) {
      case (?v) {
        let was = switch (pendingMaxReserveSec) {
          case (?p) p;
          case null maxReserveSec;
        };
        let t = "maxReserveSec " # Nat.toText(was) # " -> " # Nat.toText(v);
        if (d8 == "") t else d8 # "; " # t;
      };
      case null d8;
    };
    let d10 = switch (c.upgradeNoticeSec) {
      case (?v) {
        let was = switch (pendingUpgradeNoticeSec) {
          case (?p) p;
          case null upgradeNoticeSec;
        };
        let t = "upgradeNoticeSec " # Nat.toText(was) # " -> " # Nat.toText(v);
        if (d9 == "") t else d9 # "; " # t;
      };
      case null d9;
    };
    #ok((s, ret, std, mods, d10 # "; effective " # Nat.toText(settings.settingsDelaySec) # " seconds after execution" # note));
  };

  public shared func validate_dao_settings(c : S.Change) : async Validation {
    switch (await* readUnrecordedModules(c)) {
      case (?e) return #Err(e);
      case null {}
    };
    val(switch (changePlan(c, false)) {
      case (#ok((_, _, _, _, t))) #ok("Exchange trading settings: " # t);
      case (#err e) #err(RC.coded(e));
    });
  };
  public shared ({ caller }) func dao_settings(c : S.Change) : async () {
    requireGov(caller);
    switch (await* readUnrecordedModules(c)) {
      case (?e) Runtime.trap(e);
      case null {}
    };
    switch (changePlan(c, false)) {
      case (#ok((s, r, st, m, _))) {
        ignore schedule<system>(s);
        pendingRetentionSec := r;
        pendingRoutePlans := (switch (c.routePlans) {
          case (?v) ?v;
          case null pendingRoutePlans;
        });
        pendingCyclesReserve := (switch (c.cyclesReserve) {
          case (?v) ?v;
          case null pendingCyclesReserve;
        });
        pendingStandingCheckBudget := (switch (c.standingCheckBudget) {
          case (?v) ?v;
          case null pendingStandingCheckBudget;
        });
        pendingSnsRoot := (switch (c.snsRoot) {
          case (?v) ?v;
          case null pendingSnsRoot;
        });
        pendingMaxLauncherShareBps := (switch (c.maxLauncherShareBps) {
          case (?v) ?v;
          case null pendingMaxLauncherShareBps;
        });
        pendingHistoryArchiveBytes := (switch (c.historyArchiveBytes) {
          case (?v) ?v;
          case null pendingHistoryArchiveBytes;
        });
        pendingMaxLaunchListingsPerDay := (switch (c.maxLaunchListingsPerDay) {
          case (?v) ?v;
          case null pendingMaxLaunchListingsPerDay;
        });
        pendingMaxReserveSec := (switch (c.maxReserveSec) {
          case (?v) ?v;
          case null pendingMaxReserveSec;
        });
        pendingUpgradeNoticeSec := (switch (c.upgradeNoticeSec) {
          case (?v) ?v;
          case null pendingUpgradeNoticeSec;
        });
        pendingStanding := st;
        pendingModules := m;
        switch (poolOpenPlan(c)) {
          case (#ok(?v)) pendingPoolOpen := ?v;
          case _ {};
        };
        switch (roundsPlan(c)) {
          case (#ok(?v)) pendingRounds := ?v;
          case _ {};
        };
      };
      case (#err e) Runtime.trap(e);
    };
  };
  public shared func validate_dao_fee_settings(c : S.Change) : async Validation {
    switch (await* readUnrecordedModules(c)) {
      case (?e) return #Err(e);
      case null {}
    };
    val(switch (changePlan(c, true)) {
      case (#ok((_, _, _, _, t))) #ok("Exchange fees and money settings: " # t);
      case (#err e) #err(RC.coded(e));
    });
  };
  public shared ({ caller }) func dao_fee_settings(c : S.Change) : async () {
    requireGov(caller);
    switch (await* readUnrecordedModules(c)) {
      case (?e) Runtime.trap(e);
      case null {}
    };
    switch (changePlan(c, true)) {
      case (#ok((s, r, st, m, _))) {
        ignore schedule<system>(s);
        pendingRetentionSec := r;
        pendingRoutePlans := (switch (c.routePlans) {
          case (?v) ?v;
          case null pendingRoutePlans;
        });
        pendingCyclesReserve := (switch (c.cyclesReserve) {
          case (?v) ?v;
          case null pendingCyclesReserve;
        });
        pendingStandingCheckBudget := (switch (c.standingCheckBudget) {
          case (?v) ?v;
          case null pendingStandingCheckBudget;
        });
        pendingSnsRoot := (switch (c.snsRoot) {
          case (?v) ?v;
          case null pendingSnsRoot;
        });
        pendingMaxLauncherShareBps := (switch (c.maxLauncherShareBps) {
          case (?v) ?v;
          case null pendingMaxLauncherShareBps;
        });
        pendingHistoryArchiveBytes := (switch (c.historyArchiveBytes) {
          case (?v) ?v;
          case null pendingHistoryArchiveBytes;
        });
        pendingMaxLaunchListingsPerDay := (switch (c.maxLaunchListingsPerDay) {
          case (?v) ?v;
          case null pendingMaxLaunchListingsPerDay;
        });
        pendingMaxReserveSec := (switch (c.maxReserveSec) {
          case (?v) ?v;
          case null pendingMaxReserveSec;
        });
        pendingUpgradeNoticeSec := (switch (c.upgradeNoticeSec) {
          case (?v) ?v;
          case null pendingUpgradeNoticeSec;
        });
        pendingStanding := st;
        pendingModules := m;
        switch (poolOpenPlan(c)) {
          case (#ok(?v)) pendingPoolOpen := ?v;
          case _ {};
        };
        switch (roundsPlan(c)) {
          case (#ok(?v)) pendingRounds := ?v;
          case _ {};
        };
      };
      case (#err e) Runtime.trap(e);
    };
  };

  /// Function 1212: lower the pool-opening fee, its MENES bounds, the least value of a new priced pool, or the least
  /// value of a priced pool that routes pass through, IN FORCE WHEN THE PROPOSAL EXECUTES. A lower value only makes
  /// opening a pool cheaper or easier (S.poolOpenEaseRefusal), so it needs no warning: the settings delay protects
  /// people from a change against them, and this door can make none. Every raise, and every other setting, keeps the
  /// delay (dao_fee_settings, dao_settings). The settings waiting for their delay are left as they are; while a
  /// pool-opening change waits, this door refuses, so the waiting change cannot later undo the lower values.
  func easePlan(c : S.Change) : { #ok : (S.PoolOpen, Text); #err : Text } {
    switch (pendingPoolOpen) {
      case (?_) return #err("a pool-opening change is waiting for the settings delay: this door changes the settings in force only while none waits");
      case null {};
    };
    switch (S.poolOpenEaseRefusal(poolOpenSet, c)) {
      case (?e) return #err(e);
      case null {};
    };
    let v = S.poolOpenMerge(poolOpenSet, c);
    switch (S.poolOpenCheck(v)) {
      case (?e) return #err(e);
      case null {};
    };
    #ok((v, S.poolOpenDescribe(poolOpenSet, c) # "; in force when this proposal executes (every value only lowers); settings waiting for their delay are unchanged"));
  };
  public shared func validate_dao_ease_pool_open(c : S.Change) : async Validation {
    val(switch (easePlan(c)) {
      case (#ok((_, t))) #ok("Exchange pool opening made easier: " # t);
      case (#err e) #err(RC.coded(e));
    });
  };
  public shared ({ caller }) func dao_ease_pool_open(c : S.Change) : async () {
    requireGov(caller);
    switch (easePlan(c)) {
      case (#ok((v, _))) poolOpenSet := v;
      case (#err e) Runtime.trap(e);
    };
  };

  // Listing.

  /// reserveFor: a reservation of the token's first pools for a holder, for a number of seconds from the execution (at
  /// most maxReserveSec). On a token with a reservation that holds, it may only shorten it (same holder, an end no later);
  /// seconds = 0 ends it.
  public type ListArg = { ledger : Principal; minPosition : Nat; delist : Bool; reserveFor : ?{ holder : Principal; seconds : Nat } };
  /// Why a DAO listing's reservation is refused now, or null.
  func reservePlain(a : ListArg) : ?Text {
    let ?rf = a.reserveFor else return null;
    if (a.delist) return ?"a delisting names no reservation";
    if (Principal.isAnonymous(rf.holder) or rf.holder == self_()) return ?"not a holder's principal";
    if (rf.seconds > maxReserveSec) return ?("a reservation is at most maxReserveSec (" # Nat.toText(maxReserveSec) # " seconds)");
    switch (liveReservation(a.ledger)) {
      case (?rv) {
        if (rv.holder != rf.holder) return ?("the token is reserved for " # Principal.toText(rv.holder) # " until second " # Nat64.toText(rv.until) # ": a reservation is only shortened, never given to another holder");
        if (secNow() + Nat64.fromNat(rf.seconds) > rv.until) return ?("the token is reserved until second " # Nat64.toText(rv.until) # ": a reservation is only shortened, never lengthened");
      };
      case null { if (rf.seconds == 0) return ?"no reservation holds on this token: nothing to end" };
    };
    null;
  };
  func reserveText(a : ListArg) : Text {
    let ?rf = a.reserveFor else return "";
    let now0 = switch (liveReservation(a.ledger)) {
      case (?rv) " (now: until second " # Nat64.toText(rv.until) # ")";
      case null "";
    };
    if (rf.seconds == 0) "; ends the reservation of its first pools for " # Principal.toText(rf.holder) # now0
    else "; reserves its first pools for " # Principal.toText(rf.holder) # " for " # Nat.toText(rf.seconds) # " seconds after execution" # now0;
  };
  func reserveApply(a : ListArg) {
    let ?rf = a.reserveFor else return;
    if (rf.seconds == 0) Map.remove(reservations, Principal.compare, a.ledger)
    else Map.add(reservations, Principal.compare, a.ledger, { holder = rf.holder; until = secNow() + Nat64.fromNat(rf.seconds) });
  };
  func listPlain(a : ListArg) : ?Text {
    if (Principal.isAnonymous(a.ledger) or a.ledger == self_()) return ?"not a ledger canister id";
    if (a.delist) {
      let ?t = Map.get(tokens, Principal.compare, a.ledger) else return ?"not listed";
      if (t.delisted) return ?"already delisted";
      if (a.ledger == settings.launchQuote) return ?"the launch quote token cannot be delisted";
    } else {
      if (a.minPosition > 1_000_000_000_000_000_000) return ?"smallest position above 10^18 units";
    };
    null;
  };
  public shared func validate_dao_list_token(a : ListArg) : async Validation {
    if (not B.amount(a.minPosition)) return #Err(B.AMOUNT_MSG);
    switch (listPlain(a)) {
      case (?e) return #Err(e);
      case null {}
    };
    switch (reservePlain(a)) {
      case (?e) return #Err(e);
      case null {}
    };
    if (a.delist) {
      let sym = switch (Map.get(tokens, Principal.compare, a.ledger)) {
        case (?t) t.symbol;
        case null "";
      };
      return #Ok("Delist " # sym # " (" # Principal.toText(a.ledger) # "): no new pools, swaps or positions in it; every exit stays open");
    };
    let l = L.actorOf(a.ledger);
    try {
      let f = await (with timeout = timeoutSec()) l.icrc1_fee();
      let d = await (with timeout = timeoutSec()) l.icrc1_decimals();
      let s = await (with timeout = timeoutSec()) l.icrc1_symbol();
      let (mh, mn) = switch (await* moduleKnown(a.ledger)) {
        case (#ok((h, n, _))) (h, n);
        case (#err e or #unknown e) return #Err(e);
      };
      let how = switch (await* blockLog(a.ledger)) {
        case (#icrc3) "ICRC-3";
        case (#icp) "the ICP ledger's query_blocks";
        case (#none e) return #Err(e);
      };
      let was = switch (Map.get(tokens, Principal.compare, a.ledger)) {
        case (?t) " (now: smallest position " # Nat.toText(t.minPosition) # (if (t.delisted) ", delisted)" else ")");
        case null "";
      };
      #Ok(
        "List " # s # " by its ledger " # Principal.toText(a.ledger) # ": ledger fee " # Nat.toText(f) # ", " # Nat.toText(Nat8.toNat(d)) #
        " decimals, smallest position " # Nat.toText(a.minPosition) # " units, blocks read through " # how # ", module " # mh # " (" # mn # ")" # was # reserveText(a)
      );
    } catch (e) { #Err("the ledger did not answer: " # Error.message(e)) };
  };
  public shared ({ caller }) func dao_list_token(a : ListArg) : async () {
    if (not B.amount(a.minPosition)) Runtime.trap(B.AMOUNT_MSG);
    requireGov(caller);
    switch (listPlain(a)) {
      case (?e) Runtime.trap(e);
      case null {}
    };
    switch (reservePlain(a)) {
      case (?e) Runtime.trap(e);
      case null {}
    };
    if (a.delist) {
      let ?t = Map.get(tokens, Principal.compare, a.ledger) else Runtime.trap("not listed");
      t.delisted := true;
      return;
    };
    switch (await* listTokenDo(a.ledger, a.minPosition)) {
      case (#ok) {};
      case (#err e) Runtime.trap(e);
    };
    // asked again after the ledger calls: a reservation may have changed meanwhile
    switch (reservePlain(a)) {
      case (?e) Runtime.trap(e);
      case null {}
    };
    reserveApply(a);
  };

  // Listing by a registered launcher (function 1207 with canList).

  public type LaunchListArg = { ledger : Principal; minPosition : Nat };
  let NOT_LISTER_MSG = "only a launcher registered to list tokens lists one";
  let LISTED_MSG = "this token is already listed";
  let RELIST_MSG = "this token was delisted: only governance lists it again";

  /// The times of a launcher's listings in the last 24 hours.
  func recentListings(launcher : Principal) : [Nat64] {
    let t = now();
    switch (Map.get(launchListings, Principal.compare, launcher)) {
      case (?xs) Array.filter<Nat64>(xs, func(x) { t < x + DAY_NS });
      case null [];
    };
  };

  /// Why a launcher's listing of this ledger is refused now, or null. launcherListToken asks before its ledger calls and again
  /// after them, since other messages run while it waits.
  func launchListRefusal(caller : Principal, a : LaunchListArg) : ?Text {
    if (not Set.contains(launcherCanList, Principal.compare, caller)) return ?NOT_LISTER_MSG;
    switch (Map.get(tokens, Principal.compare, a.ledger)) {
      case (?t) return ?(if (t.delisted) RELIST_MSG else LISTED_MSG);
      case null {};
    };
    let n = recentListings(caller).size();
    if (n >= maxLaunchListingsPerDay) {
      return ?("this launcher made " # Nat.toText(n) # " listings in the last 24 hours, the most maxLaunchListingsPerDay allows: too many");
    };
    null;
  };

  /// End a reservation early: its holder only. A reservation is never lengthened.
  public shared ({ caller }) func releaseReservation(token : Principal) : async { #ok; #err : Text } {
    let ?rv = liveReservation(token) else return #err(RC.coded("no reservation holds on this token"));
    if (rv.holder != caller) return #err(RC.coded("only the reservation's holder releases it"));
    Map.remove(reservations, Principal.compare, token);
    #ok;
  };

  /// List a token, as a launcher the DAO registered with canList (function 1207). The ledger must pass the checks of a
  /// DAO listing: it answers its fee, decimals and symbol, its module is on ledgerModules, and its block log can be read.
  /// The listing reserves the token's first pools for the launcher for maxReserveSec (releaseReservation ends it early).
  /// Only a token the exchange has never listed: relisting a delisted token, changing a smallest position and delisting
  /// stay with governance. Each launcher lists at most maxLaunchListingsPerDay tokens in any 24 hours. The token's view
  /// names the launcher, and a journal row records the listing.
  public shared ({ caller }) func launcherListToken(a : LaunchListArg) : async { #ok : TokenView; #err : Text } {
    if (not B.amount(a.minPosition)) return #err(RC.coded(B.AMOUNT_MSG));
    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));
    switch (listPlain({ ledger = a.ledger; minPosition = a.minPosition; delist = false; reserveFor = null })) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    switch (launchListRefusal(caller, a)) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    let got = switch (await* listRead(a.ledger)) {
      case (#ok x) x;
      case (#err e) return #err(RC.coded(e));
    };
    // The awaits let other messages run: the token may be listed by now, the launcher removed, or its cap reached.
    switch (launchListRefusal(caller, a)) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    listWrite(a.ledger, a.minPosition, got);
    Map.add(listedBy, Principal.compare, a.ledger, caller);
    Map.add(reservations, Principal.compare, a.ledger, { holder = caller; until = secNow() + Nat64.fromNat(maxReserveSec) });
    Map.add(launchListings, Principal.compare, caller, Array.concat<Nat64>(recentListings(caller), [now()]));
    let r = newRow(caller, #exit({ position = 0; what = "list" }));
    r.result := "listed " # got.sym # " (" # Principal.toText(a.ledger) # ") by the launcher " # Principal.toText(caller);
    r.stage := #committed;
    // the reply is read before the await: the token is listed, so the reply is #ok whatever happens after
    let ?t = Map.get(tokens, Principal.compare, a.ledger) else Runtime.trap("launcherListToken: the token is missing");
    let v = tokenView(t);
    await* advance(r);
    #ok(v);
  };

  // Pause, breaker.

  public shared func validate_dao_pause(p : Bool) : async Validation {
    if (p == paused) return #Err(if (p) "already paused" else "not paused");
    #Ok(if (p) "Pause new swaps, positions and launches on the exchange; every exit, claim and sale on a curve stays open" else "Resume trading on the exchange");
  };
  public shared ({ caller }) func dao_pause(p : Bool) : async () {
    requireGov(caller);
    if (p == paused) Runtime.trap(if (p) "already paused" else "not paused");
    paused := p;
    kick<system>(); // a resume lets due rounds and standing orders go on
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
        // an id past the amount bound is no pool, and is never turned into text
        if (not B.amount(pid)) return #err("no such pool");
        let ?rec = Map.get(pools, Nat.compare, pid) else return #err("no pool " # Nat.toText(pid));
        if (rec.token0 != a.ledger and rec.token1 != a.ledger) return #err("pool " # Nat.toText(pid) # " does not hold " # t.symbol);
        let cur = Map.get(poolBreakers, Nat.compare, pid);
        if ((cur != null) == a.on) return #err(if (a.on) "the pool's breaker is already on" else "the pool's breaker is already off");
        return #ok(
          if (a.on) "Stop pool " # Nat.toText(pid) # " (holding " # t.symbol # "): " # a.reason else "Clear the breaker on pool " # Nat.toText(pid) # " (holding " # t.symbol # "), set for: " # (switch cur {
            case (?w) w;
            case null "";
          })
        );
      };
      case (null, ?lid) {
        if (not B.amount(lid)) return #err("no such launch");
        let ?l = Map.get(launches, Nat.compare, lid) else return #err("no launch " # Nat.toText(lid));
        if (l.quote != a.ledger) return #err("launch " # Nat.toText(lid) # " is not quoted in " # t.symbol);
        let cur = Map.get(openingBreakers, Nat.compare, lid);
        if ((cur != null) == a.on) return #err(if (a.on) "the opening's breaker is already on" else "the opening's breaker is already off");
        return #ok(
          if (a.on) "Stop the opening of launch " # Nat.toText(lid) # " (" # l.symbol # "): " # a.reason else "Clear the breaker on the opening of launch " # Nat.toText(lid) # " (" # l.symbol # "), set for: " # (switch cur {
            case (?w) w;
            case null "";
          })
        );
      };
      case (null, null) {};
    };
    if (t.breaker == a.on) return #err(if (a.on) "the breaker is already on" else "the breaker is already off");
    #ok(if (a.on) "Stop new swaps in " # t.symbol # " (" # Principal.toText(a.ledger) # "): " # a.reason else "Clear the breaker on " # t.symbol # " (" # Principal.toText(a.ledger) # "), set for: " # t.breakerReason);
  };
  public shared func validate_dao_breaker(a : BreakerArg) : async Validation { val(breakerPlain(a)) };
  public shared ({ caller }) func dao_breaker(a : BreakerArg) : async () {
    requireGov(caller);
    switch (breakerPlain(a)) {
      case (#err e) Runtime.trap(e);
      case (#ok _) {}
    };
    switch (a.pool, a.launch) {
      case (?pid, _) {
        if (a.on) Map.add(poolBreakers, Nat.compare, pid, a.reason) else Map.remove(poolBreakers, Nat.compare, pid);
        kick<system>();
        return;
      };
      case (null, ?lid) {
        if (a.on) Map.add(openingBreakers, Nat.compare, lid, a.reason) else Map.remove(openingBreakers, Nat.compare, lid);
        kick<system>();
        return;
      };
      case (null, null) {};
    };
    let ?t = Map.get(tokens, Principal.compare, a.ledger) else Runtime.trap("not listed");
    t.breaker := a.on;
    t.breakerReason := if (a.on) a.reason else "";
    // Clearing the breaker lets repeats after doubt go to this ledger again; each one reads its module first.
    if (not a.on) Map.remove(noRepeat, Principal.compare, a.ledger);
    // Clearing it also lets payouts stopped by the ledger audit go out again; the next audit of the token checks again.
    if (not a.on) Map.remove(auditStop, Principal.compare, a.ledger);
    if (not a.on) { legHint := true; tryNow(?a.ledger) };
    kick<system>();
  };

  // The launch ledger module: the DAO approves its hash, its size and the hash of each piece; anyone uploads the
  // pieces, in any order, and a piece is kept only when its own hash is on the approved list.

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
      case (?h) {
        if (wasmPieceHashes.size() == 0) null else ?{ sha256 = h.sha256; size = h.size; pieces = wasmPieceHashes };
      };
      case null null;
    };
  };

  /// inspect's rule for an upload of n bytes (Candid included): a module is approved, its upload is not complete, and
  /// n is at most the largest piece still missing plus UPLOAD_HEADER. A refused message is never inducted, so the
  /// exchange does not pay for it. The method keeps its own checks: calls from canisters do not pass through inspect.
  let UPLOAD_HEADER = 256;
  func uploadAdmits(n : Nat) : Bool {
    let ?a = approvedNow() else return false;
    if (wasmReady != null) return false;
    var largest = 0;
    var i = 0;
    for (_ in a.pieces.values()) {
      let held = switch (List.get(wasmPieces, i)) { case (?b) b.size() > 0; case null false };
      if (not held) {
        // the module is cut every PIECE_MAX bytes: piece i is PIECE_MAX bytes, except the last
        let size = Nat.min(PIECE_MAX, a.size - i * PIECE_MAX : Nat);
        if (size > largest) largest := size;
      };
      i += 1;
    };
    largest > 0 and n <= largest + UPLOAD_HEADER;
  };

  func wasmPlain(a : WasmArg) : { #ok : Text; #err : Text } {
    if (a.sha256.size() != 32) return #err("sha256: 32 bytes");
    if (a.size < 1_000 or a.size > WASM_MAX) return #err("size: 1000 to 3000000 bytes");
    let want = (a.size + 999_999) / PIECE_MAX; // ceil(size / PIECE_MAX)
    if (a.pieces.size() != want) return #err("pieces: a module of " # Nat.toText(a.size) # " bytes is cut every 1000000 bytes into " # Nat.toText(want) # " pieces, and " # Nat.toText(a.pieces.size()) # " are listed");
    for (h in a.pieces.values()) { if (h.size() != 32) return #err("pieces: each is a 32-byte SHA-256") };
    if (?a.sha256 == launchWasmHash) return #err("this module is already the launch ledger");
    let entry = switch (onList(a.sha256)) {
      case (?n) n;
      case null return #err("the launch module " # hex(a.sha256) # " is not on ledgerModules; add it through dao_fee_settings first");
    };
    var list = "";
    var i = 0;
    for (h in a.pieces.values()) { i += 1; list #= " Piece " # Nat.toText(i) # ": " # hex(h) # "." };
    #ok(
      "Approve the launch ledger module with SHA-256 " # hex(a.sha256) # " and " # Nat.toText(a.size) #
      " bytes, cut every 1000000 bytes into " # Nat.toText(want) # " pieces." # list #
      " Anyone may upload the pieces, in any order; the exchange keeps a piece only if its SHA-256 is listed here, and puts the module in use only if the joined pieces match the module's SHA-256. Launches already being built keep the module they started with." #
      (switch (launchWasmHash) {
        case (?h) " Now in use: " # hex(h) # ".";
        case null " No module is in use now.";
      }) #
      " The module is on ledgerModules as \"" # entry # "\"" # (if (pendingModules != null) ", in the money-settings change waiting." else ".")
    );
  };

  /// The ledgerModules list that will be current: the one a waiting money-settings change sets, else the list now.
  func modulesNext() : [S.LedgerModule] { switch (pendingModules) {
    case (?v) v;
    case null ledgerModules;
  } };
  /// The name of the entry with hash `h` on that list.
  func onList(h : Blob) : ?Text {
    for (m in modulesNext().values()) { if (m.hash == h) return ?m.name };
    null;
  };

  /// The module each launch ledger runs, by launch id, recorded when the exchange checks the ledger.
  let launchModules = Map.empty<Nat, Blob>();
  /// The modules in use, each with what uses it: the launch module in use, the approved one, the one waiting to go
  /// in use, the module each launch ledger runs (every launch with a ledger that has not failed), and the module each
  /// token's ledger was last read as (listed or delisted: a delisted token's exits still pay).
  func modulesInUse() : [(Blob, Text)] {
    let out = List.empty<(Blob, Text)>();
    switch (launchWasmHash) {
      case (?h) List.add(out, (h, "the launch module in use"));
      case null {}
    };
    switch (wasmApproved) {
      case (?a) List.add(out, (a.sha256, "the approved launch module"));
      case null {}
    };
    switch (wasmReady) {
      case (?(_, h)) List.add(out, (h, "the launch module waiting to go in use"));
      case null {}
    };
    for (l in Map.values(launches)) {
      switch (l.stage, l.ledger, Map.get(launchModules, Nat.compare, l.id)) {
        case (#failed _, _, _) {};
        case (_, ?_, ?h) List.add(out, (h, "the ledger of launch " # Nat.toText(l.id)));
        case _ {};
      };
    };
    for (t in Map.values(tokens)) {
      switch (Map.get(tokenModule, Principal.compare, t.ledger)) {
        case (?h) List.add(out, (h, "the ledger of the token " # t.symbol # " (" # Principal.toText(t.ledger) # ")" # (if (t.delisted) ", delisted, whose exits still pay" else "")));
        case null {};
      };
    };
    List.toArray(out);
  };
  /// A ledgerModules list that leaves out a module in use is refused, naming the module and what uses it.
  func modulesRemovalRefusal(v : [S.LedgerModule]) : ?Text {
    for ((h, what) in modulesInUse().values()) {
      var kept = false;
      for (m in v.values()) { if (m.hash == h) kept := true };
      // The code is given, not classified from the text: the text names a token's symbol, which its ledger chooses.
      if (not kept) return ?(RC.text(#invalid) # ": ledgerModules leaves out " # hex(h) # ", " # what # "; a module in use stays on the list");
    };
    null;
  };
  /// Before a change of ledgerModules is judged: reads, through canister_info, the module of each launch ledger and
  /// each token's ledger that an earlier build checked without recording it. A ledger whose module cannot be read
  /// refuses the change.
  func readUnrecordedModules(c : S.Change) : async* ?Text {
    if (not S.modulesChanged(c)) return null;
    let unread = List.empty<(Nat, Principal)>();
    for (l in Map.values(launches)) {
      switch (l.stage, l.ledger, Map.get(launchModules, Nat.compare, l.id)) {
        case (#failed _, _, _) {};
        case (_, ?led, null) List.add(unread, (l.id, led));
        case _ {};
      };
    };
    for ((id, led) in List.values(unread)) {
      let h = try { (await ic00.canister_info({ canister_id = led; num_requested_changes = null })).module_hash } catch (e) {
        return ?("the module of launch " # Nat.toText(id) # "'s ledger could not be read: " # Error.message(e));
      };
      switch h {
        case (?b) Map.add(launchModules, Nat.compare, id, b);
        case null {}
      };
    };
    let unreadTokens = List.empty<Principal>();
    for (t in Map.values(tokens)) {
      if (not Map.containsKey(tokenModule, Principal.compare, t.ledger)) List.add(unreadTokens, t.ledger);
    };
    for (led in List.values(unreadTokens)) {
      switch (await* moduleKnown(led)) {
        case (#unknown e) return ?("the module of the token " # Principal.toText(led) # "'s ledger could not be read: " # e);
        case _ {};
      };
    };
    null;
  };
  public shared func validate_dao_launch_wasm(a : WasmArg) : async Validation {
    if (not B.amount(a.size)) return #Err(B.AMOUNT_MSG);
    val(wasmPlain(a));
  };
  public shared ({ caller }) func dao_launch_wasm(a : WasmArg) : async () {
    if (not B.amount(a.size)) Runtime.trap(B.AMOUNT_MSG);
    requireGov(caller);
    switch (wasmPlain(a)) {
      case (#err e) Runtime.trap(e);
      case (#ok _) {}
    };
    wasmApproved := ?{ sha256 = a.sha256; size = a.size };
    wasmPieceHashes := a.pieces;
    List.clear(wasmPieces);
    for (_ in a.pieces.values()) List.add(wasmPieces, "" : Blob);
    wasmReceived := 0;
    wasmReady := null;
  };

  /// Anyone: one piece of the approved module, in any order. Kept only when its SHA-256 is on the approved list.
  public shared func uploadLaunchWasm(bytes : Blob) : async { #ok : Text; #err : Text } {
    let ?a = approvedNow() else return #err(RC.coded("no module is approved"));
    if (wasmReady != null) return #err(RC.coded("the upload is complete"));
    if (bytes.size() == 0 or bytes.size() > PIECE_MAX) return #err(RC.coded("a piece is 1 to 1000000 bytes"));
    let h = Sha256.fromBlob(#sha256, bytes);
    var listed = false;
    var added = false;
    var i = 0;
    for (p in a.pieces.values()) {
      if (p == h) {
        listed := true;
        if (List.at(wasmPieces, i).size() == 0) {
          List.put(wasmPieces, i, bytes);
          wasmReceived += bytes.size();
          added := true;
        };
      };
      i += 1;
    };
    if (not listed) return #err(RC.coded("this piece is not in the approved module (its SHA-256 is " # hex(h) # ")"));
    var held = 0;
    for (b in List.values(wasmPieces)) { if (b.size() > 0) held += 1 };
    if (held < a.pieces.size()) {
      return #ok((if (added) "kept" else "already held") # ": " # Nat.toText(held) # " of " # Nat.toText(a.pieces.size()) # " pieces held");
    };
    let all = Blob.fromArray(Array.flatten<Nat8>(Array.map<Blob, [Nat8]>(List.toArray(wasmPieces), Blob.toArray)));
    if (all.size() != a.size or Sha256.fromBlob(#sha256, all) != a.sha256) {
      // Every piece matched its listed hash, so the list itself does not make the module: only a new approval helps.
      List.clear(wasmPieces);
      wasmReceived := 0;
      wasmApproved := null;
      wasmPieceHashes := [];
      return #err(RC.coded("the listed pieces do not make the approved module (size or SHA-256 differs); the DAO must approve a corrected list"));
    };
    List.clear(wasmPieces);
    wasmReceived := 0;
    wasmReady := ?(all, a.sha256);
    wasmApproved := null;
    wasmPieceHashes := [];
    ignore switchWasm();
    kick<system>(); // while a launch is being built the switch waits for the sweep
    #ok("complete and matching");
  };

  func building() : Bool {
    for (l in Map.values(launches)) {
      switch (l.stage) {
        case (#paying or #creating or #installing _ or #verifying _ or #handing _) return true;
        case _ {};
      };
    };
    false;
  };
  /// Puts a checked module in use once no launch is being built (the sweeper calls it too).
  func switchWasm() : Bool {
    let ?(w, h) = wasmReady else return false;
    if (building()) return false;
    launchWasm := ?w;
    launchWasmHash := ?h;
    wasmReady := null;
    true;
  };

  /// The upload's state: the approval in force, bytes held, which listed pieces are held, and the module in use.
  public query func launchWasmUpload() : async {
    approved : ?WasmArg;
    received : Nat;
    held : [Bool];
    ready : Bool;
    inUse : ?Blob;
  } {
    let a = approvedNow();
    let held = switch (a) {
      case (?_) Array.map<Blob, Bool>(List.toArray(wasmPieces), func(b) { b.size() > 0 });
      case null [];
    };
    {
      approved = a;
      received = if (a == null) 0 else wasmReceived;
      held;
      ready = wasmReady != null;
      inUse = launchWasmHash;
    };
  };

  // Paying from the DAO book.

  public type PayArg = { token : Principal; amount : Nat; to : Account };
  func payPlain(a : PayArg) : { #ok : Text; #err : Text } {
    let ?t = Map.get(tokens, Principal.compare, a.token) else return #err("not listed");
    let have = get(daoBook, a.token) + poolDao(a.token);
    if (a.amount <= t.fee or a.amount > have) return #err("the DAO holds " # Nat.toText(have) # " of " # t.symbol # "; the amount must be above the ledger fee and at most that");
    switch (a.to.subaccount) {
      case (?s) { if (s.size() != 32) return #err("a subaccount is 32 bytes") };
      case null {}
    };
    #ok(
      "Pay " # Nat.toText(a.amount) # " units of " # t.symbol # " (ledger " # Principal.toText(a.token) # "), less the ledger fee of " # Nat.toText(t.fee) # ", from the DAO's exchange fees to " #
      Principal.toText(a.to.owner) # (switch (a.to.subaccount) {
        case (?s) " subaccount " # hex(s);
        case null "";
      }) # "; the DAO holds " # Nat.toText(have)
    );
  };
  public shared func validate_dao_pay(a : PayArg) : async Validation {
    if (not B.amount(a.amount)) return #Err(B.AMOUNT_MSG);
    val(payPlain(a));
  };
  public shared ({ caller }) func dao_pay(a : PayArg) : async () {
    if (not B.amount(a.amount)) Runtime.trap(B.AMOUNT_MSG);
    requireGov(caller);
    switch (payPlain(a)) {
      case (#err e) Runtime.trap(e);
      case (#ok _) {}
    };
    collectPoolDao(a.token);
    let r = newRow(caller, #exit({ position = 0; what = "DAO payout" }));
    subFrom(daoBook, a.token, a.amount);
    addLeg(r, a.token, caller, a.to, a.amount, "DAO payout");
    r.stage := #committed;
    await* advance(r);
  };

  // DAO fees: the pools' DAO parts are collected into the DAO book, and the tokens the fee splitter shares are
  // sent to it.

  /// The launcher's part of a pool's DAO part `amt`: rounded down, so the rounding stays with the DAO.
  func shareOf(pid : Nat, amt : Nat) : Nat {
    switch (Map.get(poolShare, Nat.compare, pid)) {
      case (?sh) amt * sh.bps / 10_000;
      case null 0;
    };
  };
  /// The DAO part still inside the pools, for one token, less the launchers' shares of it.
  func poolDao(tk : Principal) : Nat {
    var n = 0;
    for (x in Map.values(pools)) {
      if (x.token0 == tk) n += x.pool.dao0 - shareOf(x.pool.id, x.pool.dao0);
      if (x.token1 == tk) n += x.pool.dao1 - shareOf(x.pool.id, x.pool.dao1);
    };
    n;
  };
  /// Moves a pool's DAO part `amt` of token `tk` out of its reserve: the launcher's share into shareBook, the rest into
  /// the DAO book. The books' total is unchanged.
  func movePoolDao(pid : Nat, tk : Principal, amt : Nat) {
    let sh = shareOf(pid, amt);
    if (sh > 0) {
      switch (Map.get(poolShare, Nat.compare, pid)) {
        case (?s) creditShare(s.to, tk, sh);
        case null {};
      };
    };
    addTo(daoBook, tk, amt - sh : Nat);
  };
  /// Moves the pools' DAO part of one token into the DAO book and the launchers' shares. The books' total is unchanged.
  func collectPoolDao(tk : Principal) {
    for (x in Map.values(pools)) collectOnePoolDao(x, tk);
  };
  /// The same for one pool.
  func collectOnePoolDao(x : PoolRec, tk : Principal) {
    let p = x.pool;
    if (x.token0 == tk and p.dao0 > 0) { p.reserve0 -= p.dao0; movePoolDao(p.id, tk, p.dao0); p.dao0 := 0 };
    if (x.token1 == tk and p.dao1 > 0) { p.reserve1 -= p.dao1; movePoolDao(p.id, tk, p.dao1); p.dao1 := 0 };
  };
  func indexSharePool(o : Principal, pid : Nat) {
    switch (Map.get(sharePoolsByOwner, Principal.compare, o)) {
      case (?s) Set.add(s, Nat.compare, pid);
      case null Map.add(sharePoolsByOwner, Principal.compare, o, Set.singleton<Nat>(pid));
    };
  };
  func unindexSharePool(o : Principal, pid : Nat) {
    switch (Map.get(sharePoolsByOwner, Principal.compare, o)) {
      case (?s) { Set.remove(s, Nat.compare, pid); if (Set.isEmpty(s)) Map.remove(sharePoolsByOwner, Principal.compare, o) };
      case null {};
    };
  };
  func sharePoolsOf(o : Principal) : [Nat] {
    switch (Map.get(sharePoolsByOwner, Principal.compare, o)) {
      case (?s) Iter.toArray(Set.values(s));
      case null [];
    };
  };

  // Launcher shares.

  /// A 32-byte subaccount of zeros is the default account, as ICRC-1 defines it.
  func normAccount(a : Account) : Account {
    switch (a.subaccount) {
      case (?b) { if (Blob.toArray(b) == Array.repeat<Nat8>(0, 32)) { { owner = a.owner; subaccount = null } } else a };
      case null a;
    };
  };
  func shareKey(a : Account, tk : Principal) : Text {
    let n = normAccount(a);
    Principal.toText(n.owner) # "/" # (switch (n.subaccount) {
      case (?b) hex(b);
      case null "";
    }) # "/" # Principal.toText(tk);
  };
  func creditShare(a : Account, tk : Principal, v : Nat) {
    let k = shareKey(a, tk);
    let was = switch (Map.get(shareBook, Text.compare, k)) {
      case (?(_, _, n)) n;
      case null 0;
    };
    Map.add(shareBook, Text.compare, k, (normAccount(a), tk, was + v));
    switch (Map.get(shareKeysByOwner, Principal.compare, a.owner)) {
      case (?s) Set.add(s, Text.compare, k);
      case null Map.add(shareKeysByOwner, Principal.compare, a.owner, Set.singleton<Text>(k));
    };
    addTo(shareTotal, tk, v);
  };
  /// Why a share asked for by `caller` at a pool's opening is refused now, or null (no share asked is never refused).
  func shareRefusal(caller : Principal, ask : ?Share) : ?Text {
    let ?sh = ask else return null;
    let ?cap = Map.get(launchers, Principal.compare, caller) else return ?"only a registered launcher names a share";
    if (sh.bps == 0) return ?"a share of 0 basis points: leave the share out";
    if (sh.bps > cap) return ?("above this launcher's largest share of " # Nat.toText(cap) # " basis points");
    if (sh.bps > maxLauncherShareBps) return ?("above maxLauncherShareBps of " # Nat.toText(maxLauncherShareBps) # " basis points");
    if (not acctOk(?sh.to)) return ?SUB_MSG;
    if (Principal.isAnonymous(sh.to.owner)) return ?"the share's account is anonymous";
    null;
  };

  /// canList = ?true also lets the launcher list tokens (launcherListToken); null or ?false: it lists none.
  public type LauncherArg = { launcher : Principal; maxShareBps : Nat; canList : ?Bool };
  func launcherPlain(a : LauncherArg) : { #ok : Text; #err : Text } {
    if (Principal.isAnonymous(a.launcher) or a.launcher == self_() or a.launcher == Principal.fromText("aaaaa-aa")) return #err("not a launcher's principal");
    if (a.maxShareBps == 0 or a.maxShareBps > maxLauncherShareBps) return #err("maxShareBps from 1 to maxLauncherShareBps (" # Nat.toText(maxLauncherShareBps) # ")");
    let was = switch (Map.get(launchers, Principal.compare, a.launcher)) {
      case (?b) " (was " # Nat.toText(b) # ")";
      case null " (new)";
    };
    let lists = if (a.canList == ?true) "; it may list tokens the exchange has never listed, at most " # Nat.toText(maxLaunchListingsPerDay) # " in any 24 hours (relisting, delisting and smallest positions stay with the DAO)" else "; it lists no tokens";
    let listedWas = if (Set.contains(launcherCanList, Principal.compare, a.launcher)) " (listing now: yes)" else if (Map.get(launchers, Principal.compare, a.launcher) != null) " (listing now: no)" else "";
    #ok("Register " # Principal.toText(a.launcher) # " as a launcher: a pool it opens may give an account up to " # Nat.toText(a.maxShareBps) # " basis points of the DAO's part of that pool's fees" # was # lists # listedWas);
  };
  public shared func validate_dao_register_launcher(a : LauncherArg) : async Validation { val(launcherPlain(a)) };
  public shared ({ caller }) func dao_register_launcher(a : LauncherArg) : async () {
    requireGov(caller);
    switch (launcherPlain(a)) {
      case (#err e) Runtime.trap(e);
      case (#ok _) {};
    };
    Map.add(launchers, Principal.compare, a.launcher, a.maxShareBps);
    if (a.canList == ?true) Set.add(launcherCanList, Principal.compare, a.launcher) else Set.remove(launcherCanList, Principal.compare, a.launcher);
  };
  /// One owner's position cap: cap = ?n sets it (1 to 100,000), null returns the owner to maxPositionsPerOwner.
  /// Positions the owner already holds stay; a cap below them refuses new ones until the owner holds fewer.
  public type PositionCapArg = { owner : Principal; cap : ?Nat };
  func positionCapPlain(a : PositionCapArg) : { #ok : Text; #err : Text } {
    if (Principal.isAnonymous(a.owner) or a.owner == self_() or a.owner == Principal.fromText("aaaaa-aa")) return #err("not an owner's principal");
    let was = switch (Map.get(ownerCap, Principal.compare, a.owner)) {
      case (?c) Nat.toText(c) # " (set by the DAO)";
      case null Nat.toText(settings.maxPositionsPerOwner) # " (maxPositionsPerOwner)";
    };
    let holds = "; it holds " # Nat.toText(ownedCount(a.owner)) # " positions now, which stay";
    switch (a.cap) {
      case (?c) {
        if (c == 0 or c > POSITION_CAP_MAX) return #err("a position cap from 1 to " # Nat.toText(POSITION_CAP_MAX));
        #ok("Set the position cap of " # Principal.toText(a.owner) # " to " # Nat.toText(c) # " (was " # was # ")" # holds);
      };
      case null {
        if (Map.get(ownerCap, Principal.compare, a.owner) == null) return #err("this owner has no position cap of its own");
        #ok("Return " # Principal.toText(a.owner) # " to maxPositionsPerOwner, " # Nat.toText(settings.maxPositionsPerOwner) # " positions (was " # was # ")" # holds);
      };
    };
  };
  public shared func validate_dao_set_position_cap(a : PositionCapArg) : async Validation { val(positionCapPlain(a)) };
  public shared ({ caller }) func dao_set_position_cap(a : PositionCapArg) : async () {
    requireGov(caller);
    switch (positionCapPlain(a)) {
      case (#err e) Runtime.trap(e);
      case (#ok _) {};
    };
    switch (a.cap) {
      case (?c) Map.add(ownerCap, Principal.compare, a.owner, c);
      case null Map.remove(ownerCap, Principal.compare, a.owner);
    };
  };
  /// The position cap an owner has now, and whether the DAO set it for that owner.
  public query func positionCap(owner : Principal) : async { cap : Nat; set : Bool; holds : Nat } {
    { cap = capOf(owner); set = Map.get(ownerCap, Principal.compare, owner) != null; holds = ownedCount(owner) };
  };
  /// An upgrade the DAO announces: the module's SHA-256 (as the install proposal will show it) and why.
  public type UpgradeArg = { moduleHash : Blob; reason : Text };
  func upgradeArgRefusal(a : UpgradeArg) : ?Text {
    if (a.moduleHash.size() != 32) return ?"moduleHash is a 32-byte SHA-256";
    if (a.reason.size() < 1 or a.reason.size() > 2_000) return ?"a reason of 1 to 2,000 characters";
    null;
  };
  func noticeWas() : Text {
    switch (upgradeNotice) {
      case (?n) " It replaces the notice of " # hex(n.moduleHash) # " (window from second " # Nat64.toText(n.opensAt) # ").";
      case null "";
    };
  };
  func announcePlain(a : UpgradeArg) : { #ok : Text; #err : Text } {
    switch (upgradeArgRefusal(a)) {
      case (?e) return #err(e);
      case null {};
    };
    #ok("Announce an upgrade of the exchange to the module " # hex(a.moduleHash) # ": it may be installed from " # Nat.toText(upgradeNoticeSec) # " seconds after this proposal executes (upgradeNoticeSec), and not before. Reason: " # a.reason # noticeWas());
  };
  public shared func validate_dao_announce_upgrade(a : UpgradeArg) : async Validation { val(announcePlain(a)) };
  public shared ({ caller }) func dao_announce_upgrade(a : UpgradeArg) : async () {
    requireGov(caller);
    switch (announcePlain(a)) {
      case (#err e) Runtime.trap(e);
      case (#ok _) {};
    };
    let now = secNow();
    upgradeNotice := ?{ moduleHash = a.moduleHash; opensAt = now + Nat64.fromNat(upgradeNoticeSec); reason = a.reason; announcedAt = now; now = false };
  };
  func openNowPlain(a : UpgradeArg) : { #ok : Text; #err : Text } {
    switch (upgradeArgRefusal(a)) {
      case (?e) return #err(e);
      case null {};
    };
    #ok("Open the upgrade window now, without the notice of upgradeNoticeSec (" # Nat.toText(upgradeNoticeSec) # " seconds), for the module " # hex(a.moduleHash) # ". For an emergency only; anything less pauses the exchange first (dao_pause keeps every exit open) and announces the upgrade. Reason: " # a.reason # noticeWas());
  };
  public shared func validate_dao_open_upgrade_now(a : UpgradeArg) : async Validation { val(openNowPlain(a)) };
  public shared ({ caller }) func dao_open_upgrade_now(a : UpgradeArg) : async () {
    requireGov(caller);
    switch (openNowPlain(a)) {
      case (#err e) Runtime.trap(e);
      case (#ok _) {};
    };
    let now = secNow();
    upgradeNotice := ?{ moduleHash = a.moduleHash; opensAt = now; reason = a.reason; announcedAt = now; now = true };
  };
  /// The announced upgrade, if any (the module's SHA-256, the second its window opens, the reason, and whether the
  /// emergency door opened it), and the notice an announcement gives now.
  public query func getUpgradeNotice() : async { notice : ?UpgradeNotice; upgradeNoticeSec : Nat; pendingUpgradeNoticeSec : ?Nat } {
    { notice = upgradeNotice; upgradeNoticeSec; pendingUpgradeNoticeSec };
  };
  func unlauncherPlain(p : Principal) : { #ok : Text; #err : Text } {
    if (Map.get(launchers, Principal.compare, p) == null) return #err("not a registered launcher");
    #ok("Remove " # Principal.toText(p) # " from the launchers: pools it opens from now on take no share, and it lists no more tokens; the shares of the pools it opened, and the tokens it listed, stay");
  };
  public shared func validate_dao_remove_launcher(p : Principal) : async Validation { val(unlauncherPlain(p)) };
  public shared ({ caller }) func dao_remove_launcher(p : Principal) : async () {
    requireGov(caller);
    switch (unlauncherPlain(p)) {
      case (#err e) Runtime.trap(e);
      case (#ok _) {};
    };
    Map.remove(launchers, Principal.compare, p);
    Set.remove(launcherCanList, Principal.compare, p);
  };

  /// The account named by a pool's share moves it to another account. Nobody changes its basis points.
  public shared ({ caller }) func setShareAccount(pool : Nat, to : Account) : async { #ok : Share; #err : Text } {
    if (not B.id(pool)) return #err(RC.coded(B.ID_MSG));
    if (not acctOk(?to)) return #err(RC.coded(SUB_MSG));
    if (Principal.isAnonymous(to.owner)) return #err(RC.coded("the share's account is anonymous"));
    let ?sh = Map.get(poolShare, Nat.compare, pool) else return #err(RC.coded("this pool has no share"));
    if (sh.to.owner != caller) return #err(RC.coded("only the share's account moves it"));
    let next = { to = normAccount(to); bps = sh.bps };
    Map.add(poolShare, Nat.compare, pool, next);
    unindexSharePool(sh.to.owner, pool);
    indexSharePool(next.to.owner, pool);
    let r = newRow(caller, #exit({ position = 0; what = "share account" }));
    r.result := "pool " # Nat.toText(pool) # " share to " # Principal.toText(to.owner);
    r.stage := #committed;
    await* advance(r);
    #ok(next);
  };

  /// Take what a share account is owed in one token (an exit, docs/INVARIANTS.md): `subaccount` names which of the
  /// caller's accounts, `to` where it is paid (that same account by default). Refused when the amount is at or below
  /// the ledger fee; it stays and keeps adding up.
  public shared ({ caller }) func collectShare(token : Principal, subaccount : ?Blob, to : ?Account) : async { #ok : Receipt; #err : Text } {
    if (not subOk(subaccount) or not acctOk(to)) return #err(RC.coded(SUB_MSG));
    let mine = normAccount({ owner = caller; subaccount });
    let k = shareKey(mine, token);
    // what is owed: the book, and the share of the DAO part still inside the pools; every refusal comes before any write
    let booked = switch (Map.get(shareBook, Text.compare, k)) {
      case (?(_, _, n)) n;
      case null 0;
    };
    if (booked + shareInPools(mine, token) == 0) return #err(RC.coded("no share owed in this token"));
    if (booked + shareInPools(mine, token) <= feeOf(token)) return #err(RC.coded("the share owed is at or below the ledger fee; it stays and keeps adding up"));
    // only the pools whose share is this account's: their DAO part in this token moves out (the DAO's rest into
    // daoBook, as collectPoolDao does for every pool)
    for (pid in sharePoolsOf(caller).values()) {
      switch (Map.get(pools, Nat.compare, pid), Map.get(poolShare, Nat.compare, pid)) {
        case (?x, ?sh) { if (shareKey(sh.to, token) == k) collectOnePoolDao(x, token) };
        case _ {};
      };
    };
    let ?(_, _, amt) = Map.get(shareBook, Text.compare, k) else Runtime.trap("share book: the collected share is missing");
    Map.remove(shareBook, Text.compare, k);
    switch (Map.get(shareKeysByOwner, Principal.compare, caller)) {
      case (?s) { Set.remove(s, Text.compare, k); if (Set.isEmpty(s)) Map.remove(shareKeysByOwner, Principal.compare, caller) };
      case null {};
    };
    subFrom(shareTotal, token, amt);
    let r = newRow(caller, #exit({ position = 0; what = "share" }));
    addLeg(r, token, caller, switch to { case (?x) x; case null mine }, amt, "launcher share");
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r));
  };

  /// The share of account `a` in token `tk` still inside the pools' DAO parts.
  func shareInPools(a : Account, tk : Principal) : Nat {
    var n = 0;
    for (pid in sharePoolsOf(a.owner).values()) {
      switch (Map.get(pools, Nat.compare, pid), Map.get(poolShare, Nat.compare, pid)) {
        case (?x, ?sh) {
          if (shareKey(sh.to, tk) == shareKey(a, tk)) {
            if (x.token0 == tk) n += shareOf(x.pool.id, x.pool.dao0);
            if (x.token1 == tk) n += shareOf(x.pool.id, x.pool.dao1);
          };
        };
        case _ {};
      };
    };
    n;
  };

  public query func getLaunchers() : async {
    maxLauncherShareBps : Nat;
    pending : ?Nat;
    launchers : [(Principal, Nat)];
    listers : [Principal];
    maxLaunchListingsPerDay : Nat;
    pendingMaxLaunchListingsPerDay : ?Nat;
    maxReserveSec : Nat;
    pendingMaxReserveSec : ?Nat;
  } {
    {
      maxLauncherShareBps;
      pending = pendingMaxLauncherShareBps;
      launchers = Iter.toArray(Map.entries(launchers));
      listers = Iter.toArray(Set.values(launcherCanList));
      maxLaunchListingsPerDay;
      pendingMaxLaunchListingsPerDay;
      maxReserveSec;
      pendingMaxReserveSec;
    };
  };
  public type ShareEntry = { account : Account; token : Principal; owed : Nat; inPools : Nat };
  /// What the share accounts of `owner` are owed, a page at a time (at most SHARE_PAGE entries): first one entry per
  /// account and token in the share book (`owed`), then one per pool whose share an account of `owner` holds and each
  /// of its two tokens (`inPools`: that share of the pool's DAO part, still inside the pool). It reads only the owner's
  /// own entries (sharePoolsByOwner, shareKeysByOwner).
  public query func myShares(owner : Principal, start : Nat, limit : Nat) : async Page<ShareEntry> {
    let keys = switch (Map.get(shareKeysByOwner, Principal.compare, owner)) {
      case (?s) Iter.toArray(Set.values(s));
      case null [];
    };
    let pids = sharePoolsOf(owner);
    let items = Iter.concat(
      Iter.map<Text, { #book : Text; #pool : (Nat, Bool) }>(keys.values(), func(k) = #book(k)),
      Iter.flatMap<Nat, { #book : Text; #pool : (Nat, Bool) }>(pids.values(), func(pid) = [#pool(pid, true), #pool(pid, false)].values()),
    );
    page<{ #book : Text; #pool : (Nat, Bool) }, ShareEntry>(
      items,
      keys.size() + 2 * pids.size(),
      start,
      Nat.min(limit, SHARE_PAGE),
      func(it) {
        switch it {
          case (#book k) {
            switch (Map.get(shareBook, Text.compare, k)) {
              case (?(a, tk, n)) ?{ account = a; token = tk; owed = n; inPools = 0 };
              case null null;
            };
          };
          case (#pool(pid, first)) {
            switch (Map.get(pools, Nat.compare, pid), Map.get(poolShare, Nat.compare, pid)) {
              case (?x, ?sh) {
                let (tk, d) = if first (x.token0, x.pool.dao0) else (x.token1, x.pool.dao1);
                ?{ account = sh.to; token = tk; owed = 0; inPools = shareOf(pid, d) };
              };
              case _ null;
            };
          };
        };
      },
      func(e) = acctBytes(e.account) + prinBytes(e.token) + natBytes(e.owed) + natBytes(e.inPools),
    );
  };
  let SHARE_PAGE = 100;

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
        // After the await: settings may have changed while the splitter answered.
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
    forwardNote;
  };

  /// Anyone: forwards now if it is due (same rules as the sweeper).
  public shared func forwardDaoFees() : async Text {
    let t = await* forward();
    kick<system>();
    t;
  };

  /// The sweeper's test before it starts a forward: the checks forward() makes before its first await.
  func forwardDue() : Bool {
    switch (settings.feeSplitter) {
      case null false;
      case (?_) now() >= lastForward + Nat64.fromNat(settings.forwardSec * 1_000_000_000) and forwardingUntil <= now();
    };
  };

  /// One forward in its own message. A trap in it ends this message only; its busy mark then expires (900 s) and the
  /// next due sweep starts another.
  /// Fee forwarding and a launch's build step run in messages of their own; each kicks when it ends, since what it
  /// leaves (a payout, an opening round) came after the sweep that started it.
  func forwardJob() : async () {
    try { await forwardTask() } catch (_) {};
    kick<system>();
  };
  func buildJob() : async () {
    try { await buildTask() } catch (_) {};
    kick<system>();
  };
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

  public shared query ({ caller }) func daoFees() : async {
    book : [(Principal, Nat)];
    inPools : [(Principal, Nat)];
    lastForward : Nat64;
    note : Text;
  } {
    unpagedRead(caller);
    let inPools = List.empty<(Principal, Nat)>();
    for (tk in Map.keys(tokens)) { let n = poolDao(tk); if (n > 0) List.add(inPools, (tk, n)) };
    { book = Iter.toArray(Map.entries(daoBook)); inPools = List.toArray(inPools); lastForward; note = forwardNote };
  };

  public type TokenView = {
    ledger : Principal;
    symbol : Text;
    fee : Nat;
    decimals : Nat8;
    minPosition : Nat;
    breaker : Bool;
    reason : Text;
    delisted : Bool;
    /// the launcher that listed it (launcherListToken); null when governance listed it
    listedBy : ?Principal;
    /// the reservation of its first pools, while it holds
    reservation : ?Reservation;
    /// the module its ledger was last read as (SHA-256); null until its module is read after the upgrade that added it
    moduleHash : ?Blob;
  };
  func tokenView(t : TokenInfo) : TokenView {
    {
      ledger = t.ledger;
      symbol = t.symbol;
      fee = t.fee;
      decimals = t.decimals;
      minPosition = t.minPosition;
      breaker = t.breaker;
      reason = t.breakerReason;
      delisted = t.delisted;
      listedBy = Map.get(listedBy, Principal.compare, t.ledger);
      reservation = liveReservation(t.ledger);
      moduleHash = Map.get(tokenModule, Principal.compare, t.ledger);
    };
  };
  /// Every token the exchange knows, listed or delisted, with its smallest position and breaker.
  public shared query ({ caller }) func listTokens() : async [TokenView] {
    unpagedRead(caller);
    Iter.toArray(Iter.map<TokenInfo, TokenView>(Map.values(tokens), tokenView));
  };

  func hex(b : Blob) : Text {
    let d = "0123456789abcdef".chars() |> Iter.toArray(_);
    var s = "";
    for (x in Blob.toArray(b).values()) {
      let n = Nat8.toNat(x);
      s #= Text.fromChar(d[n / 16]) # Text.fromChar(d[n % 16]);
    };
    s;
  };

  // ── Exits: no pause check, no breaker check ────────────────────────────────────────

  /// Remove liquidity (all of it when `liquidity` is null) and collect everything owed.
  public shared ({ caller }) func removeLiquidity(position : Nat, liquidity : ?Nat, to : ?Account, opId : ?Blob) : async {
    #ok : Receipt;
    #err : Text;
  } {
    if (not opOk(opId)) return #err(RC.coded(OPID_MSG));
    switch (opFind(caller, opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    if (not B.id(position)) return #err(RC.coded(B.ID_MSG));
    if (not B.optAmount(liquidity)) return #err(RC.coded(B.AMOUNT_MSG));
    if (not acctOk(to)) return #err(RC.coded(SUB_MSG));
    let ?pr = Map.get(positions, Nat.compare, position) else return #err(RC.coded("no position"));
    if (pr.owner != caller) return #err(RC.coded("not your position"));
    if (pr.locked) return #err(RC.coded("locked position: liquidity cannot be removed by anyone"));
    switch (lockRefusal(position)) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    let ?rec = Map.get(pools, Nat.compare, pr.pool) else return #err(RC.coded("no pool"));
    let ?q = Map.get(rec.pool.positions, Nat.compare, position) else return #err(RC.coded("no position"));
    let amt = switch liquidity {
      case (?l) Nat.min(l, q.liquidity);
      case null q.liquidity;
    };
    let r = newRow(caller, #exit({ position; what = "remove" }));
    opBindRow(caller, opId, r.id);
    let dest = switch to {
      case (?x) x;
      case null { { owner = caller; subaccount = null } }
    };
    var b0 = 0;
    var b1 = 0;
    if (amt > 0 or q.liquidity > 0) {
      // The amount is at most the position's liquidity, so burn fails only if the pool's own state is broken. A trap
      // (no await has run in this message) undoes the row and every other write: an #err would leave them behind.
      switch (P.burn(rec.pool, position, amt)) {
        case (#err e) Runtime.trap("burn: " # e);
        case (#ok((x0, x1))) { b0 := x0; b1 := x1 };
      };
    };
    switch (P.collect(rec.pool, position, U.MAX_U128, U.MAX_U128)) {
      case (#err e) Runtime.trap("collect: " # e);
      case (#ok((c0, c1))) {
        addLeg(r, rec.token0, caller, dest, c0, "withdrawal");
        addLeg(r, rec.token1, caller, dest, c1, "withdrawal");
        paid(position, b0, b1, c0 - Nat.min(b0, c0) : Nat, c1 - Nat.min(b1, c1) : Nat);
        Map.add(outcomes, Nat.compare, r.id, #removed({ position; liquidity = amt; amount0 = Nat.min(b0, c0); amount1 = Nat.min(b1, c1); fees0 = c0 - Nat.min(b0, c0) : Nat; fees1 = c1 - Nat.min(b1, c1) : Nat }));
      };
    };
    P.dropIfEmpty(rec.pool, position);
    if (Map.get(rec.pool.positions, Nat.compare, position) == null) {
      Map.remove(positions, Nat.compare, position);
      Map.remove(ownerLocks, Nat.compare, position);
      Map.remove(offers, Nat.compare, position);
      disown(caller, position);
    };
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r));
  };

  func secNow() : Nat64 { now() / 1_000_000_000 };
  func lockText(u : ?Nat64) : Text {
    switch u {
      case (?t) "locked until second " # Nat64.toText(t);
      case null "locked with no end";
    };
  };
  /// Why an owner lock refuses a removal now, or null.
  func lockRefusal(position : Nat) : ?Text {
    switch (Map.get(ownerLocks, Nat.compare, position)) {
      case (?(?t)) { if (secNow() < t) ?lockText(?t) else null };
      case (?null) ?lockText(null);
      case null null;
    };
  };

  /// Lock one of your positions until a second (`until`), or with no end (null). The lock can only be extended:
  /// a new `until` must not be earlier than the current one, and a lock with no end is final. Nobody can shorten
  /// or remove a lock. While it holds, removeLiquidity is refused; collectFees stays open. A launch's locked
  /// position is not yours and is refused.
  public shared ({ caller }) func lockPosition(position : Nat, until : ?Nat64, opId : ?Blob) : async {
    #ok : PositionView;
    #err : Text;
  } {
    if (not opOk(opId)) return #err(RC.coded(OPID_MSG));
    switch (opFind(caller, opId)) {
      case (?#row _) {
        // the lock was made: the reply is the position as it is now
        switch (positionView(position)) {
          case (?v) return #ok(v);
          case null return #err(RC.coded("no position"));
        };
      };
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    if (not B.id(position)) return #err(RC.coded(B.ID_MSG));
    let ?pr = Map.get(positions, Nat.compare, position) else return #err(RC.coded("no position"));
    if (pr.owner != caller) return #err(RC.coded("not your position"));
    if (pr.locked) return #err(RC.coded("a launch's locked position cannot take an owner lock"));
    switch (until) {
      case (?t) { if (t <= secNow()) return #err(RC.coded("until must be a second in the future")) };
      case null {};
    };
    switch (Map.get(ownerLocks, Nat.compare, position), until) {
      case (?null, _) return #err(RC.coded("locked with no end: the lock is final"));
      case (?(?cur), ?t) { if (t < cur) return #err(RC.coded("a lock can only be extended: it holds until second " # Nat64.toText(cur))) };
      case _ {};
    };
    Map.add(ownerLocks, Nat.compare, position, until);
    let r = newRow(caller, #exit({ position; what = "lock" }));
    opBindRow(caller, opId, r.id);
    r.result := lockText(until);
    r.stage := #committed;
    // the reply is read before the await: the lock is written, so the reply is #ok whatever happens after
    let ?v = positionView(position) else Runtime.trap("lockPosition: the position's view is missing");
    await* advance(r);
    #ok(v);
  };

  // ── Position transfer, in two steps: the owner offers, the named principal accepts ──
  let offers = Map.empty<Nat, Principal>(); // position -> the principal it is offered to

  /// Offer one of your positions to `to`, or withdraw your offer (to = null). Nothing moves until `to` accepts. A
  /// new offer replaces the old one; a removal that empties the position ends it. A launch's locked position is not
  /// yours and is refused. Journal row (exit, "offer").
  public shared ({ caller }) func offerPosition(position : Nat, to : ?Principal, opId : ?Blob) : async { #ok : Receipt; #err : Text } {
    if (not opOk(opId)) return #err(RC.coded(OPID_MSG));
    switch (opFind(caller, opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    if (not B.id(position)) return #err(RC.coded(B.ID_MSG));
    let ?pr = Map.get(positions, Nat.compare, position) else return #err(RC.coded("no position"));
    if (pr.owner != caller) return #err(RC.coded("not your position"));
    if (pr.locked) return #err(RC.coded("a launch's locked position cannot be offered"));
    let text = switch to {
      case (?t) {
        if (Principal.isAnonymous(t) or t == self_() or t == caller) return #err(RC.coded("offer it to another principal"));
        Map.add(offers, Nat.compare, position, t);
        "offered to " # Principal.toText(t);
      };
      case null {
        if (Map.get(offers, Nat.compare, position) == null) return #err(RC.coded("no offer of this position to withdraw"));
        Map.remove(offers, Nat.compare, position);
        "offer withdrawn";
      };
    };
    let r = newRow(caller, #exit({ position; what = "offer" }));
    opBindRow(caller, opId, r.id);
    r.result := text;
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r));
  };

  /// Accept a position offered to you. In this message: the owner, the owner's index, the basis and the fees it has
  /// earned (kept by position id) move to you; an owner lock stays and can still only be extended. Refused when it
  /// would put you over your position cap (the offer stays). No token moves. Journal row (exit, "accept") with the
  /// outcome #transferred.
  public shared ({ caller }) func acceptPosition(position : Nat, opId : ?Blob) : async { #ok : Receipt; #err : Text } {
    if (not opOk(opId)) return #err(RC.coded(OPID_MSG));
    switch (opFind(caller, opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    if (not B.id(position)) return #err(RC.coded(B.ID_MSG));
    let ?to = Map.get(offers, Nat.compare, position) else return #err(RC.coded("no offer of this position"));
    if (to != caller) return #err(RC.coded("not your offer: this position is offered to another principal"));
    let ?pr = Map.get(positions, Nat.compare, position) else return #err(RC.coded("no position"));
    if (pr.locked) return #err(RC.coded("a launch's locked position cannot be transferred"));
    if (ownedCount(caller) >= capOf(caller)) return #err(RC.coded("too many positions: the offer stays"));
    let from = pr.owner;
    Map.add(positions, Nat.compare, position, { pr with owner = caller });
    switch (Map.get(ownerPositions, Principal.compare, from)) {
      case (?s) {
        Set.remove(s, Nat.compare, position);
        if (Set.size(s) == 0) Map.remove(ownerPositions, Principal.compare, from);
      };
      case null {};
    };
    let s = switch (Map.get(ownerPositions, Principal.compare, caller)) {
      case (?s) s;
      case null { let s = Set.empty<Nat>(); Map.add(ownerPositions, Principal.compare, caller, s); s };
    };
    Set.add(s, Nat.compare, position);
    Map.remove(offers, Nat.compare, position);
    let r = newRow(caller, #exit({ position; what = "accept" }));
    opBindRow(caller, opId, r.id);
    r.result := "position " # Nat.toText(position) # " from " # Principal.toText(from) # " to " # Principal.toText(caller);
    Map.add(transferOutcomes, Nat.compare, r.id, { position; from; to = caller });
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r));
  };

  /// The principal a position is offered to, if any.
  public query func positionOffer(position : Nat) : async ?Principal { Map.get(offers, Nat.compare, position) };

  /// Collect the fees a position has earned, leaving its liquidity in place.
  public shared ({ caller }) func collectFees(position : Nat, to : ?Account, opId : ?Blob) : async { #ok : Receipt; #err : Text } {
    if (not opOk(opId)) return #err(RC.coded(OPID_MSG));
    switch (opFind(caller, opId)) {
      case (?#row id) return opReplay(id);
      case (?#leg _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    if (not B.id(position)) return #err(RC.coded(B.ID_MSG));
    if (not acctOk(to)) return #err(RC.coded(SUB_MSG));
    let ?pr = Map.get(positions, Nat.compare, position) else return #err(RC.coded("no position"));
    if (pr.owner != caller) return #err(RC.coded("not your position"));
    // a launch's locked position is owned by the exchange; its fees are split by collectLaunchFees only.
    if (pr.locked) return #err(RC.coded("locked position: its fees are collected with collectLaunchFees"));
    let ?rec = Map.get(pools, Nat.compare, pr.pool) else return #err(RC.coded("no pool"));
    let ?q = Map.get(rec.pool.positions, Nat.compare, position) else return #err(RC.coded("no position"));
    // a token's fees are sent only when they are above its ledger fee; the rest stays in the position.
    let (e0, e1) = P.earned(rec.pool, position);
    let take0 = e0 > feeOf(rec.token0);
    let take1 = e1 > feeOf(rec.token1);
    if (not take0 and not take1) return #err(RC.coded("the fees earned are below the ledger fee; they stay in the position and keep adding up"));
    let r = newRow(caller, #exit({ position; what = "collect" }));
    opBindRow(caller, opId, r.id);
    let dest = switch to {
      case (?x) x;
      case null { { owner = caller; subaccount = null } }
    };
    if (q.liquidity > 0) {
      // As in removeLiquidity: only a broken pool state fails here, and a trap (no await yet) undoes the row and the
      // fee update.
      switch (P.burn(rec.pool, position, 0)) {
        case (#err e) Runtime.trap("update: " # e);
        case (#ok _) {}
      };
    };
    switch (P.collect(rec.pool, position, if take0 U.MAX_U128 else 0, if take1 U.MAX_U128 else 0)) {
      case (#err e) Runtime.trap("collect: " # e);
      case (#ok((c0, c1))) {
        addLeg(r, rec.token0, caller, dest, c0, "fees");
        addLeg(r, rec.token1, caller, dest, c1, "fees");
        paid(position, 0, 0, c0, c1);
        Map.add(outcomes, Nat.compare, r.id, #collected({ position; fees0 = c0; fees1 = c1 }));
      };
    };
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r));
  };

  /// Take a claim (a payout that was not delivered) to any account. Only claims proven undelivered
  /// can be redirected; an attempt whose outcome is still unknown is first resolved.
  public shared ({ caller }) func takeClaim(leg : Nat, to : ?Account, opId : ?Blob) : async { #ok : LegView; #err : Text } {
    if (not opOk(opId)) return #err(RC.coded(OPID_MSG));
    switch (opFind(caller, opId)) {
      case (?#leg l) {
        switch (Map.get(legs, Nat.compare, l)) {
          case (?g) return #ok(legView(g));
          case null return #err(RC.coded("no claim"));
        };
      };
      case (?#row _) return #err(RC.coded(OPID_OTHER_MSG));
      case null {};
    };
    if (not B.id(leg)) return #err(RC.coded(B.ID_MSG));
    if (not acctOk(to)) return #err(RC.coded(SUB_MSG));
    let ?g = Map.get(legs, Nat.compare, leg) else return #err(RC.coded("no claim"));
    if (g.owner != caller) return #err(RC.coded("not your claim"));
    switch (g.state) {
      case (#claim why) {
        if (why == BELOW_FEE) return #err(RC.coded("below the ledger fee; it is paid with your next payout in this token to the same account, or merge your claims in this token"));
        switch to {
          case (?x) g.to := x;
          case null {}
        };
        g.created := now();
        g.definitive := null;
        g.state := #queued;
      };
      case (#queued) { switch to {
        case (?x) g.to := x;
        case null {}
      } };
      case (#paid _ or #settled _) { opBindLeg(caller, opId, leg); return #ok(legView(g)) };
      case (#merged l) return #err(RC.coded("merged into claim " # Nat.toText(l)));
      case (#returned) return #err(RC.coded("returned to the DAO book"));
      case (#sending or #unknown) {};
    };
    opBindLeg(caller, opId, leg);
    legHint := true;
    await* payOnce(g);
    kick<system>();
    #ok(legView(g));
  };

  /// Merge all of the caller's undelivered claims in one token into one payout.
  public shared ({ caller }) func mergeClaims(token : Principal, to : ?Account) : async { #ok : LegView; #err : Text } {
    if (not acctOk(to)) return #err(RC.coded(SUB_MSG));
    let ?ids = Map.get(legsByOwner, Principal.compare, caller) else return #err(RC.coded("no claims"));
    var total = 0;
    let merged = List.empty<Leg>();
    for (id in List.values(ids)) {
      switch (Map.get(legs, Nat.compare, id)) {
        case (?g) {
          switch (g.state) {
            case (#claim _) { if (g.token == token) { total += g.amount; List.add(merged, g) } };
            case _ {};
          };
        };
        case null {};
      };
    };
    if (total == 0) return #err(RC.coded("no claims in this token"));
    let r = newRow(caller, #exit({ position = 0; what = "merge claims" }));
    r.stage := #committed;
    for (g in List.values(merged)) { Map.remove(openLegs, Nat.compare, g.id); subFrom(owed, g.token, g.amount) };
    writeLeg(r, token, caller, switch to {
      case (?x) x;
      case null { { owner = caller; subaccount = null } }
    }, total, "merged claims", false, true);
    for (g in List.values(merged)) { g.state := #merged(r.legs[0]) };
    // the merged leg, read before the await (legs are never deleted while their row is kept): the reply is #ok
    let ?g = Map.get(legs, Nat.compare, r.legs[0]) else Runtime.trap("mergeClaims: the merged leg is missing");
    await* advance(r);
    #ok(legView(g));
  };

  // ── Timer: finish what is open ─────────────────────────────────────────────────────

  var sweepingUntil : Nat64 = 0;
  /// Counts sweeps, so a sweep knows whether the lease is still its own.
  transient var sweepEpoch : Nat = 0;
  /// One housekeeping pass, in the message that runs it (the timer's job or runSweep). It takes the pulls and payouts
  /// whose time has come from the schedule (tryIx), at most SWEEP_PULLS rows and SWEEP_LEGS payouts, and works them in
  /// lanes: a lane is one message that works its items one after another, so a pass sends one message per lane, not
  /// one per item (each item's own ledger calls are unchanged). Every item taken is first moved on to its next try
  /// (BACKOFF_SEC), before any message starts: an item that closes leaves the schedule, one still open waits that
  /// long, and an item whose work traps has been moved on already. A pass starts no more lanes than the balance above
  /// SWEEP_HEADROOM covers (CALL_RESERVE each, three calls at once per lane) and at most SWEEP_LANES.
  func sweepPass() : async* () {
    if (sweepingUntil > now()) return;
    sweepingUntil := now() + 900_000_000_000;
    sweepEpoch += 1;
    let mine = sweepEpoch;
    sweepPasses += 1;
    sweepLastStarts := 0;
    let n = now();
    lastPassAt := n;
    try { ignore activateDue() } catch (e) { sweepRefused(e) };
    try { ignore switchWasm() } catch (e) { sweepRefused(e) };
    pruneSearches();
    meterCycles();
    // DAO fees and the SNS root read go out in messages of their own, rare by their own clocks (forwardSec, ROOT_READ_NS)
    if (forwardDue()) { try { ignore forwardJob() } catch (e) { sweepRefused(e) } };
    if (rootReadDue()) {
      rootReadNext := n + ROOT_READ_NS;
      try { ignore rootReadTask() } catch (e) { sweepRefused(e) };
    };
    try {
      if (buildingLaunches().size() > 0) { try { ignore buildJob() } catch (e) { sweepRefused(e) } };
      let bal = Cycles.balance();
      let spare : Nat = if (bal > SWEEP_HEADROOM) bal - SWEEP_HEADROOM else 0;
      let lanes = Nat.min(SWEEP_LANES, spare / (3 * CALL_RESERVE));
      sweepLastRoom := lanes;
      if (lanes == 0) {
        // nothing can start: every due item waits its next step (the balance is low; a top-up and a wake bring it back)
        for (id in dueIds(n).values()) tryAt(id, n + backoffNs(tryFails(id)), tryFails(id) + 1);
      } else {
        // Items of a lane that trapped (suspectRows, suspectLegs) go one to a lane, so the item that traps is found and
        // the others are worked; their lanes come out of the budget first, leaving at least one common lane when there
        // are two or more. Common lanes are work[0 .. common), lanes of one are work[common .. lanes).
        var dueSuspects = 0;
        for (rid in Iter.toArray(Set.values(suspectRows)).values()) { if (rowDue(rid, n)) dueSuspects += 1 };
        for (lid in Iter.toArray(Set.values(suspectLegs)).values()) { if (legDue(lid, n)) dueSuspects += 1 };
        let alone = if (lanes == 1) Nat.min(dueSuspects, 1) else Nat.min(dueSuspects, lanes - 1);
        let common : Nat = lanes - alone;
        var aloneUsed = 0;
        let work = Array.tabulate<List.List<(Nat, Work)>>(lanes, func _ = List.empty<(Nat, Work)>());
        // the side duties, each by its own next time, at the end of the common lanes (a duty that traps ends only its
        // lane's last item)
        var duty = 0;
        func addDuty(w : Work) { if (common > 0) { List.add(work[duty % common], (DUTY_LAST, w)); duty += 1 } };
        if (Map.size(watches) > 0 and n >= watchNext) { watchNext := n + backoffNs(watchFails); watchFails += 1; addDuty(#watch) };
        if (Map.size(tokens) > 0 and n >= auditNext) { auditNext := n + AUDIT_NS; addDuty(#audit) };
        if (Map.size(noRepeat) > 0 and n >= reconNext) { reconNext := n + backoffNs(reconFails); reconFails += 1; addDuty(#reconcile) };
        if (H.heldBytes(swapLog) > historyArchiveBytes and not historyMoving and n >= archiveNext) {
          archiveNext := n + backoffNs(archiveFails);
          archiveFails += 1;
          addDuty(#archive);
        };
        // the due items: rows with open pulls and payouts, each token on at most its free in-flight places
        let rowsTaken = Map.empty<Nat, ()>();
        let perToken = Map.empty<Principal, Nat>(); // items of the token given to lanes this pass
        var rowsN = 0;
        var legsN = 0;
        func place(tok : Principal, fails : Nat, w : Work, suspect : Bool) : Bool {
          let ?t = Map.get(tokens, Principal.compare, tok) else return false;
          let cap = Nat.min(Nat.min(settings.maxInFlightPerToken, LEDGER_QUEUE), lanes);
          if (t.inFlight >= cap) return false;
          if (suspect) {
            if (aloneUsed >= alone) return false;
            List.add(work[common + aloneUsed], (fails, w));
            aloneUsed += 1;
            return true;
          };
          if (common == 0) return false;
          let k = switch (Map.get(perToken, Principal.compare, tok)) { case (?x) x; case null 0 };
          let ways : Nat = Nat.min(cap - t.inFlight, common);
          // a token's items go round its own `ways` lanes, from a lane that depends on the token, so one token's
          // items never run on more lanes at once than it has places in flight
          let first = Nat32.toNat(Principal.hash(tok)) % common;
          List.add(work[(first + k % ways) % common], (fails, w));
          Map.add(perToken, Principal.compare, tok, k + 1);
          true;
        };
        label items for (id in dueIds(n).values()) {
          let fails = tryFails(id);
          switch (Map.get(pulls, Nat.compare, id)) {
            case (?p) {
              switch (p.state) {
                case (#queued or #unknown) {};
                case (#sending) { tryAt(id, n + SWEEP_NS, fails); continue items };
                case _ { tryDrop(id); continue items };
              };
              let ?r = Map.get(rows, Nat.compare, p.row) else { tryDrop(id); continue items };
              if (Map.containsKey(rowsTaken, Nat.compare, r.id)) continue items; // moved on with its row below
              // A pass full of rows leaves the rest where they are on the schedule: the earliest due go first at the
              // next pass, so a backlog larger than a pass is worked in turn (each within ceil(n / SWEEP_PULLS) + 1
              // passes). The next pass is SWEEP_NS after this one (sweepNext).
              if (rowsN >= SWEEP_PULLS) continue items;
              if (r.busyUntil > n) { tryAt(id, n + SWEEP_NS, fails); continue items };
              if (not place(p.token, fails, #row(r.id), Set.contains(suspectRows, Nat.compare, r.id))) { tryAt(id, n + SWEEP_NS, fails); continue items };
              Map.add(rowsTaken, Nat.compare, r.id, ());
              rowsN += 1;
              for (q in r.pulls.values()) {
                let x = pullOf(q);
                if (x.state == #queued or x.state == #unknown) { let f = tryFails(q); tryAt(q, n + backoffNs(f), f + 1) };
              };
              continue items;
            };
            case null {};
          };
          let ?g = Map.get(legs, Nat.compare, id) else { tryDrop(id); continue items };
          switch (g.state) {
            case (#queued or #unknown) {
              // stopped by the token's audit: governance clearing the breaker puts it back at once
              if (Map.containsKey(auditStop, Principal.compare, g.token)) { tryAt(id, n + backoffNs(BACKOFF_SEC.size()), fails); continue items };
            };
            case (#sending) { tryAt(id, n + SWEEP_NS, fails); continue items };
            case (#claim why) {
              if (g.why == FORWARD_WHY and (why == "below the ledger fee" or g.attempts >= settings.claimAutoRetries)) {
                returnForward(g);
                settle(g.row);
                tryDrop(id);
                continue items;
              };
              if (why == "below the ledger fee" or g.attempts >= settings.claimAutoRetries) { tryDrop(id); continue items }; // its owner takes it
              if (Map.containsKey(auditStop, Principal.compare, g.token)) { tryAt(id, n + backoffNs(BACKOFF_SEC.size()), fails); continue items };
            };
            case _ { tryDrop(id); continue items };
          };
          if (legsN >= SWEEP_LEGS) continue items; // as rows: the rest keep their place for the next pass
          if (not place(g.token, fails, #leg(id), Set.contains(suspectLegs, Nat.compare, id))) { tryAt(id, n + SWEEP_NS, fails); continue items };
          // A payout the ledger refused outright (a claim kept for retry, or a refusal to confirm against the blocks)
          // takes the short step: those attempts end by themselves, in a claim its owner takes after
          // claimAutoRetries, so they cost a bounded number of calls. Silence and "busy" take the back-off.
          let refused = g.definitive != null or (switch (g.state) { case (#claim _) true; case _ false });
          switch (g.state) {
            case (#claim _) {
              // a claim kept for retry is queued again here, synchronously, as before
              g.created := now();
              g.definitive := null;
              g.state := #queued;
            };
            case _ {};
          };
          legsN += 1;
          tryAt(id, n + (if refused SWEEP_NS else backoffNs(fails)), fails + 1);
        };
        // the lanes: in each, the items that failed least first, the side duties last
        let tasks = List.empty<([Work], async ())>();
        label start for (i in work.keys()) {
          if (List.size(work[i]) == 0) continue start;
          let ws = Array.map<(Nat, Work), Work>(Array.sort<(Nat, Work)>(List.toArray(work[i]), func(a, b) = Nat.compare(a.0, b.0)), func(x) = x.1);
          try { List.add(tasks, (ws, laneTask(ws))); sweepLastStarts += 1; costLanes += 1 } catch (e) {
            // the IC refused the lane (cycles for the call's reserve): its items are moved on already; no more lanes
            sweepRefused(e);
            break start;
          };
        };
        // A lane that trapped answers with an error. Its items become suspects, each worked alone at its next try; a
        // suspect alone in a lane that traps is the one: it stays a suspect and waits the longest step. A lane that
        // ends clears its items.
        for ((ws, f) in List.values(tasks)) {
          let trapped = try { await f; false } catch (_) { true };
          if (trapped and ws.size() == 1 and isSuspect(ws[0])) { suspectWait(ws[0]); laneTraps += 1 }
          else if (trapped) { for (w in ws.values()) suspectAdd(w); laneTraps += 1 }
          else { for (w in ws.values()) suspectClear(w) };
        };
      };
      sweepFinished += 1;
      sweepFinishedAt := now();
    } catch (e) { sweepRefused(e) };
    compactSweep();
    historyCandleCursor := H.closeDue(candleLog, openCandles, now() / 1_000_000_000, historyCandleCursor, 500);
    legHint := legsWaiting();
    buildHint := buildingLaunches().size() > 0;
    if (sweepEpoch == mine) sweepingUntil := 0;
  };

  // ── Journal retention ──────────────────────────────────────────────────────────────

  /// Finished: done or refused, every pull credited or failed, every leg paid, returned or merged, not busy.
  func rowFinished(r : Row) : Bool {
    switch (r.stage) {
      case (#done or #refused _) {};
      case _ return false;
    };
    if (r.busyUntil > now()) return false;
    for (pid in r.pulls.values()) { if (Map.containsKey(watches, Nat.compare, pid)) return false };
    for (lid in r.legs.values()) { if (Map.containsKey(watches, Nat.compare, lid)) return false };
    for (pid in r.pulls.values()) {
      switch (Map.get(pulls, Nat.compare, pid)) {
        case (?p) { switch (p.state) {
          case (#credited _ or #failed _) {};
          case _ return false;
        } };
        case null {};
      };
    };
    for (lid in r.legs.values()) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) { switch (g.state) {
          case (#paid _ or #settled _ or #returned or #merged _) {};
          case _ return false;
        } };
        case null {};
      };
    };
    true;
  };

  func pullStateText(s : PullState) : Text {
    switch s {
      case (#queued) "queued";
      case (#sending) "sending";
      case (#unknown) "unknown";
      case (#credited b) "credited " # Nat.toText(b);
      case (#failed w) "failed: " # w;
    };
  };
  func lp(t : Text) : Text { Nat.toText(t.size()) # ":" # t };
  func acctText(a : Account) : Text {
    Principal.toText(a.owner) # "." # (switch (a.subaccount) {
      case (?b) hex(b);
      case null "";
    });
  };

  /// A compacted row's canonical text: length-prefixed fields, from what getRow and getPulls show.
  ///   row <id> <stage> <result>, then per pull: pull <id> <token> <from> <amount> <state>,
  ///   then per leg: leg <id> <token> <amount> <to> <state> <why>; an account is owner "." subaccount hex.
  func canon(r : Row) : Text {
    var t = lp("row") # lp(Nat.toText(r.id)) # lp(stageText(r.stage)) # lp(r.result);
    for (pid in r.pulls.values()) {
      switch (Map.get(pulls, Nat.compare, pid)) {
        case (?p) {
          t #= lp("pull") # lp(Nat.toText(p.id)) # lp(Principal.toText(p.token)) # lp(acctText(p.from)) # lp(Nat.toText(p.amount)) # lp(pullStateText(p.state));
        };
        case null {};
      };
    };
    for (lid in r.legs.values()) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) {
          t #= lp("leg") # lp(Nat.toText(g.id)) # lp(Principal.toText(g.token)) # lp(Nat.toText(g.amount)) # lp(acctText(g.to)) # lp(legState(g.state)) # lp(g.why);
        };
        case null {};
      };
    };
    t;
  };

  /// Folds a finished row into the chain and removes it: chain := sha256(chain ++ sha256(canon(row))).
  func compactRow(r : Row, gone : Map.Map<Nat, ()>) {
    historyKeep(r);
    let d = Sha256.Digest(#sha256);
    d.writeBlob(compactedChain);
    d.writeBlob(Sha256.fromBlob(#sha256, Text.encodeUtf8(canon(r))));
    compactedChain := d.sum();
    compactedCount += 1;
    for (pid in r.pulls.values()) { Map.remove(pulls, Nat.compare, pid); Map.remove(openPulls, Nat.compare, pid) };
    for (lid in r.legs.values()) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) { Map.add(gone, Nat.compare, lid, ()); ignore g };
        case null {};
      };
      Map.remove(legs, Nat.compare, lid);
      Map.remove(openLegs, Nat.compare, lid);
    };
    opDropRow(r);
    Map.remove(rows, Nat.compare, r.id);
    Map.remove(standingRows, Nat.compare, r.id);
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
      for (lid in r.legs.values()) {
        switch (Map.get(legs, Nat.compare, lid)) {
          case (?g) Map.add(owners, Principal.compare, g.owner, ());
          case null {};
        };
      };
      compactRow(r, gone);
      List.add(ids, r.id);
    };
    // Held rows: at most 1,000 per pass, from a rotating position, so a long-held set cannot stall the rest.
    let heldNow = List.empty<Nat>();
    label h for ((id, _) in Map.entriesFrom(retentionHeld, Nat.compare, heldCursor)) {
      if (List.size(heldNow) >= 1_000) break h;
      List.add(heldNow, id);
    };
    heldCursor := if (List.size(heldNow) < 1_000) 0 else (switch (List.last(heldNow)) {
      case (?x) x + 1;
      case null 0;
    });
    for (id in List.values(heldNow)) {
      if (List.size(ids) < 500) {
        looked += 1;
        switch (Map.get(rows, Nat.compare, id)) {
          // Still older than the current cutoff: a raised retentionSec applies to held rows too.
          case (?r) {
            if (rowFinished(r) and r.created <= cutoff) { take(r); Map.remove(retentionHeld, Nat.compare, id) };
          };
          case null Map.remove(retentionHeld, Nat.compare, id);
        };
      };
    };
    // The scan reads ahead first (at most 1,000 rows): rows are removed below, not while the map is iterated.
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
    // The owners' leg lists lose the removed legs, each list filtered once.
    for (o in Map.keys(owners)) {
      switch (Map.get(legsByOwner, Principal.compare, o)) {
        case (?xs) {
          let keep = List.filter<Nat>(xs, func(x) { Map.get(gone, Nat.compare, x) == null });
          if (List.size(keep) == 0) Map.remove(legsByOwner, Principal.compare, o) else Map.add(legsByOwner, Principal.compare, o, keep);
        };
        case null {};
      };
    };
    let first = compactedCount - List.size(ids) : Nat;
    var k = 0;
    for (id in List.values(ids)) {
      addCompacted(id, first + k);
      k += 1;
    };
  };

  /// The chain index of a compacted row id: compactedLate, then a binary search in the segment with the greatest
  /// lo not above the id. Both steps are logarithmic in the number of compacted rows.
  func compactedIndex(id : Nat) : ?Nat {
    switch (Map.get(compactedLate, Nat.compare, id)) {
      case (?i) return ?i;
      case null {};
    };
    switch (Map.reverseEntriesFrom(compactedSegments, Nat.compare, id).next()) {
      case (?(_, g)) {
        if (id <= g.hi) {
          var lo = 0;
          var hi = List.size(g.ids);
          while (lo < hi) {
            let m = (lo + hi) / 2;
            if (List.at(g.ids, m) < id) lo := m + 1 else hi := m;
          };
          if (lo < List.size(g.ids) and List.at(g.ids, lo) == id) return ?(g.first + lo);
        };
      };
      case null {};
    };
    null;
  };

  // The sweeper's walk: per sweep at most SWEEP_PULLS rows with open pulls and
  // SWEEP_LEGS payouts are started, from a saved cursor, and at most SWEEP_SCAN ids of each open set are examined;
  // the walk wraps around, so every open item is reached in turn (liveness property L-4 of the TLA+ model, proofs/tla/Journal.tla).
  let SWEEP_PULLS = 100;
  let SWEEP_LEGS = 200;
  /// The most lanes one pass starts (fewer when the balance is low: CALL_RESERVE): each lane is one message, which
  /// works its items one after another. Each start sets cycles aside for its reply until it answers; this bounds what
  /// a pass needs at once, so a backlog drains over several passes at any balance the exchange keeps (measured on a
  /// backlog of 144 items: 144 starts at once were refused at 9.2 TC, allowed at 24 TC). Transient, as every constant
  /// added from here on: a top-level `let` keeps the value of the module it was first installed with across upgrades
  /// (enhanced orthogonal persistence), so a later change of its value would never reach an upgraded exchange.
  transient let SWEEP_LANES = 16;
  /// A constant of module e7d007dd, no longer read (its timer re-arm delay). An upgrade cannot drop a stable variable
  /// (M0169), so it stays declared.
  let LOST_NS : Nat64 = 60_000_000_000;
  /// The cycles the IC holds for one call out until its reply: measured 83 B on a 13-node subnet (53 calls
  /// filled 4.42 TC), rounded up.
  transient let CALL_RESERVE = 100_000_000_000;
  /// Kept free of the pass's starts: the freezing threshold (the exchange runs with 1 day, about 0.02 TC at a 0.7 GB
  /// canister; 30 days would be 0.55 TC and its starts would be refused, not run) and room for users' own calls:
  /// withdrawals, cancels and claims pay in their own message, at any balance. A pass reached by the wake-up reads the
  /// balance less what the timer's calls hold, so its first lane starts at about 1.05 TC (SWEEP_HEADROOM, one lane's
  /// 3 x CALL_RESERVE, and the timer's share; measured, test/py/entries_while_busy.py). With the floor at 1 TC a
  /// backlog draining at 3.29 TC holds up to 1.44 TC (8 lanes) and entries stay open; near 1.6 TC and under, a busy
  /// pass can take the balance it reads under the floor for a while.
  transient let SWEEP_HEADROOM = 500_000_000_000;
  transient var sweepLastRoom = 0;
  // What the passes did (since this module started; not kept across an upgrade): read with sweepMeter.
  transient var sweepPasses = 0;
  transient var sweepFinished = 0;
  transient var sweepFinishedAt : Nat64 = 0;
  transient var sweepLastStarts = 0;
  transient var sweepRefusals = 0;
  // What the exchange's own messages were spent on, since this module started (read with costMeter): wake-ups, passes,
  // lanes, the items the lanes worked by kind, and the round, opening and standing work the timers ran. Every message
  // the exchange starts on its own is one of these; users' own entries are not counted here.
  transient var costWakes = 0;
  transient var costLanes = 0;
  transient var costRows = 0;
  transient var costLegs = 0;
  transient var costDuties = 0;
  transient var costRoundPasses = 0;
  transient var costStandingPasses = 0;
  transient var costHousekeeping = 0;
  public query func costMeter() : async { wakes : Nat; passes : Nat; lanes : Nat; rows : Nat; legs : Nat; duties : Nat; roundPasses : Nat; standingPasses : Nat; housekeeping : Nat; scheduled : Nat; waiting : Nat; nextTry : ?Nat64; sendRefusals : Nat; laneTraps : Nat; suspects : Nat } {
    var waiting = 0;
    for ((_, (_, f)) in Map.entries(tryOf)) { if (f > 0) waiting += 1 };
    var refused = 0;
    for (v in Map.values(ledgerSendsRefused)) refused += v;
    { wakes = costWakes; passes = sweepPasses; lanes = costLanes; rows = costRows; legs = costLegs; duties = costDuties;
      roundPasses = costRoundPasses; standingPasses = costStandingPasses; housekeeping = costHousekeeping;
      scheduled = Map.size(tryOf); waiting; nextTry = (switch (Map.minEntry(tryIx)) { case (?(k, _)) ?k.0; case null null }); sendRefusals = refused;
      laneTraps; suspects = Set.size(suspectRows) + Set.size(suspectLegs) };
  };
  transient var sweepLastRefusal : ?(Nat64, Text) = null;
  func sweepRefused(e : Error) {
    sweepRefusals += 1;
    sweepLastRefusal := ?(now(), Error.message(e));
  };
  /// The housekeeping passes: how many started and finished, when the last one finished, how many self-calls the last
  /// one started, and the IC's refusals of a start (how many, the last one's time and words). `stalled`: payouts or
  /// pulls are open and no pass has finished for 60 s. `cyclesShort`: payouts or pulls are open and the last pass could
  /// start nothing, the balance being under SWEEP_HEADROOM plus one task's reserve: a top-up lets them go on.
  public query func sweepMeter() : async { passes : Nat; finished : Nat; finishedAt : Nat64; lastStarts : Nat; lastRoom : Nat; maxStarts : Nat; refusals : Nat; lastRefusal : ?(Nat64, Text); stalled : Bool; cyclesShort : Bool; wakeRefusals : Nat; wakeAt : Nat64 } {
    let open = Map.size(openLegs) + Map.size(openPulls) > 0;
    { passes = sweepPasses; finished = sweepFinished; finishedAt = sweepFinishedAt; lastStarts = sweepLastStarts; lastRoom = sweepLastRoom; maxStarts = SWEEP_LANES;
      refusals = sweepRefusals; lastRefusal = sweepLastRefusal; stalled = open and now() > sweepFinishedAt + 60_000_000_000; cyclesShort = open and sweepLastRoom == 0; wakeRefusals; wakeAt };
  };
  let SWEEP_SCAN = 2_000;
  // Calls to one ledger at once, whatever maxInFlightPerToken says: the IC's bound on a canister's outstanding
  // requests to one destination is 500.
  let LEDGER_QUEUE = 500;
  /// Where tryAudit's walk of the open pulls and payouts goes on from.
  var pullCursor : Nat = 0;
  var legCursor : Nat = 0;

  /// The ids of `set` from `cursor` on, then from the start, each at most once, at most SWEEP_SCAN of them, and the
  /// cursor after the last one listed (the start again when the walk listed the whole set).
  func scan(set : Map.Map<Nat, ()>, from : Nat) : ([Nat], Nat) {
    let out = List.empty<Nat>();
    var next = from;
    label tail for ((id, _) in Map.entriesFrom(set, Nat.compare, from)) {
      if (List.size(out) >= SWEEP_SCAN) break tail;
      List.add(out, id);
      next := id + 1;
    };
    if (List.size(out) < SWEEP_SCAN) {
      next := 0;
      label head for ((id, _) in Map.entries(set)) {
        if (id >= from or List.size(out) >= SWEEP_SCAN) break head;
        List.add(out, id);
        next := id + 1;
      };
      if (List.size(out) < SWEEP_SCAN) next := 0;
    };
    (List.toArray(out), next);
  };

  // ── The sweep's schedule ──
  // Every open pull and payout has a next-try time (tryIx: time and id, earliest first; tryOf: id to its time and the
  // attempts in a row that left it open). New items get SWEEP_NS: the user's own message works them first. An item the
  // sweep takes and that stays open waits BACKOFF_SEC longer each time, so a ledger that keeps refusing, or a balance
  // the IC starts no call on, costs a few attempts an hour, not one every pass. An item that closes leaves it. The
  // schedule is transient: install and upgrade put every open item on it, due at once.
  transient let tryIx = Map.empty<TimeKey, ()>();
  transient var lastPassAt : Nat64 = 0; // when the last sweep pass started (sweepNext's floor for items left by a full pass)
  transient let tryOf = Map.empty<Nat, (Nat64, Nat)>();
  transient let BACKOFF_SEC : [Nat] = [5, 30, 120, 300, 900, 1800];
  func backoffNs(fails : Nat) : Nat64 { Nat64.fromNat(BACKOFF_SEC[Nat.min(fails, BACKOFF_SEC.size() - 1)] * 1_000_000_000) };
  func tryAt(id : Nat, at : Nat64, fails : Nat) {
    switch (Map.get(tryOf, Nat.compare, id)) {
      case (?(t, _)) Map.remove(tryIx, timeCompare, (t, id));
      case null {};
    };
    Map.add(tryIx, timeCompare, (at, id), ());
    Map.add(tryOf, Nat.compare, id, (at, fails));
  };
  func tryDrop(id : Nat) {
    switch (Map.take(tryOf, Nat.compare, id)) {
      case (?(t, _)) Map.remove(tryIx, timeCompare, (t, id));
      case null {};
    };
  };
  func tryFails(id : Nat) : Nat {
    switch (Map.get(tryOf, Nat.compare, id)) {
      case (?(_, f)) f;
      case null 0;
    };
  };
  /// An open item not on the schedule goes on it, SWEEP_NS on (after a user's own message worked it).
  func tryKeep(id : Nat) {
    if (Map.containsKey(tryOf, Nat.compare, id)) return;
    let open = Map.containsKey(openPulls, Nat.compare, id) or (switch (Map.get(legs, Nat.compare, id)) {
      case (?g) Map.containsKey(openLegs, Nat.compare, id) and legActionable(g);
      case null false;
    });
    if (open) tryAt(id, now() + SWEEP_NS, 0);
  };
  /// After a lane's attempt: a closed item leaves the schedule; an open one keeps the next try it was given.
  func tryLeft(id : Nat) {
    if (not Map.containsKey(openPulls, Nat.compare, id) and not Map.containsKey(openLegs, Nat.compare, id)) tryDrop(id);
  };
  /// The items due at `n`, earliest first, at most SWEEP_SCAN.
  func dueIds(n : Nat64) : [Nat] {
    let out = List.empty<Nat>();
    label d for ((k, _) in Map.entries(tryIx)) {
      if (k.0 > n or List.size(out) >= SWEEP_SCAN) break d;
      List.add(out, k.1);
    };
    List.toArray(out);
  };
  /// Every item on the schedule of token `tok` (every item when null) due now, its count kept: a breaker cleared, or
  /// governance's wake after a top-up.
  func tryNow(tok : ?Principal) {
    let ids = List.empty<Nat>();
    for (id in Map.keys(tryOf)) {
      let t = switch (Map.get(pulls, Nat.compare, id)) {
        case (?p) ?p.token;
        case null { switch (Map.get(legs, Nat.compare, id)) { case (?g) ?g.token; case null null } };
      };
      switch (tok, t) {
        case (null, _) List.add(ids, id);
        case (?a, ?b) { if (a == b) List.add(ids, id) };
        case _ {};
      };
    };
    let n = now();
    for (id in List.values(ids)) tryAt(id, n, tryFails(id));
  };
  /// Housekeeping's check of the open sets, SWEEP_SCAN of each from a rotating place (pullCursor, legCursor): an open
  /// item missing from the schedule goes back on it. Every way an item opens puts it on the schedule; this keeps that
  /// true whatever path is added later.
  func tryAudit() {
    let (ps, pn) = scan(openPulls, pullCursor);
    for (id in ps.values()) tryKeep(id);
    pullCursor := pn;
    let (gs, gn) = scan(openLegs, legCursor);
    for (id in gs.values()) {
      switch (Map.get(legs, Nat.compare, id)) {
        case (?g) { if (legActionable(g)) tryKeep(id) };
        case null {};
      };
    };
    legCursor := gn;
  };
  /// The side duties' own next times (and their failures in a row): the watch of transfers seen twice, the
  /// reconciliation of tokens in doubt and the history archive wait like items when a run leaves them as they were;
  /// the books check rides along at most every AUDIT_NS (housekeeping checks every token anyway).
  transient var watchNext : Nat64 = 0;
  transient var watchFails = 0;
  transient var reconNext : Nat64 = 0;
  transient var reconFails = 0;
  transient var archiveNext : Nat64 = 0;
  transient var archiveFails = 0;
  transient var auditNext : Nat64 = 0;
  transient let AUDIT_NS : Nat64 = 60_000_000_000;

  type Work = { #row : Nat; #leg : Nat; #watch; #audit; #reconcile; #archive };
  /// The sort key of a side duty in its lane: after every item.
  transient let DUTY_LAST = 1_000_000_000;
  /// Rows and payouts that were in a lane that trapped: each goes in a lane of its own at its next try (sweepPass).
  transient let suspectRows = Set.empty<Nat>();
  transient let suspectLegs = Set.empty<Nat>();
  /// Lanes that answered with a trap.
  transient var laneTraps = 0;
  func isSuspect(w : Work) : Bool {
    switch w {
      case (#row id) Set.contains(suspectRows, Nat.compare, id);
      case (#leg id) Set.contains(suspectLegs, Nat.compare, id);
      case _ false;
    };
  };
  func suspectAdd(w : Work) {
    switch w {
      case (#row id) Set.add(suspectRows, Nat.compare, id);
      case (#leg id) Set.add(suspectLegs, Nat.compare, id);
      case _ {};
    };
  };
  func suspectClear(w : Work) {
    switch w {
      case (#row id) Set.remove(suspectRows, Nat.compare, id);
      case (#leg id) Set.remove(suspectLegs, Nat.compare, id);
      case _ {};
    };
  };
  /// The suspect that trapped alone: its open items wait the longest step, and it stays a suspect.
  func suspectWait(w : Work) {
    let at = now() + backoffNs(BACKOFF_SEC.size());
    switch w {
      case (#row id) {
        switch (Map.get(rows, Nat.compare, id)) {
          case (?r) { for (q in r.pulls.values()) { if (Map.containsKey(tryOf, Nat.compare, q)) tryAt(q, at, tryFails(q)) } };
          case null Set.remove(suspectRows, Nat.compare, id);
        };
      };
      case (#leg id) { if (Map.containsKey(tryOf, Nat.compare, id)) tryAt(id, at, tryFails(id)) else Set.remove(suspectLegs, Nat.compare, id) };
      case _ {};
    };
  };
  /// A suspect row is due when one of its open pulls is; a suspect payout when it is. One that left the schedule
  /// leaves the suspects.
  func rowDue(id : Nat, n : Nat64) : Bool {
    let ?r = Map.get(rows, Nat.compare, id) else { Set.remove(suspectRows, Nat.compare, id); return false };
    var on = false;
    for (q in r.pulls.values()) {
      switch (Map.get(tryOf, Nat.compare, q)) { case (?(t, _)) { on := true; if (t <= n) return true }; case null {} };
    };
    if (not on) Set.remove(suspectRows, Nat.compare, id);
    false;
  };
  func legDue(id : Nat, n : Nat64) : Bool {
    switch (Map.get(tryOf, Nat.compare, id)) {
      case (?(t, _)) t <= n;
      case null { Set.remove(suspectLegs, Nat.compare, id); false };
    };
  };
  /// One lane of a pass: its items one after another, in one message. An item's own ledger calls are those it made in
  /// a message of its own before. A trap in one item ends the lane, never the pass: the items after it were moved on
  /// already, and the pass marks the lane's items as suspects, each worked in a lane of its own at its next try.
  func laneTask(ws : [Work]) : async () {
    for (w in ws.values()) {
      switch w {
        case (#row id) {
          costRows += 1;
          switch (Map.get(rows, Nat.compare, id)) {
            case (?r) {
              try { await* advance(r) } catch (_) {};
              for (q in r.pulls.values()) tryLeft(q);
              for (l in r.legs.values()) tryKeep(l);
            };
            case null {};
          };
        };
        case (#leg id) {
          costLegs += 1;
          switch (Map.get(legs, Nat.compare, id)) {
            case (?g) { try { await* payOnce(g) } catch (_) {}; settle(g.row); tryLeft(id) };
            case null tryDrop(id);
          };
        };
        case (#watch) {
          costDuties += 1;
          let before = Map.size(watches);
          try { await* watchSweep() } catch (_) {};
          if (Map.size(watches) < before) { watchFails := 0; watchNext := now() + SWEEP_NS };
        };
        case (#audit) { costDuties += 1; try { await* auditTaskDo() } catch (_) {} };
        case (#reconcile) {
          costDuties += 1;
          let before = Map.size(noRepeat);
          try { await* reconcileTaskDo() } catch (_) {};
          if (Map.size(noRepeat) < before) { reconFails := 0; reconNext := now() + SWEEP_NS };
        };
        case (#archive) {
          costDuties += 1;
          let before = H.heldBytes(swapLog);
          try { await* archiveTaskDo() } catch (_) {};
          if (H.heldBytes(swapLog) < before) { archiveFails := 0; archiveNext := now() + SWEEP_NS };
        };
      };
    };
  };

  func settle(rowId : Nat) {
    switch (Map.get(rows, Nat.compare, rowId)) {
      case (?r) {
        if (r.stage == #committed) {
          var open = false;
          for (lid in r.legs.values()) {
            switch (Map.get(legs, Nat.compare, lid)) {
              case (?g) { switch (g.state) {
                case (#paid _ or #settled _ or #claim _ or #returned) {};
                case _ open := true;
              } };
              case null {};
            };
          };
          if (not open) r.stage := #done;
        };
      };
      case null {};
    };
  };

  /// Governance, or anyone while the exchange is behind: one pass now. A call from another canister while nothing is
  /// late returns at once.
  public shared ({ caller }) func runSweep() : async () {
    if (not isGov(caller) and not behind()) return;
    await* sweepPass();
    kick<system>();
  };

  // ── Views ──────────────────────────────────────────────────────────────────────────

  func stageText(s : Stage) : Text {
    switch s {
      case (#pulling) "pulling";
      case (#inRound p) "in round " # Nat.toText(p);
      case (#inOpening l) "in the opening round of launch " # Nat.toText(l);
      case (#committed) "committed";
      case (#refused w) "refused: " # w;
      case (#done) "done";
    };
  };
  func legState(s : LegState) : Text {
    switch s {
      case (#queued) "queued";
      case (#sending) "sending";
      case (#unknown) "unknown";
      case (#paid b) "paid " # Nat.toText(b);
      case (#claim w) "claim: " # w;
      case (#merged l) "merged into " # Nat.toText(l);
      case (#returned) "returned to the DAO book";
      case (#settled n) "paid (settled by reconciliation, row " # Nat.toText(n) # ")";
    };
  };
  func legView(g : Leg) : LegView {
    { id = g.id; token = g.token; amount = g.amount; to = g.to; state = legState(g.state); why = g.why; status = ?g.state };
  };
  /// The typed outcome of a row: stored at the commit for adds, removals and collections; read from the legs for a
  /// swap (the input taken is the amount less what came back in the input token); the code of a refusal.
  /// A row's outcome kept when it is compacted (src/History.mo), so getRow answers it after compaction.
  func historyKeep(r : Row) {
    switch (outcomeOf(r)) {
      case (?#added a) H.outPut(outcomeLog, r.id, 1, 0, a.position, [a.liquidity, a.used0, a.used1], []);
      case (?#removed a) H.outPut(outcomeLog, r.id, 2, 0, a.position, [a.liquidity, a.amount0, a.amount1, a.fees0, a.fees1], []);
      case (?#collected a) H.outPut(outcomeLog, r.id, 3, 0, a.position, [a.fees0, a.fees1], []);
      case (?#swapped a) H.outPut(outcomeLog, r.id, 4, 0, 0, [a.amountIn, a.amountOut], [a.tokenIn, a.tokenOut]);
      case (?#refused c) H.outPut(outcomeLog, r.id, 5, RC.toNat(c), 0, [], []);
      case null {};
    };
  };
  func historyOutcome(id : Nat) : ?Outcome {
    let ?(tag, code, position, n, t) = H.outGet(outcomeLog, id) else return null;
    switch tag {
      case 1 ?#added({ position; liquidity = n[0]; used0 = n[1]; used1 = n[2] });
      case 2 ?#removed({ position; liquidity = n[0]; amount0 = n[1]; amount1 = n[2]; fees0 = n[3]; fees1 = n[4] });
      case 3 ?#collected({ position; fees0 = n[0]; fees1 = n[1] });
      case 4 ?#swapped({ tokenIn = t[0]; amountIn = n[0]; tokenOut = t[1]; amountOut = n[1] });
      case 5 ?#refused(RC.fromNat(code));
      case _ null;
    };
  };
  func outcomeViewOf(r : Row) : ?OutcomeView {
    switch (Map.get(transferOutcomes, Nat.compare, r.id)) {
      case (?t) ?#transferred(t);
      case null outcomeOf(r);
    };
  };
  func outcomeOf(r : Row) : ?Outcome {
    switch (r.stage) {
      case (#refused t) return ?#refused(RC.classify(t));
      case (#committed or #done) {};
      case _ return null;
    };
    switch (Map.get(outcomes, Nat.compare, r.id)) {
      case (?o) return ?o;
      case null {};
    };
    switch (r.kind) {
      case (#swap q) {
        var back = 0;
        var out = 0;
        for (lid in r.legs.values()) {
          switch (Map.get(legs, Nat.compare, lid)) {
            case (?g) {
              if (g.token == q.tokenOut and g.why == "swap output") out += g.amount;
              if (g.token == q.tokenIn and g.why != "swap output") back += g.amount;
            };
            case null {};
          };
        };
        ?#swapped({ tokenIn = q.tokenIn; amountIn = if (back >= q.amountIn) 0 else q.amountIn - back : Nat; tokenOut = q.tokenOut; amountOut = out });
      };
      case _ null;
    };
  };
  func receipt(r : Row) : Receipt {
    let ls = Array.filterMap<Nat, LegView>(r.legs, func(id) { switch (Map.get(legs, Nat.compare, id)) {
      case (?g) ?legView(g);
      case null null;
    } });
    { row = r.id; stage = stageText(r.stage); result = r.result; legs = ls; compacted = null; status = ?r.stage; outcome = outcomeViewOf(r) };
  };

  public type PullView = { id : Nat; token : Principal; from : Account; amount : Nat; state : Text };
  public query func getPulls(row : Nat) : async [PullView] {
    if (not B.id(row)) return [];
    let ?r = Map.get(rows, Nat.compare, row) else return [];
    Array.map<Nat, PullView>(
      r.pulls,
      func(id) {
        let p = pullOf(id);
        {
          id;
          token = p.token;
          from = p.from;
          amount = p.amount;
          state = switch (p.state) {
            case (#queued) "queued";
            case (#sending) "sending";
            case (#unknown) "unknown";
            case (#credited b) "credited " # Nat.toText(b);
            case (#failed w) "failed: " # w;
          };
        };
      },
    );
  };
  public query func rowCount() : async Nat { nextId };

  public type CarryView = { left : Nat; out : Nat; rounds : Nat; held : Nat };
  /// What is left of an order that rounds filled in part, the output it has had, the rounds it was filled in, and
  /// the output held for it (paid in one leg when the order ends).
  public query func getCarry(id : Nat) : async ?CarryView {
    if (not B.id(id)) return null;
    switch (Map.get(carries, Nat.compare, id)) {
      case (?c) ?{ left = c.left; out = c.out; rounds = c.rounds; held = heldOf(id) };
      case null null;
    };
  };
  public query func getRow(id : Nat) : async ?Receipt {
    if (not B.id(id)) return null;
    switch (Map.get(rows, Nat.compare, id)) {
      case (?r) ?receipt(r);
      case null {
        switch (compactedIndex(id)) {
          case (?i) ?{ row = id; stage = "compacted"; result = ""; legs = []; compacted = ?{ chainIndex = i }; status = null; outcome = historyOutcome(id) };
          case null null;
        };
      };
    };
  };

  public type JournalView = {
    retentionSec : Nat;
    pendingRetentionSec : ?Nat;
    rows : Nat;
    pulls : Nat;
    legs : Nat;
    compacted : Nat;
    chain : Blob;
    held : Nat;
    forgotten : Nat;
    batches : Nat;
  };
  public query func getJournal() : async JournalView {
    {
      retentionSec;
      pendingRetentionSec;
      rows = Map.size(rows);
      pulls = Map.size(pulls);
      legs = Map.size(legs);
      compacted = compactedCount;
      chain = compactedChain;
      held = Map.size(retentionHeld);
      forgotten = forgottenCount;
      batches = Map.size(compactedSegments) + Map.size(compactedLate) + List.size(compactedBatches);
    };
  };

  public shared query ({ caller }) func myClaims(owner : Principal) : async [LegView] {
    unpagedRead(caller);
    let ?ids = Map.get(legsByOwner, Principal.compare, owner) else return [];
    let out = List.empty<LegView>();
    for (id in List.values(ids)) {
      switch (Map.get(legs, Nat.compare, id)) {
        case (?g) { switch (g.state) {
          case (#paid _ or #settled _ or #merged _) {};
          case _ List.add(out, legView(g));
        } };
        case null {};
      };
    };
    List.toArray(out);
  };

  public type PoolView = {
    id : Nat;
    token0 : Principal;
    token1 : Principal;
    fee : Nat;
    sqrtPriceX96 : Nat;
    tick : Int;
    liquidity : Nat;
    reserve0 : Nat;
    reserve1 : Nat;
    dao0 : Nat;
    dao1 : Nat;
    fg0 : Nat;
    fg1 : Nat;
    ticks : Nat;
    positions : Nat;
    /// the account taking a share of the DAO's part, and its basis points
    share : ?Share;
  };
  func poolView(x : PoolRec) : PoolView {
    let p = x.pool;
    {
      id = p.id;
      token0 = x.token0;
      token1 = x.token1;
      fee = p.fee;
      sqrtPriceX96 = p.sqrtPriceX96;
      tick = p.tick;
      liquidity = p.liquidity;
      reserve0 = p.reserve0;
      reserve1 = p.reserve1;
      dao0 = p.dao0;
      dao1 = p.dao1;
      fg0 = p.fg0;
      fg1 = p.fg1;
      ticks = Map.size(p.ticks);
      positions = Map.size(p.positions);
      share = Map.get(poolShare, Nat.compare, p.id);
    };
  };
  public query func getPool(id : Nat) : async ?PoolView {
    if (not B.id(id)) return null;
    switch (Map.get(pools, Nat.compare, id)) {
      case (?x) ?poolView(x);
      case null null;
    };
  };
  public shared query ({ caller }) func listPools() : async [PoolView] {
    unpagedRead(caller);
    Iter.toArray(Iter.map<PoolRec, PoolView>(Map.values(pools), poolView));
  };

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
    { items = List.toArray(out); next = if (pos < total) ?pos else null; total };
  };

  // Upper bounds of the Candid encoding of one value: LEB128 for nat, SLEB128 for int, a principal as its flag,
  // length and bytes, text as its length and UTF-8 bytes.
  func natBytes(n : Nat) : Nat { var k = 1; var x = n / 128; while (x > 0) { k += 1; x /= 128 }; k };
  func intBytes(i : Int) : Nat { natBytes(Int.abs(i) * 2) };
  func prinBytes(p : Principal) : Nat { let n = Blob.size(Principal.toBlob(p)); 1 + natBytes(n) + n };
  func textBytes(t : Text) : Nat { let n = Blob.size(Text.encodeUtf8(t)); natBytes(n) + n };
  func optNatBytes(o : ?Nat) : Nat { switch o {
    case (?n) 1 + natBytes(n);
    case null 1;
  } };
  func acctBytes(a : L.Account) : Nat {
    prinBytes(a.owner) + (switch (a.subaccount) {
      case (?s) 1 + natBytes(Blob.size(s)) + Blob.size(s);
      case null 1;
    });
  };
  func natsBytes(v : [Nat]) : Nat { var n = natBytes(v.size()); for (x in v.values()) n += natBytes(x); n };

  func poolViewBytes(v : PoolView) : Nat {
    natBytes(v.id) + prinBytes(v.token0) + prinBytes(v.token1) + natBytes(v.fee) + natBytes(v.sqrtPriceX96) + intBytes(v.tick) + natBytes(v.liquidity) + natBytes(v.reserve0) + natBytes(v.reserve1) + natBytes(v.dao0) + natBytes(v.dao1) + natBytes(v.fg0) + natBytes(v.fg1) + natBytes(v.ticks) + natBytes(v.positions) + (switch (v.share) {
      case (?sh) 1 + prinBytes(sh.to.owner) + 34 + natBytes(sh.bps);
      case null 1;
    });
  };
  func launchViewBytes(v : LaunchView) : Nat {
    natBytes(v.id) + prinBytes(v.creator) + textBytes(v.name) + textBytes(v.symbol) + (switch (v.ledger) {
      case (?p) 1 + prinBytes(p);
      case null 1;
    }) + prinBytes(v.quote) + textBytes(v.stage) + natsBytes([v.q0, v.t0, v.s, v.supply, v.poolTokens, v.q, v.t, v.sold, v.realQuote, v.feeBps]) + 8 + natsBytes([v.openingNet, v.openingCapNet, v.creatorNet, v.creatorCapNet]) + 1 + natsBytes(v.openingOrders) + optNatBytes(v.pool) + optNatBytes(v.position) + natBytes(v.attempts) + natBytes(v.pricedOut) + optNatBytes(v.sidePosition) + (switch (v.waiting) {
      case (?t) 1 + textBytes(t);
      case null 1;
    }) + natsBytes([v.createsSent, v.createsLost]) + (switch (v.controller) {
      case (?p) 1 + prinBytes(p);
      case null 1;
    }) + textBytes(v.registration) + optNatBytes(v.ledgerCycles) + 9;
  };
  func tokenViewBytes(v : TokenView) : Nat {
    prinBytes(v.ledger) + textBytes(v.symbol) + natBytes(v.fee) + 1 + natBytes(v.minPosition) + 1 + textBytes(v.reason) + 1 + (switch (v.listedBy) {
      case (?p) 1 + prinBytes(p);
      case null 1;
    }) + (switch (v.reservation) {
      case (?rv) 1 + prinBytes(rv.holder) + 8;
      case null 1;
    }) + (switch (v.moduleHash) {
      case (?h) 1 + h.size();
      case null 1;
    });
  };
  func legViewBytes(v : LegView) : Nat {
    natBytes(v.id) + prinBytes(v.token) + natBytes(v.amount) + acctBytes(v.to) + textBytes(v.state) + textBytes(v.why) + 2 + (switch (v.status) {
      case (?(#paid n or #merged n or #settled n)) natBytes(n);
      case (?(#claim t)) textBytes(t);
      case _ 0;
    });
  };
  func bookBytes(v : Book) : Nat {
    prinBytes(v.token) + natsBytes([v.reserves, v.escrow, v.owed, v.total, v.inFlight]);
  };
  func tickBytes((t, n) : (Int, Int)) : Nat { intBytes(t) + intBytes(n) };

  /// listPools, a page at a time.
  public shared query ({ caller }) func listPoolsPage(start : Nat, limit : Nat) : async Page<PoolView> {
    heavyRead(caller);
    listPoolsPageRead(start, limit);
  };
  func listPoolsPageRead(start : Nat, limit : Nat) : Page<PoolView> {
    page<PoolRec, PoolView>(Map.values(pools), Map.size(pools), start, limit, func(x) { ?poolView(x) }, poolViewBytes);
  };

  /// listLaunches, a page at a time.
  public query func listLaunchesPage(start : Nat, limit : Nat) : async Page<LaunchView> {
    page<LaunchRec, LaunchView>(Map.values(launches), Map.size(launches), start, limit, func(l) { ?launchView(l) }, launchViewBytes);
  };

  /// listTokens, a page at a time.
  public query func listTokensPage(start : Nat, limit : Nat) : async Page<TokenView> {
    page<TokenInfo, TokenView>(
      Map.values(tokens),
      Map.size(tokens),
      start,
      limit,
      func(t) { ?tokenView(t) },
      tokenViewBytes,
    );
  };

  /// myClaims, a page at a time. Positions run over all of the owner's payouts; paid and merged ones are left out
  /// of the items, as in myClaims.
  public shared query ({ caller }) func myClaimsPage(owner : Principal, start : Nat, limit : Nat) : async Page<LegView> {
    heavyRead(caller);
    myClaimsPageRead(owner, start, limit);
  };
  func myClaimsPageRead(owner : Principal, start : Nat, limit : Nat) : Page<LegView> {
    let ?ids = Map.get(legsByOwner, Principal.compare, owner) else return { items = []; next = null; total = 0 };
    page<Nat, LegView>(
      List.values(ids),
      List.size(ids),
      start,
      limit,
      func(id) {
        switch (Map.get(legs, Nat.compare, id)) {
          case (?g) { switch (g.state) {
            case (#paid _ or #settled _ or #merged _) null;
            case _ ?legView(g);
          } };
          case null null;
        };
      },
      legViewBytes,
    );
  };

  /// books, a page at a time (one book per listed token, in the order of books).
  public shared query ({ caller }) func booksPage(start : Nat, limit : Nat) : async Page<Book> {
    heavyRead(caller);
    booksPageRead(start, limit);
  };
  func booksPageRead(start : Nat, limit : Nat) : Page<Book> {
    page<(Principal, TokenInfo), Book>(
      Map.entries(tokens),
      Map.size(tokens),
      start,
      limit,
      func((tk, t)) {
        var res = 0;
        for (x in Map.values(pools)) {
          if (x.token0 == tk) res += x.pool.reserve0;
          if (x.token1 == tk) res += x.pool.reserve1;
        };
        for (l in Map.values(launches)) { res += curveHolds(l, tk) };
        res += get(daoBook, tk);
        res += get(shareTotal, tk);
        let e = get(escrow, tk);
        let o = get(owed, tk);
        ?{ token = tk; reserves = res; escrow = e; owed = o; total = res + e + o; inFlight = t.inFlight };
      },
      bookBytes,
    );
  };

  /// poolTicks, a page at a time.
  public shared query ({ caller }) func poolTicksPage(pid : Nat, start : Nat, limit : Nat) : async Page<(Int, Int)> {
    heavyRead(caller);
    poolTicksPageRead(pid, start, limit);
  };
  func poolTicksPageRead(pid : Nat, start : Nat, limit : Nat) : Page<(Int, Int)> {
    if (not B.id(pid)) return { items = []; next = null; total = 0 };
    let ?x = Map.get(pools, Nat.compare, pid) else return { items = []; next = null; total = 0 };
    page<(Int, P.TickInfo), (Int, Int)>(Map.entries(x.pool.ticks), Map.size(x.pool.ticks), start, limit, func((t, i)) { ?(t, i.net) }, tickBytes);
  };
  public query func poolFor(tokenA : Principal, tokenB : Principal, fee : Nat) : async ?Nat {
    if (not B.amount(fee)) return null;
    let (x, y) = if (Principal.compare(tokenA, tokenB) == #less) (tokenA, tokenB) else (tokenB, tokenA);
    Map.get(pairs, Text.compare, pairKey(x, y, fee));
  };

  /// owed: credited to the position; earned: what a collection could take now (owed plus fees since its last update)
  /// basis: what the position took in and gave back (null for a position made before these counters existed)
  public type BasisView = { put0 : Nat; put1 : Nat; back0 : Nat; back1 : Nat; fees0Paid : Nat; fees1Paid : Nat };
  public type PositionView = {
    id : Nat;
    owner : Principal;
    pool : Nat;
    lower : Int;
    upper : Int;
    liquidity : Nat;
    owed0 : Nat;
    owed1 : Nat;
    earned0 : Nat;
    earned1 : Nat;
    locked : Bool;
    basis : ?BasisView;
    /// a launch's lock, or the owner's lock (the second it ends, null for no end)
    lock : ?{ #launch; #owner : ?Nat64 };
  };
  func positionView(id : Nat) : ?PositionView {
    let ?pr = Map.get(positions, Nat.compare, id) else return null;
    let ?rec = Map.get(pools, Nat.compare, pr.pool) else return null;
    let ?q = Map.get(rec.pool.positions, Nat.compare, id) else return null;
    let (earned0, earned1) = P.earned(rec.pool, id);
    let basis = switch (Map.get(positionBasis, Nat.compare, id)) {
      case (?b) ?{
        put0 = b.put0;
        put1 = b.put1;
        back0 = b.back0;
        back1 = b.back1;
        fees0Paid = b.fees0Paid;
        fees1Paid = b.fees1Paid;
      };
      case null null;
    };
    ?{
      id;
      owner = pr.owner;
      pool = pr.pool;
      lower = q.lower;
      upper = q.upper;
      liquidity = q.liquidity;
      owed0 = q.owed0;
      owed1 = q.owed1;
      earned0;
      earned1;
      locked = pr.locked;
      basis;
      lock = if (pr.locked) ?#launch else switch (Map.get(ownerLocks, Nat.compare, id)) {
        case (?u) ?#owner(u);
        case null null;
      };
    };
  };
  public query func getPosition(id : Nat) : async ?PositionView {
    if (not B.id(id)) return null;
    positionView(id);
  };
  /// An owner's positions in id order, starting after `after`, at most `take` of them and never more than 100.
  public shared query ({ caller }) func myPositions(owner : Principal, after : ?Nat, take : Nat) : async [PositionView] {
    heavyRead(caller);
    myPositionsRead(owner, after, take);
  };
  func myPositionsRead(owner : Principal, after : ?Nat, take : Nat) : [PositionView] {
    if (not B.optId(after) or not B.amount(take)) return [];
    let ?s = Map.get(ownerPositions, Principal.compare, owner) else return [];
    let n = Nat.min(take, MY_POSITIONS_PAGE);
    let out = List.empty<PositionView>();
    let from = switch after {
      case (?a) a + 1;
      case null 0;
    };
    label page for (id in Set.valuesFrom(s, Nat.compare, from)) {
      if (List.size(out) >= n) break page;
      switch (positionView(id)) {
        case (?v) List.add(out, v);
        case null {}
      };
    };
    List.toArray(out);
  };
  let MY_POSITIONS_PAGE = 100;
  /// A pool's swap volume over the last 24 hours (the current hour and the 23 before it) and its owners' fees over
  /// the last 30 days (today and the 29 days before it), in token units; `since` is the first hour recorded.
  public type ActivityView = { in0_24h : Nat; in1_24h : Nat; lpFee0_30d : Nat; lpFee1_30d : Nat; since : Nat64 };
  public query func poolActivity(pid : Nat) : async ?ActivityView {
    if (not B.id(pid)) return null;
    let ?g = Map.get(activity, Nat.compare, pid) else return null;
    let t = now();
    let h = t / HOUR_NS;
    let d = t / DAY_NS;
    var in0 = 0;
    var in1 = 0;
    var f0 = 0;
    var f1 = 0;
    for (b in g.hours.values()) {
      if (b.start >= (if (h >= 23) (h - 23) * HOUR_NS else (0 : Nat64)) and b.start <= h * HOUR_NS and b.start > 0) {
        in0 += b.in0;
        in1 += b.in1;
      };
    };
    for (b in g.days.values()) {
      if (b.start >= (if (d >= 29) (d - 29) * DAY_NS else (0 : Nat64)) and b.start <= d * DAY_NS and b.start > 0) {
        f0 += b.lpFee0;
        f1 += b.lpFee1;
      };
    };
    ?{ in0_24h = in0; in1_24h = in1; lpFee0_30d = f0; lpFee1_30d = f1; since = g.since };
  };

  public type Quote = {
    out : Nat;
    hops : [{ pool : Nat; amountIn : Nat; amountOut : Nat; sqrtPriceAfter : Nat; ticksCrossed : Nat; capped : Bool }];
    unfilled : [(Principal, Nat)];
  };
  public shared query ({ caller }) func quote(tokenIn : Principal, amountIn : Nat, route : [Nat], sqrtPriceLimitX96 : ?Nat) : async {
    #ok : Quote;
    #err : Text;
  } {
    heavyRead(caller);
    quoteRead(tokenIn, amountIn, route, sqrtPriceLimitX96);
  };
  func quoteRead(tokenIn : Principal, amountIn : Nat, route : [Nat], sqrtPriceLimitX96 : ?Nat) : {
    #ok : Quote;
    #err : Text;
  } {
    switch (B.first([(B.amount(amountIn), B.AMOUNT_MSG), (B.ids(route), B.ID_MSG), (B.optSqrtPrice(sqrtPriceLimitX96), B.PRICE_MSG)])) {
      case (?e) return #err(e);
      case null {};
    };
    switch (planRoute(tokenIn, amountIn, route, sqrtPriceLimitX96)) {
      case (#err e) #err e;
      case (#ok((hops, out, left))) {
        #ok({
          out;
          unfilled = left;
          hops = Array.map<Hop, { pool : Nat; amountIn : Nat; amountOut : Nat; sqrtPriceAfter : Nat; ticksCrossed : Nat; capped : Bool }>(hops, func(h) { { pool = h.rec.pool.id; amountIn = P.planIn(h.plan); amountOut = P.planOut(h.plan); sqrtPriceAfter = h.plan.sqrtPriceX96; ticksCrossed = h.plan.crosses.size(); capped = h.plan.capped } });
        });
      };
    };
  };

  /// The exchange's books per token: pool reserves, escrow, owed. Their sum must equal the ledger balance.
  public type Book = { token : Principal; reserves : Nat; escrow : Nat; owed : Nat; total : Nat; inFlight : Nat };
  public shared query ({ caller }) func books() : async [Book] {
    unpagedRead(caller);
    let out = List.empty<Book>();
    for ((tk, t) in Map.entries(tokens)) {
      var res = 0;
      for (x in Map.values(pools)) {
        if (x.token0 == tk) res += x.pool.reserve0;
        if (x.token1 == tk) res += x.pool.reserve1;
      };
      for (l in Map.values(launches)) { res += curveHolds(l, tk) };
      res += get(daoBook, tk);
      res += get(shareTotal, tk);
      let e = get(escrow, tk);
      let o = get(owed, tk);
      List.add(out, { token = tk; reserves = res; escrow = e; owed = o; total = res + e + o; inFlight = t.inFlight });
    };
    List.toArray(out);
  };

  /// Pool audits: positions at the current price + fees owed + DAO fees fit in reserves; fees credited <= fees paid.
  public shared query ({ caller }) func audits() : async [(Nat, Bool)] {
    unpagedRead(caller);
    Iter.toArray(Iter.map<PoolRec, (Nat, Bool)>(Map.values(pools), func(x) { (x.pool.id, P.audit(x.pool).ok) }));
  };

  /// Canonical text of the engine state and the books (not the journal), read in pages: equal text = equal state.
  /// Pools and positions are listed in creation order without their ids, and zero book entries are
  /// left out, so two histories that differ only by refused requests (which use up ids) compare equal.
  /// Sections, each a list of items: 0 pools (each pool's tuple, then each of its ticks, then each of its
  /// positions), 1 the books (escrow, owed, dao), 2 launches, 3 the owner index, 4 basis, 5 activity (one item per
  /// position id, with its hour and day buckets). The first page of section 3 starts with "|pools-reads|": after it
  /// come the Pools page's reads. The owner index and the basis name positions by id, so a
  /// comparison across such histories maps those ids by their order.
  /// `after` is the number of items of the section already read (null = 0); `take` is read as 1..500. `next` is the
  /// `after` of the following page, or null at the section's end. Sections 0 to 5 read in order, every page until
  /// `next` is null, give one canonical text. Pages read between two state changes are not one snapshot.
  public shared query ({ caller }) func stateTextPage(section : Nat, after : ?Nat, take : Nat) : async { text : Text; next : ?Nat } {
    heavyRead(caller);
    stateTextPageRead(section, after, take);
  };
  func stateTextPageRead(section : Nat, after : ?Nat, take : Nat) : { text : Text; next : ?Nat } {
    let skip = switch after {
      case (?a) a;
      case null 0;
    };
    let n = Nat.max(1, Nat.min(take, 500));
    var s = "";
    var seen = 0; // items of the section passed so far, on earlier pages or this one
    var got = 0; // items on this page
    var more = false;
    // True when the next item belongs on this page; false when it is before the page, or past it (then `more`).
    func want() : Bool {
      if (got >= n) { more := true; return false };
      seen += 1;
      if (seen <= skip) return false;
      got += 1;
      true;
    };
    switch section {
      case 0 {
        label poolsLoop for (x in Map.values(pools)) {
          let p = x.pool;
          let k = 1 + Map.size(p.ticks) + Map.size(p.positions);
          if (seen + k <= skip) { seen += k; continue poolsLoop };
          if (want()) s #= debug_show ((x.token0, x.token1, p.fee, p.sqrtPriceX96, p.tick, p.liquidity, p.fg0, p.fg1, p.dao0, p.dao1, p.reserve0, p.reserve1, p.lpFeesPaid0, p.lpFeesPaid1));
          if (more) break poolsLoop;
          for ((t, i) in Map.entries(p.ticks)) {
            if (want()) s #= debug_show ((t, i.gross, i.net, i.out0, i.out1));
            if (more) break poolsLoop;
          };
          for (q in Map.values(p.positions)) {
            if (want()) s #= debug_show ((q.lower, q.upper, q.liquidity, q.in0, q.in1, q.owed0, q.owed1));
            if (more) break poolsLoop;
          };
        };
      };
      case 1 {
        label booksLoop {
          for ((t, v) in Map.entries(escrow)) {
            if (v > 0) { if (want()) s #= debug_show (("escrow", t, v)); if (more) break booksLoop };
          };
          for ((t, v) in Map.entries(owed)) {
            if (v > 0) { if (want()) s #= debug_show (("owed", t, v)); if (more) break booksLoop };
          };
          for ((t, v) in Map.entries(daoBook)) {
            if (v > 0) { if (want()) s #= debug_show (("dao", t, v)); if (more) break booksLoop };
          };
          for ((k, (_, _, v)) in Map.entries(shareBook)) {
            if (v > 0) { if (want()) s #= debug_show (("share", k, v)); if (more) break booksLoop };
          };
        };
      };
      case 2 {
        label launchesLoop for (l in Map.values(launches)) {
          if (want()) s #= debug_show (("curve", l.curve.q, l.curve.t, l.curve.sold, l.openingNet, launchStage(l.stage), pricedOut(l), Map.get(sidePositions, Nat.compare, l.id)));
          if (more) break launchesLoop;
        };
      };
      case 3 {
        if (skip == 0) s #= "|pools-reads|";
        label ownersLoop for ((o, ids) in Map.entries(ownerPositions)) {
          if (want()) s #= debug_show (("owner", o, Iter.toArray(Set.values(ids))));
          if (more) break ownersLoop;
        };
      };
      case 4 {
        label basisLoop for ((id, b) in Map.entries(positionBasis)) {
          if (want()) s #= debug_show (("basis", id, b.put0, b.put1, b.back0, b.back1, b.fees0Paid, b.fees1Paid));
          if (more) break basisLoop;
        };
      };
      case 5 {
        label activityLoop for ((id, g) in Map.entries(activity)) {
          if (want()) {
            s #= debug_show (("activity", id, g.since));
            for (b in g.hours.values()) {
              if (b.start > 0) s #= debug_show (("h", b.start, b.in0, b.in1, b.lpFee0, b.lpFee1));
            };
            for (b in g.days.values()) {
              if (b.start > 0) s #= debug_show (("d", b.start, b.in0, b.in1, b.lpFee0, b.lpFee1));
            };
          };
          if (more) break activityLoop;
        };
      };
      case _ {};
    };
    { text = s; next = if (more) ?(skip + got) else null };
  };

  public query func meters() : async {
    entry : Nat64;
    commit : Nat64;
    clear : Nat64;
    clearMax : Nat64;
    entryMax : Nat64;
    commitMax : Nat64;
    lastClear : Nat64;
    clears : Nat;
    clearSkips : Nat;
    passesMax : Nat;
    cycles : { balance : Nat; reserve : Nat; spentByLaunches : Nat; lowSince : ?Nat64; refusing : Bool };
    timers : { sweep : Nat; rounds : Nat; standing : Nat; housekeeping : Nat; sweepAt : ?Nat64; roundsAt : ?Nat64; standingAt : ?Nat64 };
  } {
    {
      entry = meterEntry;
      commit = meterCommit;
      clear = meterClear;
      clearMax = meterClearMax;
      entryMax = meterEntryMax;
      commitMax = meterCommitMax;
      lastClear = meterLastClear;
      clears = meterClears;
      clearSkips = meterClearSkips;
      passesMax = meterPassesMax;
      cycles = { balance = Cycles.balance(); reserve = cyclesReserve; spentByLaunches = cyclesSpentByLaunches; lowSince = cyclesLowSince; refusing = lowCycles() };
      timers = {
        sweep = sweepSlot.runs;
        rounds = roundSlot.runs;
        standing = standingSlot.runs;
        housekeeping = housekeepingRuns;
        sweepAt = armedAt(sweepSlot);
        roundsAt = armedAt(roundSlot);
        standingAt = armedAt(standingSlot);
      };
    };
  };

  /// Initialized ticks of a pool with their net liquidity (the second implementations replay swaps from these).
  public shared query ({ caller }) func poolTicks(pid : Nat) : async [(Int, Int)] {
    unpagedRead(caller);
    if (not B.id(pid)) return [];
    let ?x = Map.get(pools, Nat.compare, pid) else return [];
    Iter.toArray(Iter.map<(Int, P.TickInfo), (Int, Int)>(Map.entries(x.pool.ticks), func((t, i)) { (t, i.net) }));
  };

  /// Open pulls and legs, and of them those whose block search is under way (past their dedupe window and not yet
  /// settled from the ledger's blocks). An item counts from the first sweep that searches for it.
  public query func openWork() : async { pulls : Nat; legs : Nat; searching : Nat } {
    var n = 0;
    for ((id, s) in Map.entries(searches)) { if (searchLive(id, s)) n += 1 };
    { pulls = Map.size(openPulls); legs = Map.size(openLegs); searching = n };
  };
  public query func getSettings() : async S.Settings { settings };
  public query func isPaused() : async Bool { paused };
  public query func tokenState(t : Principal) : async ?{
    fee : Nat;
    breaker : Bool;
    reason : Text;
    delisted : Bool;
    inFlight : Nat;
  } {
    switch (Map.get(tokens, Principal.compare, t)) {
      case (?i) ?{
        fee = i.fee;
        breaker = i.breaker;
        reason = i.breakerReason;
        delisted = i.delisted;
        inFlight = i.inFlight;
      };
      case null null;
    };
  };

  // ── Standing orders ──────────────────────────────────────────────
  // An order waits for a condition on its pool's average price, or for a time, with its whole input held in escrow
  // from placement. When it fires it becomes an ordinary swap row, with its floor as the row's minimum. A large one
  // joins its pool's round; a DCA slice and a scheduled swap always do.

  public type StandingKind = {
    #limit : { price : Nat }; // sell when the average reaches price
    #stop : { price : Nat; slipBps : Nat }; // sell when the average falls to price
    #trailing : { trailBps : Nat; slipBps : Nat }; // sell when the average falls trailBps below its high
    #dca : { slices : Nat; intervalSec : Nat; maxDeviationBps : Nat }; // a slice every intervalSec
    #at : { time : Nat64; maxDeviationBps : Nat }; // once, at time (ns)
  };
  public type OnMiss = { #keep; #refund };
  public type StandingState = { #pulling; #active; #fired; #executing : Nat; #stopped : Text; #ended : Text };
  /// A firing: when, the average it read, its trigger tick, and the check (the standing timer's run number) it fired at.
  public type Fire = { at : Nat64; avgTick : Int; triggerTick : Int; check : Nat };
  type Standing = {
    id : Nat;
    owner : Principal;
    from : Account;
    to : Account;
    pool : Nat;
    tokenIn : Principal;
    tokenOut : Principal;
    z : Bool; // sells token0
    kind : StandingKind;
    onMiss : OnMiss;
    total : Nat;
    created : Nat64;
    expires : Nat64;
    placeRow : Nat;
    level : Int;
    above : Bool; // limit and stop: fires when the average tick is at least level (above) or at most it
    d : Int; // trailing: the trail in ticks
    var left : Nat;
    var state : StandingState;
    var nextAt : Nat64;
    var timed : Bool;
    var slicesDone : Nat;
    var seq : Nat;
    var rows : [Nat];
    var fires : [Fire];
    var firings : Nat;
    var armedCheck : Nat; // the check run before which it was last armed: it takes part from the next run on
    var used : Nat;
    var fees : Nat;
    var returned : Nat; // input its executions used, fees taken, and what went back to `from`
    var trailStart : ?Int; // trailing: the value it joined at when armed (null: it joins at the pool's first check with an average)
  };
  /// An execution row: what it took from its order (gross), its swap input (x), the fee reserve, and the fee rate.
  type StandingRow = {
    order : Nat;
    gross : Nat;
    x : Nat;
    reserve : Nat;
    bps : Nat;
    minOut : Nat;
    fire : Fire;
    var settled : Bool;
    var used : Nat;
    var fee : Nat;
    var kept : Nat; // when settled: input used, fee taken, and what went back into the order
  };
  /// Per pool: level orders by direction (up: the average rising to a level; down: falling, kept negated), the
  /// trailing groups by direction, trailing orders waiting for the pool's first average, and the last check.
  type PoolStanding = {
    up : SO.Level;
    down : SO.Level;
    trUp : SO.Trail;
    trDown : SO.Trail;
    var pendUp : SO.Heap;
    var pendDown : SO.Heap; // trailing orders armed while the pool had no average: they join at its first check with one
    var count : Nat;
    var lastCheck : Nat64;
    var lastAvg : ?Int;
    var checks : Nat;
    var dirty : Bool;
  };
  type TimeKey = (Nat64, Nat);
  func timeCompare(a : TimeKey, b : TimeKey) : { #less; #equal; #greater } {
    switch (Nat64.compare(a.0, b.0)) {
      case (#equal) Nat.compare(a.1, b.1);
      case o o;
    };
  };

  let standings = Map.empty<Nat, Standing>();
  let standingByOwner = Map.empty<Principal, List.List<Nat>>(); // every order of an owner, in placement order
  let standingOpen = Map.empty<Principal, Nat>(); // open orders per owner
  let poolStanding = Map.empty<Nat, PoolStanding>();
  let standingPools = Map.empty<Nat, ()>(); // pools with open orders
  let timeIx = Map.empty<TimeKey, ()>(); // DCA and scheduled orders by their next time
  let expiryIx = Map.empty<TimeKey, ()>();
  let firedQ = Map.empty<Nat, Nat>(); // fired orders in fire order: sequence -> order
  var firedSeq : Nat = 0;
  let standingRows = Map.empty<Nat, StandingRow>();
  /// Each pool's observations, seeded for every pool at the upgrade that adds them.
  let rings : Map.Map<Nat, SO.Ring> = do {
    let m = Map.empty<Nat, SO.Ring>();
    let s = Nat64.toNat(Nat64.fromIntWrap(Time.now()) / 1_000_000_000);
    for (id in Map.keys(pools)) Map.add(m, Nat.compare, id, SO.newRing(s));
    m;
  };
  var standingSet : S.Standing = S.standingDefaults();
  var pendingStanding : ?S.Standing = null;
  var meterStandingCheck : Nat64 = 0;
  var meterStandingCheckMax : Nat64 = 0;
  var meterStandingExecMax : Nat64 = 0;
  let EXEC_WAVE = 100; // executions in flight at once
  var sendsRefused = 0; // execution messages the IC refused to send; each order stayed fired for the next check
  var lastRefusal = "";
  var standingLast : { pools : Nat; fired : Nat; popped : Nat; expired : Nat } = {
    pools = 0;
    fired = 0;
    popped = 0;
    expired = 0;
  };
  var standingChecks : Nat = 0;
  /// The last fires, by fire sequence: the order fired (at most FIRE_LOG kept).
  let fireLog = Map.empty<Nat, Nat>();
  /// One check run: when, the pools checked, orders fired, trailing groups popped, level orders re-armed, orders
  /// expired, and its instructions (read at the end of the check).
  public type StandingRun = {
    at : Nat64;
    pools : Nat;
    fired : Nat;
    popped : Nat;
    rearmed : Nat;
    expired : Nat;
    instructions : Nat64;
  };
  /// The last check runs, by run number (at most RUN_LOG kept).
  let runLog = Map.empty<Nat, StandingRun>();
  /// The last pool checks, by sequence: (run, pool, average tick), at most POOL_CHECK_LOG kept.
  let poolCheckLog = Map.empty<Nat, (Nat, Nat, ?Int)>();
  var poolCheckSeq = 0;
  transient var standingBusy = false;
  /// The last standing check stopped at its instruction budget with work left.
  transient var standingMore = false;
  transient var forceRound = false;
  transient let execStarted = Set.empty<Nat>();
  transient let execSent = Set.empty<Nat>();

  let FIRES_KEPT = 64;
  let FIRE_LOG = 100_000;
  let RUN_LOG = 100_000;
  let BACKLOG_COUNT = 100_000;
  let POOL_CHECK_LOG = 200_000;
  /// A placement is journaled as a row of kind #exit with this `what` and the order id as `position`, as the exchange's
  /// other bookkeeping rows are (the persistent Row type keeps its kinds); a return of what is left, with the other.
  let STANDING_PLACE = "standing order";
  let STANDING_RETURN = "standing order return";
  let EXPIRIES_PER_CHECK = 500;

  func sec(t : Nat64) : Int { Nat64.toNat(t / 1_000_000_000) };
  func ringOf(pid : Nat) : SO.Ring {
    switch (Map.get(rings, Nat.compare, pid)) {
      case (?r) r;
      case null { let r = SO.newRing(sec(now())); Map.add(rings, Nat.compare, pid, r); r };
    };
  };
  /// Before a pool's price changes: the observation, and the pool marked for a check.
  func noteMove(p : P.Pool) {
    SO.observe(ringOf(p.id), sec(now()), p.tick);
    switch (Map.get(poolStanding, Nat.compare, p.id)) {
      case (?ps) ps.dirty := true;
      case null {}
    };
  };
  func avgOver(pid : Nat, w : Nat) : ?Int {
    let ?rec = Map.get(pools, Nat.compare, pid) else return null;
    let ?r = Map.get(rings, Nat.compare, pid) else return null;
    SO.average(r, sec(now()), w, rec.pool.tick);
  };
  func avgOf(pid : Nat) : ?Int { avgOver(pid, standingSet.standingAvgWindowSec) };

  // ── Opening a pool: dollar prices, the fee, the least value ──────────────────────────
  //
  // A dollar price is millionths of a dollar per base unit of a token, as a fraction num / den (S.PoolOpen says
  // where each comes from). Feed and MENES/ICP prices are read from other canisters only on a pool opening, and only
  // when older than priceMaxAgeSec: the exchange spends nothing on them while nobody opens a pool.

  public type UsdPrice = { num : Nat; den : Nat };
  type XrcAsset = { symbol : Text; class_ : { #Cryptocurrency; #FiatCurrency } };
  type XrcError = {
    #AnonymousPrincipalNotAllowed;
    #Pending;
    #CryptoBaseAssetNotFound;
    #CryptoQuoteAssetNotFound;
    #StablecoinRateNotFound;
    #StablecoinRateTooFewRates;
    #StablecoinRateZeroRate;
    #ForexInvalidTimestamp;
    #ForexBaseAssetNotFound;
    #ForexQuoteAssetNotFound;
    #ForexAssetsNotFound;
    #RateLimited;
    #NotEnoughCycles;
    #FailedToAcceptCycles;
    #InconsistentRatesReceived;
    #Other : { code : Nat32; description : Text };
  };
  type Xrc = actor {
    get_exchange_rate : shared { base_asset : XrcAsset; quote_asset : XrcAsset; timestamp : ?Nat64 } -> async {
      #Ok : { timestamp : Nat64; rate : Nat64; metadata : { decimals : Nat32 } };
      #Err : XrcError;
    };
  };
  type MenesIcpPool = actor {
    getPoolInfo : shared query () -> async { icpReserve : Nat; menesReserve : Nat; paused : Bool };
  };
  /// The cycles a call to the exchange rate canister carries; what it does not use comes back.
  transient let XRC_CYCLES : Nat = 1_000_000_000;
  /// The last feed rates read, per token, with when they were read; and the MENES/ICP pool's reserves (ICP, fee
  /// token). Not kept across an upgrade: the first opening after one reads them again.
  transient let feedRates = Map.empty<Principal, (UsdPrice, Nat64)>();
  transient var menesIcp : ?(Nat, Nat, Nat64) = null;
  transient var pricesReadAt : Nat64 = 0;
  /// When the prices may be read again: priceMaxAgeSec after a reading that answered in full; after one that missed
  /// (a feed or the MENES/ICP pool did not answer), PRICES_RETRY_SEC, doubling with each further miss up to
  /// priceMaxAgeSec. An opening refused on an old price can go ahead soon after the feed answers again, and a feed that
  /// stays down is read no more often than a healthy one.
  transient var pricesNextAt : Nat64 = 0;
  transient var pricesRetrySec : Nat = 60;
  transient let PRICES_RETRY_SEC : Nat = 60;
  transient var pricesReading = false;

  func isDollar(t : Principal) : Bool { Array.find<Principal>(poolOpenSet.dollarCoins, func(d) { d == t }) != null };
  func decOf(t : Principal) : ?Nat { switch (Map.get(tokens, Principal.compare, t)) {
    case (?i) ?Nat8.toNat(i.decimals);
    case null null;
  } };

  /// Reads the feed rates and the MENES/ICP pool again when they are older than priceMaxAgeSec: every call started at
  /// once, each answer kept on its own (a failed one keeps the last value). One reading at a time.
  func readPrices() : async* () {
    let ps = poolOpenSet;
    if (pricesReading or now() < pricesNextAt) return;
    pricesReading := true;
    pricesReadAt := now();
    var missed = false;
    let usd : XrcAsset = { symbol = "USD"; class_ = #FiatCurrency };
    let calls = List.empty<(Principal, async { #Ok : { timestamp : Nat64; rate : Nat64; metadata : { decimals : Nat32 } }; #Err : XrcError })>();
    var pool : ?(async { icpReserve : Nat; menesReserve : Nat; paused : Bool }) = null;
    try {
      switch (ps.xrc) {
        case (?x) {
          let xrc : Xrc = actor (Principal.toText(x));
          for (f in ps.feedAssets.values()) {
            // the cycles floor: no feed read takes the balance under it
            if (Cycles.balance() >= cyclesReserve + XRC_CYCLES) {
              List.add(calls, (f.token, (with cycles = XRC_CYCLES; timeout = timeoutSec()) xrc.get_exchange_rate({ base_asset = { symbol = f.symbol; class_ = #Cryptocurrency }; quote_asset = usd; timestamp = null })));
            } else missed := true;
          };
        };
        case null {};
      };
      switch (ps.menesIcpPool) {
        case (?m) { let mp : MenesIcpPool = actor (Principal.toText(m)); pool := ?((with timeout = timeoutSec()) mp.getPoolInfo()) };
        case null {};
      };
    } catch (_) { missed := true };
    for ((tok, call) in List.values(calls)) {
      try {
        switch (await call) {
          case (#Ok r) {
            switch (decOf(tok)) {
              case (?d) { if (r.rate > 0) Map.add(feedRates, Principal.compare, tok, ({ num = Nat64.toNat(r.rate) * S.USD; den = 10 ** Nat32.toNat(r.metadata.decimals) * 10 ** d }, now())) else missed := true };
              case null { missed := true };
            };
          };
          case (#Err _) { missed := true };
        };
      } catch (_) { missed := true };
    };
    switch pool {
      case (?call) {
        try {
          let i = await call;
          menesIcp := if (i.paused or i.icpReserve == 0 or i.menesReserve == 0) null else ?(i.icpReserve, i.menesReserve, now());
        } catch (_) { missed := true };
      };
      case null {};
    };
    let maxAge = poolOpenSet.priceMaxAgeSec;
    let wait = if missed { let w = Nat.min(pricesRetrySec, maxAge); pricesRetrySec := Nat.min(pricesRetrySec * 2, maxAge); w } else {
      pricesRetrySec := PRICES_RETRY_SEC;
      maxAge;
    };
    pricesNextAt := now() + Nat64.fromNat(wait * 1_000_000_000);
    pricesReading := false;
  };

  /// The deepest of the exchange's own pools between t and a priced token u (price pu) whose u side holds at least
  /// poolFeeMinDepthUsd and whose observations cover poolFeeWindowSec: t's price through it, and that depth.
  func priceVia(t : Principal, u : Principal, pu : UsdPrice) : ?(UsdPrice, Nat) {
    let ps = poolOpenSet;
    var best : ?(UsdPrice, Nat) = null;
    for (pid in pairPools(t, u).values()) {
      switch (Map.get(pools, Nat.compare, pid)) {
        case (?rec) {
          let resU = if (rec.token0 == u) rec.pool.reserve0 else rec.pool.reserve1;
          let depth = resU * pu.num / pu.den;
          let deeper = switch best {
            case (?(_, d)) depth > d;
            case null true;
          };
          if (poolStopped(pid) == null and depth >= ps.poolFeeMinDepthUsd and deeper) {
            switch (avgOver(pid, ps.poolFeeWindowSec)) {
              case (?tick) {
                let sp = TM.sqrtAt(tick);
                let q = sp * sp; // token1 per token0, times 2^192
                let r = if (t == rec.token0) { { num = q; den = 2 ** 192 } } else { { num = 2 ** 192; den = q } };
                best := ?({ num = r.num * pu.num; den = r.den * pu.den }, depth);
              };
              case null {};
            };
          };
        };
        case null {};
      };
    };
    best;
  };

  /// A base token's price: a dollar coin, a feed asset (its last rate read), or the fee token on the MENES/ICP pool
  /// (ICP per fee token times ICP's rate; counted only when the pool's ICP side holds poolFeeMinDepthUsd). With
  /// `fresh`, only a reading within priceMaxAgeSec counts (a dollar coin is always fresh; the fee token needs both its
  /// MENES/ICP pool reading and the ICP rate fresh).
  func baseWith(t : Principal, fresh : Bool) : ?UsdPrice {
    let ps = poolOpenSet;
    func young(at : Nat64) : Bool { not fresh or now() <= at + Nat64.fromNat(ps.priceMaxAgeSec * 1_000_000_000) };
    if (isDollar(t)) {
      let ?d = decOf(t) else return null;
      return ?{ num = S.USD; den = 10 ** d };
    };
    switch (Map.get(feedRates, Principal.compare, t)) {
      case (?(p, at)) return if (young(at)) ?p else null;
      case null {};
    };
    if (?t == ps.poolFeeToken) {
      let icp = switch (Array.find<S.FeedAsset>(ps.feedAssets, func(f) { f.symbol == "ICP" })) {
        case (?f) Map.get(feedRates, Principal.compare, f.token);
        case null null;
      };
      switch (menesIcp, icp) {
        case (?(icpRes, mRes, mAt), ?(pIcp, iAt)) {
          if (young(mAt) and young(iAt) and icpRes * pIcp.num / pIcp.den >= ps.poolFeeMinDepthUsd) return ?{ num = icpRes * pIcp.num; den = mRes * pIcp.den };
        };
        case _ {};
      };
    };
    null;
  };

  /// A token's market price for opening a pool: as usdPrice, on fresh base prices only. Null: none read recently.
  func marketPrice(t : Principal) : ?UsdPrice { usdWith(t, true) };

  /// Whether a token has a market price by the exchange's settings (a dollar coin, a feed asset, the fee token with its
  /// MENES/ICP pool) or by a counting pool now: such a token never lets an opener name a pool's price.
  func hasMarket(t : Principal) : Bool {
    let ps = poolOpenSet;
    isDollar(t) or Array.find<S.FeedAsset>(ps.feedAssets, func(f) { f.token == t }) != null
      or (?t == ps.poolFeeToken and ps.menesIcpPool != null) or usdPrice(t) != null;
  };

  /// The opening price of a new pool of t0 and t1 (sorted): #market when both have a market price, from their prices
  /// read now; #own when a coin of them has none (the opener's price stands); #err when a market price was not read
  /// within priceMaxAgeSec: the pool does not open on an old price, nor on the opener's.
  func openAtMarket(t0 : Principal, t1 : Principal) : { #own; #market : Nat; #err : Text } {
    if (not hasMarket(t0) or not hasMarket(t1)) return #own;
    func sym(t : Principal) : Text { switch (Map.get(tokens, Principal.compare, t)) {
      case (?i) i.symbol;
      case null Principal.toText(t);
    } };
    let stale = "could not be read just now; try again in a few minutes";
    let ?m0 = marketPrice(t0) else return #err("the market price of " # sym(t0) # " " # stale);
    let ?m1 = marketPrice(t1) else return #err("the market price of " # sym(t1) # " " # stale);
    if (m0.num == 0 or m1.num == 0 or m0.den == 0 or m1.den == 0) return #err("a market price of this pair is zero");
    // token1 per token0, in their smallest units: (m0.num / m0.den) / (m1.num / m1.den)
    let sp = C.sqrtPriceX96(m0.den * m1.num, m0.num * m1.den);
    if (TM.getTickAtSqrtRatio(sp) == null) return #err("the market price of this pair is outside the prices a pool can hold");
    #market sp;
  };

  /// A token's dollar price: its base price, or else its deepest counting pool on the exchange against a token with
  /// a base price. Null: the token has no price.
  func usdPrice(t : Principal) : ?UsdPrice { usdWith(t, false) };

  func usdWith(t : Principal, fresh : Bool) : ?UsdPrice {
    switch (baseWith(t, fresh)) {
      case (?p) return ?p;
      case null {};
    };
    let ps = poolOpenSet;
    let bases = List.empty<Principal>();
    for (d in ps.dollarCoins.values()) List.add(bases, d);
    for (f in ps.feedAssets.values()) List.add(bases, f.token);
    switch (ps.poolFeeToken) {
      case (?f) List.add(bases, f);
      case null {};
    };
    var best : ?(UsdPrice, Nat) = null;
    for (u in List.values(bases)) {
      if (u != t) {
        switch (baseWith(u, fresh)) {
          case (?pu) {
            switch (priceVia(t, u, pu), best) {
              case (?(p, d), ?(_, bd)) { if (d > bd) best := ?(p, d) };
              case (?x, null) best := ?x;
              case _ {};
            };
          };
          case null {};
        };
      };
    };
    switch best {
      case (?(p, _)) ?p;
      case null null;
    };
  };

  func usdOf(p : UsdPrice, amount : Nat) : Nat { amount * p.num / p.den };

  public type PoolFeeQuote = { token : Principal; amount : Nat; usd : Nat; source : { #price; #fallback } };

  /// The fee for opening a pool now: #none when there is none (no fee token, or a fee of $0).
  func poolFeeQuote() : { #none; #fee : PoolFeeQuote; #err : Text } {
    let ps = poolOpenSet;
    let ?f = ps.poolFeeToken else return #none;
    if (ps.poolOpenFeeUsd == 0) return #none;
    if (not Map.containsKey(tokens, Principal.compare, f)) return #err("the pool fee token is not listed");
    func clamp(x : Nat) : Nat { Nat.min(ps.poolFeeMenesMax, Nat.max(ps.poolFeeMenesMin, x)) };
    switch (usdPrice(f)) {
      case (?p) {
        if (p.num == 0) return #fee({ token = f; amount = clamp(ps.poolFeeMenesFallback); usd = ps.poolOpenFeeUsd; source = #fallback });
        // rounded up: the fee is never worth less than poolOpenFeeUsd at the price, within the bounds
        #fee({ token = f; amount = clamp((ps.poolOpenFeeUsd * p.den + p.num - 1) / p.num); usd = ps.poolOpenFeeUsd; source = #price });
      };
      case null #fee({ token = f; amount = clamp(ps.poolFeeMenesFallback); usd = ps.poolOpenFeeUsd; source = #fallback });
    };
  };

  /// What a new pool's first deposit (n0, n1 at its opening price sqrtP) is worth, in millionths of a dollar: both sides
  /// at their prices when both are priced; when one is, the priced side plus the other side at the opening price, but
  /// never more than the priced side again (the opening price is the opener's own, so it can never make the deposit
  /// worth more than twice its priced side). Null when neither side is priced.
  func openValue(t0 : Principal, t1 : Principal, sqrtP : Nat, n0 : Nat, n1 : Nat) : ?Nat {
    let q = sqrtP * sqrtP;
    switch (usdPrice(t0), usdPrice(t1)) {
      case (?a, ?b) ?(usdOf(a, n0) + usdOf(b, n1));
      case (?a, null) {
        let v0 = usdOf(a, n0);
        let v1 = if (q == 0) 0 else usdOf(a, n1 * 2 ** 192 / q);
        ?(v0 + Nat.min(v0, v1));
      };
      case (null, ?b) {
        let v1 = usdOf(b, n1);
        let v0 = usdOf(b, n0 * q / 2 ** 192);
        ?(v1 + Nat.min(v1, v0));
      };
      case (null, null) null;
    };
  };

  func dollarsText(v : Nat) : Text {
    let c = (v + 5_000) / 10_000; // cents, rounded
    Nat.toText(c / 100) # "." # (if (c % 100 < 10) "0" else "") # Nat.toText(c % 100);
  };

  /// The least-value check of a new pool's first position (liquidity liq on [lower, upper] of pool p): null when it
  /// holds poolOpenMinUsd, when there is no minimum, or when neither coin has a price (a pool of two unpriced coins
  /// opens without it).
  func openMinRefusal(p : P.Pool, t0 : Principal, t1 : Principal, lower : Int, upper : Int, liq : Nat) : ?Text {
    let min = poolOpenSet.poolOpenMinUsd;
    if (min == 0) return null;
    let ?sl = TM.getSqrtRatioAtTick(lower) else return ?"bad lower tick";
    let ?su = TM.getSqrtRatioAtTick(upper) else return ?"bad upper tick";
    let (n0, n1) = amountsFor(p, lower, upper, sl, su, liq);
    switch (openValue(t0, t1, p.sqrtPriceX96, n0, n1)) {
      case (?v) { if (v < min) ?("a new pool needs at least $" # dollarsText(min) # " in it; this deposit counts $" # dollarsText(v)) else null };
      case null null;
    };
  };

  /// A pool too thin for routes through other pools: its priced sides hold less than routeMinUsd (one priced side
  /// counts twice). A pool with no priced side is never judged thin. `memo` keeps each token's price for one search.
  func thinPool(id : Nat, memo : Map.Map<Principal, ?UsdPrice>) : Bool {
    let min = poolOpenSet.routeMinUsd;
    if (min == 0) return false;
    let ?rec = Map.get(pools, Nat.compare, id) else return false;
    func price(t : Principal) : ?UsdPrice {
      switch (Map.get(memo, Principal.compare, t)) {
        case (?v) v;
        case null { let v = usdPrice(t); Map.add(memo, Principal.compare, t, v); v };
      };
    };
    let v = switch (price(rec.token0), price(rec.token1)) {
      case (?a, ?b) usdOf(a, rec.pool.reserve0) + usdOf(b, rec.pool.reserve1);
      case (?a, null) 2 * usdOf(a, rec.pool.reserve0);
      case (null, ?b) 2 * usdOf(b, rec.pool.reserve1);
      case (null, null) return false;
    };
    v < min;
  };

  func psOf(pid : Nat) : PoolStanding {
    switch (Map.get(poolStanding, Nat.compare, pid)) {
      case (?ps) ps;
      case null {
        let ps : PoolStanding = {
          up = SO.newLevel();
          down = SO.newLevel();
          trUp = SO.newTrail();
          trDown = SO.newTrail();
          var pendUp = #leaf;
          var pendDown = #leaf;
          var count = 0;
          var lastCheck = 0;
          var lastAvg = null;
          var checks = 0;
          var dirty = true;
        };
        Map.add(poolStanding, Nat.compare, pid, ps);
        ps;
      };
    };
  };

  func isOpen(o : Standing) : Bool { switch (o.state) {
    case (#ended _) false;
    case _ true;
  } };
  func isTimeKind(o : Standing) : Bool { switch (o.kind) {
    case (#dca _ or #at _) true;
    case _ false;
  } };
  func openOf(p : Principal) : Nat { switch (Map.get(standingOpen, Principal.compare, p)) {
    case (?n) n;
    case null 0;
  } };

  func levelKey(o : Standing) : SO.Key { (if (o.above) o.level else -o.level, o.id) };
  func unlevel(o : Standing) {
    switch (Map.get(poolStanding, Nat.compare, o.pool)) {
      case (?ps) {
        let l = if (o.above) ps.up else ps.down;
        Map.remove(l.fire, SO.keyCompare, levelKey(o));
        Map.remove(l.rearm, SO.keyCompare, levelKey(o));
      };
      case null {};
    };
  };
  func untime(o : Standing) { if (o.timed) { Map.remove(timeIx, timeCompare, (o.nextAt, o.id)); o.timed := false } };
  func timeAt(o : Standing, t : Nat64) {
    untime(o);
    o.nextAt := t;
    Map.add(timeIx, timeCompare, (t, o.id), ());
    o.timed := true;
  };

  /// Ends an open order: it leaves every index and every count. Trailing orders leave their heap lazily.
  func closeOrder(o : Standing, why : Text) {
    if (not isOpen(o)) return;
    o.state := #ended(why);
    Map.add(standingOpen, Principal.compare, o.owner, openOf(o.owner) - 1 : Nat);
    if (openOf(o.owner) == 0) Map.remove(standingOpen, Principal.compare, o.owner);
    let ps = psOf(o.pool);
    ps.count -= 1;
    if (ps.count == 0) Map.remove(standingPools, Nat.compare, o.pool);
    Map.remove(expiryIx, timeCompare, (o.expires, o.id));
    untime(o);
    unlevel(o);
    if (Map.get(firedQ, Nat.compare, o.seq) == ?o.id) Map.remove(firedQ, Nat.compare, o.seq);
  };

  /// What is left of an order goes back to the account it was pulled from, through a row of its own.
  func returnLeft(o : Standing, why : Text) : ?Row {
    if (o.left == 0) return null;
    let r = newRow(o.owner, #exit({ position = o.id; what = STANDING_RETURN }));
    subFrom(escrow, o.tokenIn, o.left);
    addLeg(r, o.tokenIn, o.owner, o.from, o.left, "standing order " # why);
    o.returned += o.left;
    r.result := "standing order " # Nat.toText(o.id) # " " # why # ": " # Nat.toText(o.left) # " returned";
    r.stage := #committed;
    o.left := 0;
    o.rows := Array.concat<Nat>(o.rows, [r.id]); // the order's view lists the row that returned what was left
    ?r;
  };

  /// A trailing order joins its direction's groups when armed (placement or a #keep return), at the average read now:
  /// its highest value since placement starts there. With no average yet it waits in the pool's
  /// pending heap, which joins as one merge at the first check that has an average.
  func trailJoin(o : Standing, ps : PoolStanding) {
    switch (avgOf(o.pool)) {
      case (?avg) {
        let v = if (o.z) avg else -avg;
        o.trailStart := ?v;
        SO.join(if (o.z) ps.trUp else ps.trDown, v, o.d, o.id);
      };
      case null {
        o.trailStart := null;
        if (o.z) ps.pendUp := SO.push(ps.pendUp, o.d, o.id) else ps.pendDown := SO.push(ps.pendDown, o.d, o.id);
      };
    };
  };

  /// Puts an active order in its index: by level, in its trailing groups, or by time.
  func index(o : Standing) {
    let ps = psOf(o.pool);
    switch (o.kind) {
      case (#limit _ or #stop _) Map.add((if (o.above) ps.up else ps.down).fire, SO.keyCompare, levelKey(o), ());
      case (#trailing _) trailJoin(o, ps);
      case (#dca _ or #at _) timeAt(o, o.nextAt);
    };
  };

  /// After a return with #keep: the order waits for its next trigger. A level order is armed
  /// again once the average is back across its level; a trailing order starts again from the current average;
  /// a DCA slice that came back is tried again at its next time; a scheduled swap after standingMinIntervalSec.
  /// A DCA order runs its slices while earlier ones are still in a round, so it may have moved on when one comes
  /// back: if its next slice has fired and waits in the fired queue it keeps that turn (that execution schedules
  /// the slice after it), and if it was stopped it stays stopped. Either way the slice that came back counts as not
  /// done.
  func rearm(o : Standing) {
    o.armedCheck := standingChecks;
    switch (o.kind, o.state) {
      case (#dca _, #fired or #stopped _) { if (o.slicesDone > 0) o.slicesDone -= 1; return };
      case _ {};
    };
    o.state := #active;
    let ps = psOf(o.pool);
    switch (o.kind) {
      case (#limit _ or #stop _) Map.add((if (o.above) ps.up else ps.down).rearm, SO.keyCompare, levelKey(o), ());
      case (#trailing _) trailJoin(o, ps);
      case (#dca d) {
        if (o.slicesDone > 0) o.slicesDone -= 1;
        if (not o.timed and (switch (Map.get(dcaDraws, Nat.compare, o.id)) {
          case null true;
          case _ false;
        })) drawLater(o, now() + Nat64.fromNat(d.intervalSec * 1_000_000_000));
      };
      case (#at _) timeAt(o, now() + Nat64.fromNat(standingSet.standingMinIntervalSec * 1_000_000_000));
    };
  };

  /// The fee on what an execution used goes to the DAO book: reserve × (x − returned) / x, rounded in the book's
  /// favour. Returns the rest of the reserve, which stays in escrow.
  func settleFee(sr : StandingRow, token : Principal, returned : Nat) : Nat {
    let back = if (sr.x == 0) sr.reserve else (sr.reserve * Nat.min(returned, sr.x)) / sr.x;
    let fee = sr.reserve - back : Nat;
    if (fee > 0) { subFrom(escrow, token, fee); addTo(daoBook, token, fee) };
    sr.used := sr.x - Nat.min(returned, sr.x) : Nat;
    sr.fee := fee;
    back;
  };

  type Back = { #none; #kept; #out : Nat };
  /// Input an execution row returns (`left`, still in escrow): for a standing row, the fee is settled and the rest
  /// goes back to the order (#keep, the order waits for its next trigger) or out with the order's whole rest
  /// (#refund, the order ends). #none for every other row.
  func standingBack(r : Row, q : SwapReq, left : Nat, why : Text) : Back {
    let ?sr = Map.get(standingRows, Nat.compare, r.id) else return #none;
    if (sr.settled) return #none;
    sr.settled := true;
    let back = settleFee(sr, q.tokenIn, left);
    let ?o = Map.get(standings, Nat.compare, sr.order) else return #out(back);
    o.used += sr.used;
    o.fees += sr.fee;
    if (isOpen(o) and o.onMiss == #keep) {
      o.left += left + back;
      sr.kept := left + back;
      rearm(o);
      return #kept;
    };
    let extra = back + (if (isOpen(o)) o.left else 0);
    if (isOpen(o)) { o.left := 0; closeOrder(o, "returned: " # why) };
    o.returned += left + extra;
    #out(extra);
  };

  /// An execution row whose input was used, all but `unfilled` (already paid back by its leg): the fee is settled
  /// and the order moves on.
  func standingFilled(r : Row, unfilled : Nat) {
    let ?sr = Map.get(standingRows, Nat.compare, r.id) else return;
    if (sr.settled) return;
    sr.settled := true;
    let ?o = Map.get(standings, Nat.compare, sr.order) else return;
    let back = settleFee(sr, o.tokenIn, unfilled);
    o.used += sr.used;
    o.fees += sr.fee;
    o.returned += unfilled;
    if (isOpen(o)) {
      o.left += back;
      sr.kept := back;
      let finished = switch (o.kind) {
        case (#dca d) o.slicesDone >= d.slices or o.left == 0;
        case _ true;
      };
      if (finished) { ignore returnLeft(o, "finished"); closeOrder(o, "executed") };
    } else if (back > 0) {
      let rr = newRow(o.owner, #exit({ position = o.id; what = STANDING_RETURN }));
      subFrom(escrow, o.tokenIn, back);
      addLeg(rr, o.tokenIn, o.owner, o.from, back, "standing order fee reserve returned");
      o.returned += back;
      rr.stage := #committed;
    };
  };

  func unfilledIn(r : Row, token : Principal) : Nat {
    var u = 0;
    for (lid in r.legs.values()) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) { if (g.token == token and g.why == "unfilled part") u += g.amount };
        case null {};
      };
    };
    u;
  };

  /// Where an execution row returns money: the account its order was pulled from.
  func standingFrom(row : Nat) : ?Account {
    switch (Map.get(standingRows, Nat.compare, row)) {
      case (?sr) { switch (Map.get(standings, Nat.compare, sr.order)) {
        case (?o) ?o.from;
        case null null;
      } };
      case null null;
    };
  };

  /// The placement row committed: its pulled input is the order's escrow from now on.
  func commitStanding(r : Row, id : Nat, refundAll : Text -> ()) {
    let ?o = Map.get(standings, Nat.compare, id) else return refundAll("no standing order");
    if (o.state != #pulling) { r.stage := #committed; return }; // a return row
    func refuse(why : Text) { refundAll(why); o.left := 0; closeOrder(o, "refused: " # why) };
    if (paused) return refuse("trading paused");
    let ?rec = Map.get(pools, Nat.compare, o.pool) else return refuse("no pool");
    switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) {
      case (null, null) {};
      case (?e, _) return refuse(e);
      case (_, ?e) return refuse(e);
    };
    switch (poolStopped(o.pool)) {
      case (?e) return refuse(e);
      case null {}
    };
    if (now() >= o.expires) return refuse("expired before it was placed");
    o.state := #active;
    o.armedCheck := standingChecks;
    index(o);
    r.stage := #committed;
    r.result := "standing order " # Nat.toText(id) # " placed";
  };

  /// The placement row was refused because its payment did not arrive.
  func standingRefused(r : Row) {
    switch (r.kind) {
      case (#exit { position; what }) {
        if (what == STANDING_PLACE) {
          switch (Map.get(standings, Nat.compare, position)) {
            case (?o) { if (o.state == #pulling) { o.left := 0; closeOrder(o, "refused: payment did not arrive") } };
            case null {};
          };
        };
      };
      case _ {};
    };
  };

  public type PlaceArgs = {
    pool : Nat;
    tokenIn : Principal;
    amount : Nat;
    kind : StandingKind;
    onMiss : OnMiss;
    lifeSec : ?Nat;
    to : ?Account;
    fromSubaccount : ?Blob;
  };

  /// The kind's trigger, checked: (level, above, trail ticks, first time).
  func planKind(k : StandingKind, z : Bool, amount : Nat, expires : Nat64) : {
    #ok : (Int, Bool, Int, Nat64);
    #err : Text;
  } {
    let maxBps = 5_000;
    switch k {
      case (#limit { price }) {
        if (not B.sqrtPrice(price)) return #err(B.PRICE_MSG);
        let t = if (z) SO.tickUp(price) else SO.tickDown(price);
        switch t {
          case (?t) #ok((t, z, 0, 0));
          case null #err(B.PRICE_MSG);
        };
      };
      case (#stop { price; slipBps }) {
        if (not B.sqrtPrice(price)) return #err(B.PRICE_MSG);
        if (slipBps > maxBps) return #err("slipBps 0..5000");
        let t = if (z) SO.tickDown(price) else SO.tickUp(price);
        switch t {
          case (?t) #ok((t, not z, 0, 0));
          case null #err(B.PRICE_MSG);
        };
      };
      case (#trailing { trailBps; slipBps }) {
        if (trailBps < 10 or trailBps > maxBps) return #err("trailBps 10..5000");
        if (slipBps > maxBps) return #err("slipBps 0..5000");
        #ok((0, false, SO.trailTicks(trailBps), 0));
      };
      case (#dca { slices; intervalSec; maxDeviationBps }) {
        if (slices < 2 or slices > 1_000) return #err("slices 2..1000");
        if (intervalSec < standingSet.standingMinIntervalSec or intervalSec > standingSet.standingMaxLifeSec) return #err("intervalSec " # Nat.toText(standingSet.standingMinIntervalSec) # ".." # Nat.toText(standingSet.standingMaxLifeSec));
        if (maxDeviationBps > maxBps) return #err("maxDeviationBps 0..5000");
        if (amount < slices) return #err("amount below one unit a slice");
        let last = now() + Nat64.fromNat((slices - 1 : Nat) * intervalSec * 1_000_000_000);
        if (last >= expires) return #err("the order expires before its last slice");
        #ok((0, false, 0, now()));
      };
      case (#at { time; maxDeviationBps }) {
        if (maxDeviationBps > maxBps) return #err("maxDeviationBps 0..5000");
        if (time <= now() or time >= expires) return #err("time must be after now and before the order expires");
        #ok((0, false, 0, time));
      };
    };
  };

  public type StandingView = {
    id : Nat;
    owner : Principal;
    from : Account;
    to : Account;
    pool : Nat;
    tokenIn : Principal;
    tokenOut : Principal;
    kind : StandingKind;
    onMiss : OnMiss;
    total : Nat;
    left : Nat;
    state : Text;
    created : Nat64;
    expires : Nat64;
    level : Int;
    above : Bool;
    trailTicks : Int;
    nextAt : ?Nat64;
    slicesDone : Nat;
    placeRow : Nat;
    /// the order's fill rows, then the row that returned what was left (on cancel, expiry, finish or a fill
    /// below the fee), so every payout of the order has its row here
    rows : [Nat];
    fires : [Fire];
    firings : Nat;
    armedCheck : Nat;
    used : Nat;
    fees : Nat;
    returned : Nat;
    trailStart : ?Int;
  };
  func standingStateText(s : StandingState) : Text {
    switch s {
      case (#pulling) "pulling";
      case (#active) "active";
      case (#fired) "fired";
      case (#executing r) "executing in row " # Nat.toText(r);
      case (#stopped w) "stopped: " # w;
      case (#ended w) "ended: " # w;
    };
  };
  func standingView(o : Standing) : StandingView {
    {
      id = o.id;
      owner = o.owner;
      from = o.from;
      to = o.to;
      pool = o.pool;
      tokenIn = o.tokenIn;
      tokenOut = o.tokenOut;
      kind = o.kind;
      onMiss = o.onMiss;
      total = o.total;
      left = o.left;
      state = standingStateText(o.state);
      created = o.created;
      expires = o.expires;
      level = o.level;
      above = o.above;
      trailTicks = o.d;
      nextAt = if (o.timed and not Set.contains(dcaHidden, Nat.compare, o.id)) ?o.nextAt else null;
      slicesDone = o.slicesDone;
      placeRow = o.placeRow;
      rows = o.rows;
      fires = o.fires;
      firings = o.firings;
      armedCheck = o.armedCheck;
      used = o.used;
      fees = o.fees;
      returned = o.returned;
      trailStart = o.trailStart;
    };
  };
  func standingViewBytes(v : StandingView) : Nat { 660 + 12 * v.rows.size() + 40 * v.fires.size() + textBytes(v.state) };

  /// Places a standing order: its whole input is pulled now, through the journal, and held until it executes, is
  /// cancelled or expires.
  public shared ({ caller }) func placeStanding(a : PlaceArgs) : async { #ok : StandingView; #err : Text } {
    switch (B.first([(B.amount(a.amount), B.AMOUNT_MSG), (B.id(a.pool), B.ID_MSG)])) {
      case (?e) return #err(RC.coded(e));
      case null {};
    };
    if (not subOk(a.fromSubaccount) or not acctOk(a.to)) return #err(RC.coded(SUB_MSG));
    if (paused) return #err(RC.coded("trading paused"));
    if (lowCycles()) return #err(RC.lowCycles(ENTRY_CYCLES_MSG));
    if (a.amount == 0) return #err(RC.coded("amount is zero"));
    let ?rec = Map.get(pools, Nat.compare, a.pool) else return #err(RC.coded("no pool"));
    let z = if (a.tokenIn == rec.token0) true else if (a.tokenIn == rec.token1) false else return #err(RC.coded("tokenIn is not in this pool"));
    let tokenOut = if (z) rec.token1 else rec.token0;
    // One execution's input (a DCA order's first slice), and its output at the current price, above the ledger fees.
    let per = switch (a.kind) {
      case (#dca d) { if (d.slices <= 1) a.amount else a.amount / d.slices };
      case _ a.amount;
    };
    if (per <= ledgerFee(a.tokenIn)) return #err(RC.coded(BELOW_IN_MSG));
    let perFee = if (standingSet.standingFeeBps == 0) 0 else (per * standingSet.standingFeeBps + 9_999) / 10_000;
    // The reserve can take a whole execution of 1 unit: nothing is left to swap, so nothing could be paid.
    if (per <= perFee) return #err(RC.coded(BELOW_OUT_MSG));
    switch (planRoute(a.tokenIn, per - perFee : Nat, [a.pool], null)) {
      case (#ok((_, out, _))) { if (out <= ledgerFee(tokenOut)) return #err(RC.coded(BELOW_OUT_MSG)) };
      case (#err _) {};
    };
    let life = switch (a.lifeSec) {
      case (?s) s;
      case null standingSet.standingMaxLifeSec;
    };
    if (life < 60 or life > standingSet.standingMaxLifeSec) return #err(RC.coded("lifeSec 60.." # Nat.toText(standingSet.standingMaxLifeSec)));
    let expires = now() + Nat64.fromNat(life * 1_000_000_000);
    let (level, above, d, first) = switch (planKind(a.kind, z, a.amount, expires)) {
      case (#ok x) x;
      case (#err e) return #err(RC.coded(e));
    };
    func gates() : ?Text {
      if (paused) return ?"trading paused";
      switch (tokenOpen(rec.token0)) {
        case (?e) return ?e;
        case null {}
      };
      switch (tokenOpen(rec.token1)) {
        case (?e) return ?e;
        case null {}
      };
      switch (poolStopped(a.pool)) {
        case (?e) return ?e;
        case null {}
      };
      if (openOf(caller) >= standingSet.maxStandingPerOwner) return ?("at most " # Nat.toText(standingSet.maxStandingPerOwner) # " open standing orders per owner");
      if (psOf(a.pool).count >= standingSet.maxStandingPerPool) return ?("at most " # Nat.toText(standingSet.maxStandingPerPool) # " open standing orders on this pool");
      null;
    };
    switch (gates()) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    let ?t = Map.get(tokens, Principal.compare, a.tokenIn) else return #err(RC.coded("token not listed"));
    if (t.inFlight >= settings.maxInFlightPerToken) return #err(RC.coded("token busy, try again"));
    let from = { owner = caller; subaccount = a.fromSubaccount };
    switch (await* payable([(a.tokenIn, from, a.amount)])) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    switch (gates()) {
      case (?e) return #err(RC.coded(e));
      case null {}
    };
    if (t.inFlight >= settings.maxInFlightPerToken) return #err(RC.coded("token busy, try again"));
    let id = newId();
    let r = newRow(caller, #exit({ position = id; what = STANDING_PLACE }));
    let o : Standing = {
      id;
      owner = caller;
      from;
      to = switch (a.to) {
        case (?x) x;
        case null { { owner = caller; subaccount = null } }
      };
      pool = a.pool;
      tokenIn = a.tokenIn;
      tokenOut;
      z;
      kind = a.kind;
      onMiss = a.onMiss;
      total = a.amount;
      created = now();
      expires;
      placeRow = r.id;
      level;
      above;
      d;
      var left = a.amount;
      var state = #pulling;
      var nextAt = first;
      var timed = false;
      var slicesDone = 0;
      var seq = 0;
      var rows = [];
      var fires = [];
      var firings = 0;
      var armedCheck = 0;
      var used = 0;
      var fees = 0;
      var returned = 0;
      var trailStart = null;
    };
    Map.add(standings, Nat.compare, id, o);
    let mine = switch (Map.get(standingByOwner, Principal.compare, caller)) {
      case (?l) l;
      case null { let l = List.empty<Nat>(); Map.add(standingByOwner, Principal.compare, caller, l); l };
    };
    List.add(mine, id);
    Map.add(standingOpen, Principal.compare, caller, openOf(caller) + 1);
    let ps = psOf(a.pool);
    ps.count += 1;
    Map.add(standingPools, Nat.compare, a.pool, ());
    Map.add(expiryIx, timeCompare, (expires, id), ());
    ignore newPull(r, a.tokenIn, from, a.amount);
    await* advance(r);
    switch (notPaid(r)) {
      case (?e) #err(RC.coded(e));
      case null #ok(standingView(o));
    };
  };

  /// Cancels an open order: what is left goes back to the account it was pulled from. Never blocked by the pause.
  public shared ({ caller }) func cancelStanding(id : Nat) : async { #ok : StandingView; #err : Text } {
    if (not B.id(id)) return #err(RC.coded(B.ID_MSG));
    let ?o = Map.get(standings, Nat.compare, id) else return #err(RC.coded("no standing order"));
    if (o.owner != caller) return #err(RC.coded("not your order"));
    if (not isOpen(o)) return #err(RC.coded("the order has ended"));
    if (o.state == #pulling) return #err(RC.coded("the order's payment is still arriving"));
    let r = returnLeft(o, "cancelled");
    closeOrder(o, "cancelled");
    switch r {
      case (?r) await* advance(r);
      case null {}
    };
    #ok(standingView(o));
  };

  /// Fires an order at the current check: it joins the fired queue, in fire order.
  func fireOrder(o : Standing, avg : Int, trigger : Int) {
    o.state := #fired;
    o.seq := firedSeq;
    Map.add(firedQ, Nat.compare, firedSeq, o.id);
    firedSeq += 1;
    Map.add(fireLog, Nat.compare, o.seq, o.id);
    if (Map.size(fireLog) > FIRE_LOG) {
      switch (Map.minEntry(fireLog)) {
        case (?(k, _)) Map.remove(fireLog, Nat.compare, k);
        case null {}
      };
    };
    let f : Fire = { at = now(); avgTick = avg; triggerTick = trigger; check = standingChecks + 1 };
    o.fires := if (o.fires.size() < FIRES_KEPT) Array.concat<Fire>(o.fires, [f]) else Array.concat<Fire>(Array.sliceToArray<Fire>(o.fires, 1, o.fires.size()), [f]);
    o.firings += 1;
  };

  /// One pool's check: the average once, the trailing highs, then the orders whose trigger it reaches. Returns the
  /// orders fired, the trailing groups popped and the level orders re-armed.
  func checkPool(pid : Nat, ps : PoolStanding) : (Nat, Nat, Nat) {
    ps.lastCheck := now();
    ps.checks += 1;
    ps.dirty := false;
    let a = avgOf(pid);
    Map.add(poolCheckLog, Nat.compare, poolCheckSeq, (standingChecks + 1, pid, a));
    poolCheckSeq += 1;
    if (Map.size(poolCheckLog) > POOL_CHECK_LOG) {
      switch (Map.minEntry(poolCheckLog)) {
        case (?(k, _)) Map.remove(poolCheckLog, Nat.compare, k);
        case null {}
      };
    };
    let ?avg = a else { ps.lastAvg := null; return (0, 0, 0) };
    ps.lastAvg := ?avg;
    let m = SO.raise(ps.trUp, avg) + SO.raise(ps.trDown, -avg);
    SO.joinHeap(ps.trUp, avg, ps.pendUp);
    SO.joinHeap(ps.trDown, -avg, ps.pendDown);
    ps.pendUp := #leaf;
    ps.pendDown := #leaf;
    var k = 0;
    func live(id : Nat) : Bool {
      switch (Map.get(standings, Nat.compare, id)) {
        case (?o) o.state == #active;
        case null false;
      };
    };
    let (upFired, upMoved) = SO.levelCheck(ps.up, avg);
    let (downFired, downMoved) = SO.levelCheck(ps.down, -avg);
    for (id in upFired.values()) {
      switch (Map.get(standings, Nat.compare, id)) {
        case (?o) { if (o.state == #active) { fireOrder(o, avg, o.level); k += 1 } };
        case null {};
      };
    };
    for (id in downFired.values()) {
      switch (Map.get(standings, Nat.compare, id)) {
        case (?o) { if (o.state == #active) { fireOrder(o, avg, o.level); k += 1 } };
        case null {};
      };
    };
    for ((id, h) in SO.fire(ps.trUp, avg, live).values()) {
      switch (Map.get(standings, Nat.compare, id)) {
        case (?o) { fireOrder(o, avg, h - o.d); k += 1 };
        case null {}
      };
    };
    for ((id, h) in SO.fire(ps.trDown, -avg, live).values()) {
      switch (Map.get(standings, Nat.compare, id)) {
        case (?o) { fireOrder(o, avg, -(h - o.d)); k += 1 };
        case null {}
      };
    };
    (k, m, upMoved + downMoved);
  };

  /// The check, in one message: expiries (an exit, so also while paused), then, unless paused, the pools with open
  /// orders whose price moved or whose last check is a round old, from the pool after the last one it checked, then
  /// the due DCA and scheduled orders. It starts no new unit of work (an expiry, a pool check, a timed fire) once
  /// the message has used standingCheckBudget instructions: what is left stays at the front of its index, or after
  /// the pool cursor, for the next check. So one check never passes the budget by more than
  /// its last unit, whatever the state holds.
  func standingCheckNow() {
    let budget = Nat64.fromNat(standingCheckBudget);
    func over() : Bool { Prim.performanceCounter(0) >= budget };
    func unit(start : Nat64) {
      let u = Prim.performanceCounter(0) - start;
      if (u > meterStandingUnitMax) meterStandingUnitMax := u;
    };
    var np = 0;
    var k = 0;
    var m = 0;
    var ex = 0;
    var re = 0;
    var stop = false;
    label e loop {
      if (ex >= EXPIRIES_PER_CHECK) break e;
      if (over()) { stop := true; break e };
      let u0 = Prim.performanceCounter(0);
      switch (Map.minEntry(expiryIx)) {
        case (?(key, _)) {
          if (key.0 > now()) break e;
          Map.remove(expiryIx, timeCompare, key);
          switch (Map.get(standings, Nat.compare, key.1)) {
            case (?o) {
              if (isOpen(o) and o.state != #pulling) {
                switch (o.state) {
                  // An execution in flight finishes; what it returns goes out (the order has ended).
                  case (#executing _ or #fired or #active or #stopped _) {
                    ignore returnLeft(o, "expired");
                    closeOrder(o, "expired");
                  };
                  case _ {};
                };
                ex += 1;
              };
            };
            case null {};
          };
        };
        case null break e;
      };
      unit(u0);
    };
    if (not paused and not stop) {
      let roundNs = Nat64.fromNat(settings.roundSec * 1_000_000_000);
      // From the cursor to the last pool, then from the first pool to the cursor.
      let order = List.empty<Nat>();
      for ((pid, _) in Map.entriesFrom(standingPools, Nat.compare, standingPoolCursor)) List.add(order, pid);
      label w for (pid in Map.keys(standingPools)) {
        if (pid >= standingPoolCursor) break w;
        List.add(order, pid);
      };
      label p for (pid in List.values(order)) {
        if (over()) { stop := true; break p };
        let ps = psOf(pid);
        // a stopped pool's orders wait for its breaker to be cleared.
        let st = settledAt(pid);
        if (poolStopped(pid) == null and (ps.dirty or ps.checks == 0 or now() >= ps.lastCheck + roundNs or (ps.lastCheck < st and now() >= st))) {
          let u0 = Prim.performanceCounter(0);
          let (a, b, c) = checkPool(pid, ps);
          unit(u0);
          np += 1;
          k += a;
          m += b;
          re += c;
          standingPoolCursor := pid + 1;
        };
      };
      label t loop {
        if (stop) break t;
        if (over()) { stop := true; break t };
        let u0 = Prim.performanceCounter(0);
        switch (Map.minEntry(timeIx)) {
          case (?(key, _)) {
            if (key.0 > now()) break t;
            switch (Map.get(standings, Nat.compare, key.1)) {
              case (?o) {
                untime(o);
                if (o.state == #active) {
                  switch (avgOf(o.pool)) {
                    case (?avg) { fireOrder(o, avg, avg); k += 1 };
                    // No average yet: tried again after one window.
                    case null timeAt(o, now() + Nat64.fromNat(standingSet.standingAvgWindowSec * 1_000_000_000));
                  };
                };
              };
              case null Map.remove(timeIx, timeCompare, key);
            };
          };
          case null break t;
        };
        unit(u0);
      };
    };
    standingMore := stop;
    standingChecks += 1;
    standingLast := { pools = np; fired = k; popped = m; expired = ex };
    meterStandingCheck := Prim.performanceCounter(0);
    if (meterStandingCheck > meterStandingCheckMax) meterStandingCheckMax := meterStandingCheck;
    Map.add(runLog, Nat.compare, standingChecks, { at = now(); pools = np; fired = k; popped = m; rearmed = re; expired = ex; instructions = meterStandingCheck });
    if (Map.size(runLog) > RUN_LOG) {
      switch (Map.minEntry(runLog)) {
        case (?(k, _)) Map.remove(runLog, Nat.compare, k);
        case null {}
      };
    };
  };

  /// The floor of an execution with input x, from the average its order fired on.
  func floorFor(o : Standing, x : Nat, f : Fire) : Nat {
    switch (o.kind) {
      case (#limit { price }) SO.floorAtPrice(x, o.z, price);
      case (#stop { price; slipBps }) (SO.floorAtPrice(x, o.z, price) * (10_000 - slipBps : Nat)) / 10_000;
      case (#trailing { slipBps }) SO.floorAt(x, o.z, f.triggerTick, slipBps);
      case (#dca { maxDeviationBps }) SO.floorAt(x, o.z, f.avgTick, maxDeviationBps);
      case (#at { maxDeviationBps }) SO.floorAt(x, o.z, f.avgTick, maxDeviationBps);
    };
  };

  /// One execution, synchronous: the order's next slice (or all of it) becomes a swap row with its floor as minimum.
  // ── DCA slice times drawn from raw_rand ──
  /// A DCA whose next slice is to be drawn: its base (the previous due time, or the return time, + interval), the
  /// slice's index, and whether a raw_rand call for it is out.
  public type DcaDraw = { base : Nat64; slice : Nat; var inFlight : Bool };
  let dcaDraws = Map.empty<Nat, DcaDraw>();
  /// Each DCA execution row's due time: the order's created time for its first slice, the drawn time after.
  let dcaDue = Map.empty<Nat, Nat64>();
  /// Orders whose timed slice was drawn and has not fired: getStanding shows no nextAt for them.
  let dcaHidden = Set.empty<Nat>();
  transient let ic00rand : actor { raw_rand : () -> async Blob } = actor ("aaaaa-aa");

  func drawLater(o : Standing, base : Nat64) {
    untime(o);
    Map.add(dcaDraws, Nat.compare, o.id, { base; slice = o.slicesDone; var inFlight = false });
  };

  func be8(n : Nat) : [Nat8] { Array.tabulate<Nat8>(8, func(k) { Nat8.fromNat((n / (256 ** (7 - k))) % 256) }) };

  /// One raw_rand call for every pending draw not already out. Each draw is applied once: it is removed when its time
  /// is set. A failed or trapped call leaves them pending (the finally clears the in-flight marks) for the next pass.
  func drawPending() : async* () {
    let take = List.empty<Nat>();
    for ((id, dr) in Map.entries(dcaDraws)) { if (not dr.inFlight) { dr.inFlight := true; List.add(take, id) } };
    if (List.size(take) == 0) return;
    try {
      let seed = Blob.toArray(await ic00rand.raw_rand());
      for (id in List.values(take)) {
        switch (Map.get(dcaDraws, Nat.compare, id)) {
          case (?dr) {
            Map.remove(dcaDraws, Nat.compare, id);
            switch (Map.get(standings, Nat.compare, id)) {
              case (?o) {
                switch (o.kind, o.state) {
                  case (#dca d, #active) {
                    let j = d.intervalSec / 2;
                    let h = Blob.toArray(Sha256.fromBlob(#sha256, Blob.fromArray(Array.concat(seed, Array.concat(be8(id), be8(dr.slice))))));
                    var v = 0;
                    for (k in Nat.range(0, 8)) v := v * 256 + Nat8.toNat(h[k]);
                    let dsec = v % (j + 1);
                    timeAt(o, Nat64.max(dr.base - Nat64.fromNat(dsec * 1_000_000_000), now()));
                    Set.add(dcaHidden, Nat.compare, id);
                  };
                  case _ {}; // the order ended, or is no longer a DCA waiting for its next slice
                };
              };
              case null {};
            };
          };
          case null {};
        };
      };
    } finally {
      for (id in List.values(take)) {
        switch (Map.get(dcaDraws, Nat.compare, id)) {
          case (?dr) dr.inFlight := false;
          case null {}
        };
      };
    };
  };

  func executeOrder(o : Standing) {
    Map.remove(firedQ, Nat.compare, o.seq);
    let g = switch (o.kind) {
      case (#dca d) { let rest = d.slices - o.slicesDone : Nat; if (rest <= 1) o.left else o.left / rest };
      case _ o.left;
    };
    // Rounded up, as every other per-trade fee here (the swap step, the round and the curve): an execution of any
    // size pays at least one unit while the rate is not zero.
    let reserve = if (standingSet.standingFeeBps == 0) 0 else (g * standingSet.standingFeeBps + 9_999) / 10_000;
    let x = g - reserve : Nat;
    let f = o.fires[o.fires.size() - 1];
    // Nothing left to swap after the reserve (the rate rose after the order was placed): the order ends below the
    // ledger fee, its gross back whole, no fee taken.
    if (x == 0) { ignore returnLeft(o, BELOW_FEE); closeOrder(o, BELOW_FEE); return };
    let q : SwapReq = {
      tokenIn = o.tokenIn;
      amountIn = x;
      route = [o.pool];
      tokenOut = o.tokenOut;
      minOut = floorFor(o, x, f);
      sqrtPriceLimitX96 = null;
      deadline = now() + Nat64.fromNat(settings.defaultDeadlineSec * 1_000_000_000);
      to = o.to;
    };
    o.left -= g;
    let r = newRow(o.owner, #swap(q));
    Map.add(standingRows, Nat.compare, r.id, { order = o.id; gross = g; x; reserve; bps = standingSet.standingFeeBps; minOut = q.minOut; fire = f; var settled = false; var used = 0; var fee = 0; var kept = 0 });
    o.rows := Array.concat<Nat>(o.rows, [r.id]);
    switch (o.kind) {
      case (#dca d) {
        Map.add(dcaDue, Nat.compare, r.id, o.nextAt);
        Set.remove(dcaHidden, Nat.compare, o.id);
        o.slicesDone += 1;
        o.state := #active;
        if (o.slicesDone < d.slices and o.left > 0) drawLater(o, o.nextAt + Nat64.fromNat(d.intervalSec * 1_000_000_000));
      };
      case _ o.state := #executing(r.id);
    };
    forceRound := isTimeKind(o);
    commitSwap(r, q, func(why : Text) { returnRest(r, q, why) });
    forceRound := false;
    if (r.stage == #committed) standingFilled(r, unfilledIn(r, q.tokenIn));
    r.result := "standing order " # Nat.toText(o.id) # ": " # (if (r.result == "") stageText(r.stage) else r.result);
  };

  func execReady(id : Nat) : Bool {
    if (paused) return false;
    switch (Map.get(standings, Nat.compare, id)) {
      case (?o) o.state == #fired and Map.get(firedQ, Nat.compare, o.seq) == ?id;
      case null false;
    };
  };

  /// One execution, in a message of its own. Only the exchange calls it; the order must still be fired.
  public shared ({ caller }) func execStanding(id : Nat) : async () {
    if (caller != self_()) Runtime.trap("only the exchange executes a standing order");
    if (not execReady(id)) return;
    // The mark is committed at this await: a trap in the execution below undoes it and leaves the mark.
    Set.add(execStarted, Nat.compare, id);
    try { await (async ()) } catch (e) {
      Set.remove(execStarted, Nat.compare, id);
      sendsRefused += 1;
      lastRefusal := Error.message(e);
      return;
    };
    if (not execReady(id)) { Set.remove(execStarted, Nat.compare, id); return };
    switch (Map.get(standings, Nat.compare, id)) {
      case (?o) executeOrder(o);
      case null {}
    };
    Set.remove(execStarted, Nat.compare, id);
    let c = Prim.performanceCounter(0);
    if (c > meterStandingExecMax) meterStandingExecMax := c;
  };

  /// An execution that trapped: its order alone stops, with the reason; its escrow stays and it can be cancelled.
  func stopOrder(id : Nat, why : Text) {
    switch (Map.get(standings, Nat.compare, id)) {
      case (?o) { if (o.state == #fired) { Map.remove(firedQ, Nat.compare, o.seq); o.state := #stopped(why) } };
      case null {};
    };
  };

  /// The standing timer: the check, then at most standingExecPerCheck executions from the head of the fired queue,
  /// each in its own message. They are sent in waves of at most EXEC_WAVE, each wave awaited before the next: an
  /// execution holds two of the canister's queue slots to itself and its started mark two more, and the queue holds
  /// 500. If the IC still refuses a message, the order is left fired in its place and the check sends no more; the
  /// next check goes on from there.
  func standingTimerDo() : async* () {
    if (standingBusy) return;
    standingBusy := true;
    try {
      standingCheckNow();
      if (paused) return;
      let ready = List.empty<Nat>();
      let stale = List.empty<Nat>();
      label q for ((s, id) in Map.entries(firedQ)) {
        if (List.size(ready) >= standingSet.standingExecPerCheck) break q;
        if (Set.contains(execSent, Nat.compare, id)) continue q;
        switch (Map.get(standings, Nat.compare, id)) {
          case (?o) { if (o.state == #fired and o.seq == s) List.add(ready, id) else List.add(stale, s) };
          case null List.add(stale, s);
        };
      };
      for (s in List.values(stale)) Map.remove(firedQ, Nat.compare, s);
      let ids = List.toArray(ready);
      var i = 0;
      var refused = false;
      while (i < ids.size() and not refused) {
        let tasks = List.empty<(Nat, async ())>();
        while (i < ids.size() and List.size(tasks) < EXEC_WAVE and not refused) {
          let id = ids[i];
          if (execReady(id) and not Set.contains(execSent, Nat.compare, id)) {
            let sent = try { #ok(execStanding(id)) } catch (e) { #err(Error.message(e)) };
            switch sent {
              case (#ok f) { Set.add(execSent, Nat.compare, id); List.add(tasks, (id, f)); i += 1 };
              case (#err why) { sendsRefused += 1; lastRefusal := why; refused := true };
            };
          } else i += 1;
        };
        for ((id, f) in List.values(tasks)) {
          try { await f } catch (e) {
            if (Set.contains(execStarted, Nat.compare, id)) {
              stopOrder(id, "the execution failed: " # Error.message(e));
              Set.remove(execStarted, Nat.compare, id);
            };
          };
          Set.remove(execSent, Nat.compare, id);
        };
      };
      await* drawPending();
    } finally {
      standingBusy := false;
    };
  };

  public query func getStanding(id : Nat) : async ?StandingView {
    switch (Map.get(standings, Nat.compare, id)) {
      case (?o) ?standingView(o);
      case null null;
    };
  };

  /// An owner's standing orders, a page at a time, in placement order.
  public shared query ({ caller }) func listMyStanding(owner : Principal, start : Nat, limit : Nat) : async Page<StandingView> {
    heavyRead(caller);
    listMyStandingRead(owner, start, limit);
  };
  func listMyStandingRead(owner : Principal, start : Nat, limit : Nat) : Page<StandingView> {
    let ?ids = Map.get(standingByOwner, Principal.compare, owner) else return { items = []; next = null; total = 0 };
    page<Nat, StandingView>(
      List.values(ids),
      List.size(ids),
      start,
      limit,
      func(id) {
        switch (Map.get(standings, Nat.compare, id)) {
          case (?o) ?standingView(o);
          case null null;
        };
      },
      standingViewBytes,
    );
  };

  /// A pool's average tick over `window` seconds (the setting when null, 60..3,600), and its sqrt price; null while
  /// its observations do not reach back that far.
  public query func getAverage(pool : Nat, window : ?Nat) : async ?{ tick : Int; sqrtPriceX96 : Nat; window : Nat } {
    if (not B.id(pool)) return null;
    let w = switch window {
      case (?w) w;
      case null standingSet.standingAvgWindowSec;
    };
    if (w < 60 or w > 3_600) return null;
    switch (avgOver(pool, w)) {
      case (?t) ?{ tick = t; sqrtPriceX96 = TM.sqrtAt(t); window = w };
      case null null;
    };
  };

  /// What opening a pool of this pair and fee costs now, and the least value its first deposit must hold.
  /// `exists`: the pool is open already, and adding to it pays no fee. `fee`: null when opening has none. `minUsd`:
  /// in millionths of a dollar, 0 when there is none; it applies only when a coin of the pair has a price (`priced0`,
  /// `priced1`). Prices are those last read (`pricesAt`, nanoseconds; 0: none read since the last upgrade): the
  /// opening itself reads them again when they are older than priceMaxAgeSec, so send the fee you accept as
  /// maxPoolFee.
  public query func poolOpenTerms(tokenA : Principal, tokenB : Principal, fee : Nat) : async {
    exists : Bool;
    fee : ?PoolFeeQuote;
    feeError : ?Text;
    minUsd : Nat;
    priced0 : Bool;
    priced1 : Bool;
    pricesAt : Nat64;
  } {
    let (x, y) = if (Principal.compare(tokenA, tokenB) == #less) (tokenA, tokenB) else (tokenB, tokenA);
    // a fee past the amount bound names no pool (as poolFor), and is not turned into a key
    let exists = B.amount(fee) and Map.get(pairs, Text.compare, pairKey(x, y, fee)) != null;
    let (f, e) = if (exists) (null, null) else switch (poolFeeQuote()) {
      case (#none) (null, null);
      case (#fee q) (?q, null);
      case (#err t) (null, ?t);
    };
    {
      exists;
      fee = f;
      feeError = e;
      minUsd = poolOpenSet.poolOpenMinUsd;
      priced0 = usdPrice(x) != null;
      priced1 = usdPrice(y) != null;
      pricesAt = pricesReadAt;
    };
  };

  /// What an amount of a token is worth now, in millionths of a dollar, on the prices last read (poolOpenTerms);
  /// null when the token has no price.
  public query func usdValue(token : Principal, amount : Nat) : async ?Nat {
    switch (usdPrice(token)) {
      case (?p) ?usdOf(p, amount);
      case null null;
    };
  };

  /// The large-order settings, and those waiting for their delay.
  public query func getRoundSettings() : async { current : S.Rounds; pending : ?S.Rounds } {
    { current = roundsSet; pending = pendingRounds };
  };

  /// The pool-opening settings, and those waiting for their delay.
  public query func getPoolOpenSettings() : async { current : S.PoolOpen; pending : ?S.PoolOpen } {
    { current = poolOpenSet; pending = pendingPoolOpen };
  };

  /// A pool's last check, and the sizes of its indexes.
  public query func standingCheck(pool : Nat) : async ?{
    at : Nat64;
    avgTick : ?Int;
    checks : Nat;
    open : Nat;
    groupsUp : Nat;
    groupsDown : Nat;
    pending : Nat;
  } {
    switch (Map.get(poolStanding, Nat.compare, pool)) {
      case (?ps) ?{
        at = ps.lastCheck;
        avgTick = ps.lastAvg;
        checks = ps.checks;
        open = ps.count;
        groupsUp = SO.groupCount(ps.trUp);
        groupsDown = SO.groupCount(ps.trDown);
        pending = SO.heapIds(ps.pendUp).size() + SO.heapIds(ps.pendDown).size();
      };
      case null null;
    };
  };

  /// A pool's observations, oldest first, a page at a time (at most 1,000).
  public query func standingRing(pool : Nat, start : Nat, limit : Nat) : async { items : [(Int, Int)]; total : Nat } {
    let ?r = Map.get(rings, Nat.compare, pool) else return { items = []; total = 0 };
    let all = SO.ringView(r);
    if (start >= all.size()) return { items = []; total = all.size() };
    {
      items = Array.sliceToArray<(Int, Int)>(all, start, Nat.min(all.size(), start + Nat.min(limit, 1_000)));
      total = all.size();
    };
  };

  /// A pool's trailing groups, oldest first, with their high and orders (at most 1,000 groups from start).
  public query func standingTrail(pool : Nat, up : Bool, start : Nat) : async { groups : [(Int, [Nat])]; total : Nat } {
    let ?ps = Map.get(poolStanding, Nat.compare, pool) else return { groups = []; total = 0 };
    let all = SO.trailView(if (up) ps.trUp else ps.trDown);
    if (start >= all.size()) return { groups = []; total = all.size() };
    { groups = Array.sliceToArray<(Int, [Nat])>(all, start, Nat.min(all.size(), start + 1_000)); total = all.size() };
  };

  /// Transfers between their send and the exchange's record of the outcome: the legs and pulls in #sending, and their
  /// amounts per token. While there are none, every transfer the ledgers applied is in the books, so books() equals
  /// the ledger balances exactly.
  public shared query ({ caller }) func transfersSending() : async { legs : Nat; pulls : Nat; amounts : [(Principal, Nat)] } {
    unpagedRead(caller);
    var nl = 0;
    var np = 0;
    let by = Map.empty<Principal, Nat>();
    func add(t : Principal, a : Nat) {
      Map.add(by, Principal.compare, t, a + (switch (Map.get(by, Principal.compare, t)) {
        case (?x) x;
        case null 0;
      }));
    };
    for (id in Map.keys(openLegs)) {
      switch (Map.get(legs, Nat.compare, id)) {
        case (?g) { if (g.state == #sending) { nl += 1; add(g.token, g.amount) } };
        case null {};
      };
    };
    for (id in Map.keys(openPulls)) {
      switch (Map.get(pulls, Nat.compare, id)) {
        case (?p) { if (p.state == #sending) { np += 1; add(p.token, p.amount) } };
        case null {};
      };
    };
    { legs = nl; pulls = np; amounts = Map.toArray(by) };
  };

  /// The check runs from run `from`, at most 1,000.
  public query func standingRuns(from : Nat, limit : Nat) : async [(Nat, StandingRun)] {
    let out = List.empty<(Nat, StandingRun)>();
    label l for ((k, v) in Map.entriesFrom(runLog, Nat.compare, from)) {
      if (List.size(out) >= Nat.min(limit, 1_000)) break l;
      List.add(out, (k, v));
    };
    List.toArray(out);
  };

  /// The pool checks from sequence `from`: (sequence, run, pool, average tick), at most 1,000.
  public query func standingPoolChecks(from : Nat, limit : Nat) : async [(Nat, Nat, Nat, ?Int)] {
    let out = List.empty<(Nat, Nat, Nat, ?Int)>();
    label l for ((k, (run, pool, a)) in Map.entriesFrom(poolCheckLog, Nat.compare, from)) {
      if (List.size(out) >= Nat.min(limit, 1_000)) break l;
      List.add(out, (k, run, pool, a));
    };
    List.toArray(out);
  };

  /// The fire log from sequence `from`: (sequence, order), at most 1,000.
  public query func standingFireLog(from : Nat, limit : Nat) : async [(Nat, Nat)] {
    let out = List.empty<(Nat, Nat)>();
    label l for ((k, v) in Map.entriesFrom(fireLog, Nat.compare, from)) {
      if (List.size(out) >= Nat.min(limit, 1_000)) break l;
      List.add(out, (k, v));
    };
    List.toArray(out);
  };

  /// An execution row's record: its order, what it took (gross), its input, fee reserve and rate, its minimum, and
  /// the firing it executes.
  public query func standingExec(row : Nat) : async ?{
    order : Nat;
    gross : Nat;
    input : Nat;
    reserve : Nat;
    bps : Nat;
    minOut : Nat;
    fire : Fire;
    settled : Bool;
    used : Nat;
    fee : Nat;
    kept : Nat;
    due : ?Nat64;
  } {
    switch (Map.get(standingRows, Nat.compare, row)) {
      case (?x) ?{
        order = x.order;
        gross = x.gross;
        input = x.x;
        reserve = x.reserve;
        bps = x.bps;
        minOut = x.minOut;
        fire = x.fire;
        settled = x.settled;
        used = x.used;
        fee = x.fee;
        kept = x.kept;
        due = Map.get(dcaDue, Nat.compare, row);
      };
      case null null;
    };
  };

  /// The fired queue, head first (at most 1,000).
  public query func standingQueue() : async [Nat] {
    let out = List.empty<Nat>();
    label q for (id in Map.values(firedQ)) { if (List.size(out) >= 1_000) break q; List.add(out, id) };
    List.toArray(out);
  };

  public shared query ({ caller }) func standingMeters() : async {
    check : Nat64;
    checkMax : Nat64;
    execMax : Nat64;
    checks : Nat;
    pools : Nat;
    fired : Nat;
    popped : Nat;
    expired : Nat;
    queued : Nat;
    open : Nat;
    sendsRefused : Nat;
    lastRefusal : Text;
    budget : Nat;
    pendingBudget : ?Nat;
    unitMax : Nat64;
    backlog : { expiries : Nat; pools : Nat; timed : Nat };
  } {
    heavyRead(caller);
    standingMetersRead();
  };
  func standingMetersRead() : {
    check : Nat64;
    checkMax : Nat64;
    execMax : Nat64;
    checks : Nat;
    pools : Nat;
    fired : Nat;
    popped : Nat;
    expired : Nat;
    queued : Nat;
    open : Nat;
    sendsRefused : Nat;
    lastRefusal : Text;
    budget : Nat;
    pendingBudget : ?Nat;
    unitMax : Nat64;
    backlog : { expiries : Nat; pools : Nat; timed : Nat };
  } {
    // The work due and not yet done, read now (up to BACKLOG_COUNT of each): what the next check will start on.
    var be = 0;
    label c1 for ((key, _) in Map.entries(expiryIx)) { if (key.0 > now() or be >= BACKLOG_COUNT) break c1; be += 1 };
    var bt = 0;
    label c3 for ((key, _) in Map.entries(timeIx)) { if (key.0 > now() or bt >= BACKLOG_COUNT) break c3; bt += 1 };
    var bp = 0;
    let roundNs = Nat64.fromNat(settings.roundSec * 1_000_000_000);
    label c2 for (pid in Map.keys(standingPools)) {
      if (bp >= BACKLOG_COUNT) break c2;
      switch (Map.get(poolStanding, Nat.compare, pid)) {
        case (?ps) { if (poolStopped(pid) == null and (ps.dirty or ps.checks == 0 or now() >= ps.lastCheck + roundNs)) bp += 1 };
        case null bp += 1;
      };
    };
    {
      check = meterStandingCheck;
      checkMax = meterStandingCheckMax;
      execMax = meterStandingExecMax;
      checks = standingChecks;
      pools = standingLast.pools;
      fired = standingLast.fired;
      popped = standingLast.popped;
      expired = standingLast.expired;
      queued = Map.size(firedQ);
      open = Map.size(standingPools);
      sendsRefused;
      lastRefusal;
      budget = standingCheckBudget;
      pendingBudget = pendingStandingCheckBudget;
      unitMax = meterStandingUnitMax;
      backlog = { expiries = be; pools = bp; timed = bt };
    };
  };

  public query func getStandingSettings() : async { current : S.Standing; pending : ?S.Standing } {
    { current = standingSet; pending = pendingStanding };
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
    true;
  };
  transient let _recovered = recover();

  // ── Timers, armed by work ──
  // Each of the three duties (the sweep, the rounds, the standing check) has one timer, set for the time its next work
  // is due and left unset while it has none, so an exchange with nothing waiting runs no message. kick computes the
  // three times from the state and moves each timer earlier when needed; it runs at the end of every row's advance,
  // of every timer's job, of the doors that start or unblock work, and on install and upgrade (timers do not survive
  // an upgrade). One housekeeping timer runs every HOUSEKEEPING_SEC, the only recurring one: the ledger audit of every
  // listed token, fee forwarding, the SNS root read, journal retention, candle closes, search pruning, the cycles
  // meter, and a kick from hints rebuilt from the state, so a missed arm delays work by at most one period and never
  // strands it. While the sweep runs for work it also does these duties and audits one token per run.
  //
  // The exchange owns its one wake-up (the IC global timer). The duties are due times kept here (`Slot.at`), and the
  // timer library holds exactly one entry, the next wake-up, which only places the global timer (`setWake`); its jobs
  // never run, because `system func timer` below is the canister's timer handler. The handler sets the next wake-up
  // FIRST, before it starts anything, and starts each due job in its own try: a start the IC refuses (no cycles for the
  // call's reserve) leaves the duty due and the wake-up set 60 s on, so no failure in the handler can leave the
  // exchange without a wake-up. Housekeeping is a due time as well, so a wake-up is always set (at most
  // HOUSEKEEPING_SEC away).
  type Slot = { var at : ?Nat64; var runs : Nat };
  transient let sweepSlot : Slot = { var at = null; var runs = 0 };
  transient let roundSlot : Slot = { var at = null; var runs = 0 };
  transient let standingSlot : Slot = { var at = null; var runs = 0 };
  transient var housekeepingRuns = 0;
  transient var housekeepingAt : Nat64 = 0;
  transient var wakeId : ?Timer.TimerId = null;
  transient var wakeAt : Nat64 = 0;
  transient var wakeRefusals = 0; // starts the IC refused in the handler (each one waits for the 60 s wake-up)
  transient var retryAt : Nat64 = 0; // after a refused start: no wake-up before this (a refusal means the cycles are short)
  let SWEEP_NS : Nat64 = 5_000_000_000;
  let TICK_NS : Nat64 = 1_000_000_000;
  let HOUSEKEEPING_SEC : Nat = 600;
  transient let HOUSEKEEPING_NS : Nat64 = 600_000_000_000;
  /// The wake-up after a start the IC refused: the duty stays due and is started again then.
  transient let RETRY_NS : Nat64 = 60_000_000_000;

  /// Sets the slot due at `at`, or keeps it when it is already due then or earlier, and moves the wake-up.
  func armAt<system>(sl : Slot, at : Nat64, _job : () -> async ()) {
    switch (sl.at) {
      case (?t) { if (t <= at) return };
      case null {};
    };
    sl.at := ?at;
    setWake<system>(nextWake());
  };

  /// The time a slot is due, while it is.
  func armedAt(sl : Slot) : ?Nat64 { sl.at };

  /// The earliest due time: the three duties and housekeeping (always set, so never zero).
  func nextWake() : Nat64 {
    var m = housekeepingAt;
    for (sl in [sweepSlot, roundSlot, standingSlot].values()) {
      switch (sl.at) { case (?t) { if (t < m) m := t }; case null {} };
    };
    if (m < retryAt) retryAt else m;
  };

  func wakeNoop() : async () {}; // the timer library's entry is never dispatched (the handler below replaces it)

  /// Places the IC global timer at `t` through the timer library's single entry (the library sets the global timer to
  /// its earliest entry). Kept when already there.
  ///
  /// A wake-up whose time has passed is placed again even when the time is the same: the IC uses up a global timer
  /// that comes due while the balance is above the freezing reserve by less than one message's prepayment, without
  /// running the handler (docs/TESTS.md, "The wake-up near the freezing line"). The next message that reaches here
  /// (any caller's update, a door, a job) then sets it again.
  func setWake<system>(t : Nat64) {
    switch (wakeId) {
      case (?id) { if (wakeAt == t and t > now()) return; Timer.cancelTimer(id) };
      case null {};
    };
    wakeAt := t;
    let n = now();
    wakeId := ?Timer.setTimer<system>(#nanoseconds (if (t > n) Nat64.toNat(t - n) else 0), wakeNoop);
  };

  /// Starts a due slot's job as its own message; true when the IC took the call. A refused start leaves it due.
  func startSlot(sl : Slot, job : () -> async ()) : async* Bool {
    let was = sl.at;
    sl.at := null;
    try {
      ignore job();
      sl.runs += 1;
      true;
    } catch (_) {
      sl.at := was;
      wakeRefusals += 1;
      false;
    };
  };

  /// The canister's timer handler. The wake-up is set first, before any start: nothing after it can leave the exchange
  /// without one. Each due duty starts in its own try; the handler has no trap on its path.
  system func timer(setGlobalTimer : Nat64 -> ()) : async () {
    costWakes += 1;
    let n = now();
    func due(sl : Slot) : Bool { switch (sl.at) { case (?t) t <= n; case null false } };
    let anyDue = due(sweepSlot) or due(roundSlot) or due(standingSlot) or housekeepingAt <= n;
    // first: the next wake-up. While something is due now, 60 s on (the retry of a refused start); the starts below
    // that succeed move it to the next due time when their jobs kick.
    let first = if (anyDue) n + RETRY_NS else nextWake();
    setGlobalTimer(first);
    wakeAt := first; // the library entry is stale now; setWake replaces it on the next move
    var refused = false;
    if (due(sweepSlot)) { if (not (await* startSlot(sweepSlot, sweepJob))) refused := true };
    if (due(roundSlot)) { if (not (await* startSlot(roundSlot, roundJob))) refused := true };
    if (due(standingSlot)) { if (not (await* startSlot(standingSlot, standingJob))) refused := true };
    if (housekeepingAt <= n) {
      let was = housekeepingAt;
      housekeepingAt := n + HOUSEKEEPING_NS;
      try { ignore housekeepingJob() } catch (_) { housekeepingAt := was; wakeRefusals += 1; refused := true };
    };
    if (refused) retryAt := n + RETRY_NS else {
      retryAt := 0;
      let w = nextWake();
      setGlobalTimer(w);
      setWake<system>(w);
    };
  };

  /// Whether the sweep has work now: an open pull, a leg it can send, a watched transfer, a token in doubt, a launch
  /// being built, a launch module waiting to be switched in, or history to archive.
  /// When the sweep next has work: the schedule's first item, the watch and the reconciliation by their own times, a
  /// launch being built or a launch module waiting (SWEEP_NS on), the history archive by its own time.
  func sweepNext() : ?Nat64 {
    var m : ?Nat64 = null;
    func at(t : Nat64) { m := ?(switch m { case (?x) Nat64.min(x, t); case null t }) };
    // Items left by a full pass keep their (past) times: the next pass comes SWEEP_NS after the last one started.
    switch (Map.minEntry(tryIx)) {
      case (?(k, _)) at(Nat64.max(k.0, lastPassAt + SWEEP_NS));
      case null {};
    };
    if (Map.size(watches) > 0) at(watchNext);
    if (Map.size(noRepeat) > 0) at(reconNext);
    if (buildHint or wasmReady != null) at(now() + SWEEP_NS);
    if (H.heldBytes(swapLog) > historyArchiveBytes and not historyMoving) at(archiveNext);
    m;
  };

  /// A leg the sweep would send or settle: queued or unknown on a token the audit has not stopped, a claim it retries,
  /// or a forwarding claim it returns to the DAO book.
  func legActionable(g : Leg) : Bool {
    switch (g.state) {
      case (#queued or #unknown) not Map.containsKey(auditStop, Principal.compare, g.token);
      case (#claim why) {
        if (g.why == FORWARD_WHY and (why == "below the ledger fee" or g.attempts >= settings.claimAutoRetries)) true
        else why != "below the ledger fee" and g.attempts < settings.claimAutoRetries and not Map.containsKey(auditStop, Principal.compare, g.token);
      };
      case _ false;
    };
  };

  /// Set when a leg may be waiting for the sweep; a sweep that finds none clears it.
  transient var legHint = true;
  /// Set when a launch is created; a sweep that finds none building clears it.
  transient var buildHint = true;
  /// Launches in their opening round (an index of `launches`, rebuilt on install and upgrade).
  transient let openingIds = Set.empty<Nat>();

  func legsWaiting() : Bool {
    for ((lid, _) in Map.entries(openLegs)) {
      switch (Map.get(legs, Nat.compare, lid)) {
        case (?g) { if (legActionable(g)) return true };
        case null {};
      };
    };
    false;
  };

  /// The next time a round or a launch opening is due, unless trading is paused; a stopped pool's round and an opening
  /// under its breaker wait for the breaker to be cleared.
  func roundsNext() : ?Nat64 {
    if (paused) return null;
    var m : ?Nat64 = null;
    func at(t : Nat64) { m := ?(switch m { case (?x) Nat64.min(x, t); case null t }) };
    for ((pid, rd) in Map.entries(rounds)) { if (poolStopped(pid) == null) at(rd.dueAt) };
    for (id in Set.values(openingIds)) {
      switch (Map.get(launches, Nat.compare, id)) {
        case (?l) { if (l.stage == #opening and Map.get(openingBreakers, Nat.compare, l.id) == null) at(l.openingEnds) };
        case null {};
      };
    };
    m;
  };

  /// The second a pool's average stops changing: its newest observation plus the window. A check at or after it
  /// reads the average every later check reads, until the price moves again.
  func settledAt(pid : Nat) : Nat64 {
    let ?r = Map.get(rings, Nat.compare, pid) else return 0;
    let last = r.t[r.head];
    if (last < 0) return 0;
    Nat64.fromNat((Int.abs(last) + standingSet.standingAvgWindowSec) * 1_000_000_000);
  };

  /// The next time the standing check has work: an expiry (also while paused); unless paused, a fired order, a DCA
  /// draw, a check the budget cut short, a due DCA or scheduled order, a pool not yet checked or whose price moved,
  /// and a pool whose average is still changing (every round length, and once more when it settles).
  func standingNext() : ?Nat64 {
    var m : ?Nat64 = null;
    func at(t : Nat64) { m := ?(switch m { case (?x) Nat64.min(x, t); case null t }) };
    switch (Map.minEntry(expiryIx)) {
      case (?(k, _)) at(k.0);
      case null {};
    };
    if (paused) return m;
    if (standingMore or Map.size(firedQ) > 0) at(now());
    label d for ((_, dr) in Map.entries(dcaDraws)) { if (not dr.inFlight) { at(now()); break d } };
    switch (Map.minEntry(timeIx)) {
      case (?(k, _)) at(k.0);
      case null {};
    };
    let roundNs = Nat64.fromNat(settings.roundSec * 1_000_000_000);
    for (pid in Map.keys(standingPools)) {
      if (poolStopped(pid) == null) {
        switch (Map.get(poolStanding, Nat.compare, pid)) {
          case (?ps) {
            if (ps.dirty or ps.checks == 0) at(now()) else {
              let st = settledAt(pid);
              if (ps.lastCheck < st) at(Nat64.min(ps.lastCheck + roundNs, st));
            };
          };
          case null at(now());
        };
      };
    };
    m;
  };

  /// Arms each duty's timer for its next work. Cheap: sizes and hints for the sweep, the open rounds and openings, the
  /// standing indexes' fronts and the pools with open orders.
  func kick<system>() {
    meterCycles();
    switch (sweepNext()) {
      case (?t) armAt<system>(sweepSlot, Nat64.max(t, now() + TICK_NS), sweepJob);
      case null {};
    };
    switch (pendingSettings) {
      case (?ps) armAt<system>(sweepSlot, Nat64.max(ps.at, now() + TICK_NS), sweepJob);
      case null {};
    };
    switch (roundsNext()) {
      case (?t) armAt<system>(roundSlot, Nat64.max(t, now() + TICK_NS), roundJob);
      case null {};
    };
    switch (standingNext()) {
      case (?t) armAt<system>(standingSlot, Nat64.max(t, now() + TICK_NS), standingJob);
      case null {};
    };
    // a wake-up time already passed and no handler ran it: the IC may have used it up (setWake); place it again
    if (wakeAt <= now()) setWake<system>(nextWake());
  };

  func sweepJob() : async () {
    try { await* sweepPass() } catch (_) {};
    kick<system>();
  };
  func roundJob() : async () {
    costRoundPasses += 1;
    try { await* clearPassDo() } catch (_) {};
    kick<system>();
  };
  func standingJob() : async () {
    costStandingPasses += 1;
    try { await* standingTimerDo() } catch (_) {};
    kick<system>();
  };
  /// The housekeeping timer: the duties that keep time rather than wait on work, then the audit of every listed token
  /// (the reads started at once), with a kick before the reads and after.
  func housekeepingJob() : async () {
    housekeepingRuns += 1;
    costHousekeeping += 1;
    meterCycles();
    pruneSearches();
    ignore activateDue();
    ignore switchWasm();
    if (forwardDue()) ignore forwardJob();
    if (rootReadDue()) {
      rootReadNext := now() + ROOT_READ_NS;
      ignore rootReadTask();
    };
    compactSweep();
    historyCandleCursor := H.closeDue(candleLog, openCandles, now() / 1_000_000_000, historyCandleCursor, 500);
    ignore rebuildHints();
    tryAudit();
    kick<system>();
    // the books check of every listed token, one after another in this message (no message of its own each)
    for (tk in Iter.toArray(Map.keys(tokens)).values()) { try { await* auditTokenDo(tk) } catch (_) {} };
    kick<system>(); // an audit that stopped a token's payouts, or found none, changes what the sweep has to do
  };

  func rebuildHints() : Bool {
    legHint := legsWaiting();
    buildHint := buildingLaunches().size() > 0;
    Set.clear(openingIds);
    for (l in Map.values(launches)) { if (l.stage == #opening) Set.add(openingIds, Nat.compare, l.id) };
    true;
  };


  /// The exchange is low on cycles: entries that bring money in or add work are refused (E_LOW_CYCLES) until it is
  /// topped up; exits, payouts, the sweep, reads and governance go on.
  func lowCycles() : Bool { Cycles.balance() < cyclesReserve };
  /// Work due DOOR_LATE_NS ago or earlier has not run: a pass, a round, the standing check or a settings change.
  /// While it is so, anyone may call a maintenance door (inspect); otherwise only governance.
  transient let DOOR_LATE_NS : Nat64 = 120_000_000_000;
  func behind() : Bool {
    let n = now();
    if (n < DOOR_LATE_NS) return false;
    let late = n - DOOR_LATE_NS;
    func past(o : ?Nat64) : Bool { switch o { case (?t) t <= late; case null false } };
    past(sweepNext()) or past(roundsNext()) or past(standingNext()) or (switch (pendingSettings) {
      case (?ps) ps.at <= late;
      case null false;
    });
  };
  let ENTRY_CYCLES_MSG = "the exchange is low on cycles and takes no new deposits until it is topped up; withdrawals, cancels and claims still work";
  /// The cycles meter: lowSince marks when the balance first fell under twice the reserve.
  func meterCycles() {
    if (Cycles.balance() < 2 * cyclesReserve) {
      if (cyclesLowSince == null) cyclesLowSince := ?now();
    } else cyclesLowSince := null;
  };

  // On install and on every upgrade: the hints and the index from the state, every duty armed, housekeeping set.
  transient let _hints = rebuildHints();
  // every open pull and every payout the sweep would work, on the schedule and due at once
  transient let _tries = do {
    let n = now();
    for (id in Map.keys(openPulls)) tryAt(id, n, 0);
    for (id in Map.keys(openLegs)) {
      switch (Map.get(legs, Nat.compare, id)) {
        case (?g) { if (legActionable(g)) tryAt(id, n, 0) };
        case null {};
      };
    };
    true;
  };
  transient let _armed = do { housekeepingAt := now() + HOUSEKEEPING_NS; kick<system>(); setWake<system>(nextWake()); true };

  // ── Ingress gate ────────────────────────────────────────────────────────────────────────
  // A query method is not served as an ingress update (it would run replicated, paid by the exchange).
  // Arguments are bounded before anything decodes them: 4,096 bytes, a module piece 1,000,256;
  // governance is not bounded here (its doors check their own arguments). Inter-canister calls do
  // not pass this gate; every door still checks its own inputs.
  system func inspect({
    caller : Principal;
    arg : Blob;
    msg : {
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
      #increaseLiquidity : () -> IncreaseArgs;
      #launcherListToken : () -> LaunchListArg;
      #releaseReservation : () -> Principal;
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
      #removeLiquidity : () -> (Nat, ?Nat, ?Account, ?Blob);
      #collectFees : () -> (Nat, ?Account, ?Blob);
      #takeClaim : () -> (Nat, ?Account, ?Blob);
      #collectShare : () -> (Principal, ?Blob, ?Account);
      #setShareAccount : () -> (Nat, Account);
      #getLaunchers : () -> ();
      #swapsPage : () -> (Nat, ?Nat, Nat);
      #candlesPage : () -> (Nat, H.Period, ?Nat64, Nat);
      #getHistoryInfo : () -> ();
      #getByOp : () -> (Principal, Blob);
      #getReconciliations : () -> ();
      #myShares : () -> (Principal, Nat, Nat);
      #dao_register_launcher : () -> LauncherArg;
      #validate_dao_register_launcher : () -> LauncherArg;
      #dao_remove_launcher : () -> Principal;
      #validate_dao_remove_launcher : () -> Principal;
      #dao_set_position_cap : () -> PositionCapArg;
      #validate_dao_set_position_cap : () -> PositionCapArg;
      #dao_announce_upgrade : () -> UpgradeArg;
      #validate_dao_announce_upgrade : () -> UpgradeArg;
      #dao_open_upgrade_now : () -> UpgradeArg;
      #validate_dao_open_upgrade_now : () -> UpgradeArg;
      #dao_ease_pool_open : () -> S.Change;
      #validate_dao_ease_pool_open : () -> S.Change;
      #getUpgradeNotice : () -> ();
      #positionCap : () -> Principal;
      #lockPosition : () -> (Nat, ?Nat64, ?Blob);
      #offerPosition : () -> (Nat, ?Principal, ?Blob);
      #acceptPosition : () -> (Nat, ?Blob);
      #positionOffer : () -> Nat;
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
      #stateTextPage : () -> (Nat, ?Nat, Nat);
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
      #poolTicksPage : () -> (Nat, Nat, Nat);
      #placeStanding : () -> PlaceArgs;
      #cancelStanding : () -> Nat;
      #execStanding : () -> Nat;
      #getStanding : () -> Nat;
      #listMyStanding : () -> (Principal, Nat, Nat);
      #getAverage : () -> (Nat, ?Nat);
      #poolOpenTerms : () -> (Principal, Principal, Nat);
      #usdValue : () -> (Principal, Nat);
      #getPoolOpenSettings : () -> ();
      #getRoundSettings : () -> ();
      #standingCheck : () -> Nat;
      #standingRing : () -> (Nat, Nat, Nat);
      #standingTrail : () -> (Nat, Bool, Nat);
      #standingQueue : () -> ();
      #standingMeters : () -> ();
      #getStandingSettings : () -> ();
      #getRouteSettings : () -> ();
      #standingFireLog : () -> (Nat, Nat);
      #standingExec : () -> Nat;
      #standingRuns : () -> (Nat, Nat);
      #standingPoolChecks : () -> (Nat, Nat);
      #transfersSending : () -> ();
      #getLedgerModules : () -> ();
      #duplicates : () -> ();
      #ledgerAudits : () -> ();
      #ledgerSendRefusals : () -> ();
      #sweepMeter : () -> ();
      #costMeter : () -> ();
      #getLaunchControl : () -> ();
      #paidRead : () -> PaidRead;
      #paidHistoryRead : () -> HistoryRead;
    };
  }) : Bool {
    switch msg {
      case (#clearOne _ or #settleOne _ or #stopped _ or #getJournal _ or #getPendingSettings _ or #bestRoute _ or #routeCandidates _ or #getRouteSettings _ or #getNextRound _ or #getRound _ or #getLaunch _ or #listLaunches _ or #launchQuoteBuy _ or #launchQuoteSell _ or #launchQuoteOpening _ or #daoBookView _ or #getByOp _ or #swapsPage _ or #candlesPage _ or #getHistoryInfo _ or #getReconciliations _ or #getLaunchers _ or #myShares _ or #getLaunchWasmHash _ or #launchWasmUpload _ or #daoFees _ or #listTokens _ or #getPulls _ or #rowCount _ or #getRow _ or #positionOffer _ or #positionCap _ or #getUpgradeNotice _ or #getCarry _ or #myClaims _ or #getPool _ or #listPools _ or #poolFor _ or #getPosition _ or #myPositions _ or #poolActivity _ or #quote _ or #books _ or #audits _ or #stateTextPage _ or #meters _ or #poolTicks _ or #openWork _ or #getSettings _ or #isPaused _ or #tokenState _ or #listPoolsPage _ or #listLaunchesPage _ or #listTokensPage _ or #booksPage _ or #myClaimsPage _ or #poolTicksPage _ or #execStanding _ or #getStanding _ or #listMyStanding _ or #getAverage _ or #poolOpenTerms _ or #usdValue _ or #getPoolOpenSettings _ or #getRoundSettings _ or #standingCheck _ or #standingRing _ or #standingTrail _ or #standingQueue _ or #standingMeters _ or #getStandingSettings _ or #standingFireLog _ or #standingExec _ or #standingRuns _ or #standingPoolChecks _ or #transfersSending _ or #getLedgerModules _ or #duplicates _ or #ledgerAudits _ or #ledgerSendRefusals _ or #sweepMeter _ or #costMeter _ or #getLaunchControl _) false;
      case (#uploadLaunchWasm _) uploadAdmits(arg.size());
      // user methods: any caller but the anonymous one, at most 4 KB
      case (#swap _ or #cancelOrder _ or #addLiquidity _ or #increaseLiquidity _ or #launcherListToken _ or #releaseReservation _ or #removeLiquidity _ or #collectFees _ or #takeClaim _ or #lockPosition _ or #offerPosition _ or #acceptPosition _ or #collectShare _ or #setShareAccount _ or #mergeClaims _ or #launch _ or #launchBuy _ or #launchSell _ or #collectLaunchFees _ or #placeStanding _ or #cancelStanding _) {
        not Principal.isAnonymous(caller) and arg.size() <= 4_096;
      };
      // maintenance anyone may run; none takes an argument
      // maintenance doors: governance, or anyone while the exchange is behind (work due DOOR_LATE_NS ago has not run);
      // none takes an argument. A refused call costs the exchange nothing.
      case (#activateSettings _ or #runSweep _ or #clearRounds _) arg.size() <= 64 and (isGov(caller) or behind());
      // fee forwarding: also anyone while a forward is due (forwardSec), which one call ends
      case (#forwardDaoFees _) arg.size() <= 64 and (isGov(caller) or forwardDue() or behind());
      // governance's doors and the validators of its proposals
      case (#dao_breaker _ or #dao_fee_settings _ or #dao_launch_wasm _ or #dao_list_token _ or #dao_pause _ or #dao_pay _ or #dao_register_launcher _ or #dao_remove_launcher _ or #dao_set_position_cap _ or #dao_announce_upgrade _ or #dao_open_upgrade_now _ or #dao_ease_pool_open _ or #dao_settings _ or #validate_dao_breaker _ or #validate_dao_fee_settings _ or #validate_dao_launch_wasm _ or #validate_dao_list_token _ or #validate_dao_pause _ or #validate_dao_pay _ or #validate_dao_register_launcher _ or #validate_dao_remove_launcher _ or #validate_dao_set_position_cap _ or #validate_dao_announce_upgrade _ or #validate_dao_open_upgrade_now _ or #validate_dao_ease_pool_open _ or #validate_dao_settings _) isGov(caller);
      // paidRead is for canisters only: users read the queries, which are free
      case (#paidRead _ or #paidHistoryRead _) false;
      // a method without an arm of its own is refused at ingress until it has one (test/py/inspect_lint.py)
      case _ false;
    };
  };
};
