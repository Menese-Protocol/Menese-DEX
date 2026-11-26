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
import Iter "mo:core/Iter";
import Runtime "mo:core/Runtime";
import Prim "mo:⛔";

import P "engine/Pool";
import TM "math/TickMath";
import SP "math/SqrtPriceMath";
import U "math/U256";
import L "Ledger";
import S "Settings";
import R "engine/Round";

persistent actor class Exchange(init : { governance : Principal }) = self {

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

  public type LegState = { #queued; #sending; #unknown; #paid : Nat; #claim : Text; #merged : Nat };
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
  public type RowKind = { #swap : SwapReq; #add : AddReq; #exit : { position : Nat; what : Text } };
  public type Stage = { #pulling; #inRound : Nat; #committed; #refused : Text; #done };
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
  var paused = false;
  var nextId : Nat = 1;
  let tokens = Map.empty<Principal, TokenInfo>();
  let pools = Map.empty<Nat, PoolRec>();
  let pairs = Map.empty<Text, Nat>();
  let positions = Map.empty<Nat, PositionRec>();
  let positionCount = Map.empty<Principal, Nat>();
  let rows = Map.empty<Nat, Row>();
  let pulls = Map.empty<Nat, Pull>();
  let legs = Map.empty<Nat, Leg>();
  let escrow = Map.empty<Principal, Nat>();
  let owed = Map.empty<Principal, Nat>();
  let openPulls = Map.empty<Nat, ()>(); // pull ids not yet credited/failed
  let openLegs = Map.empty<Nat, ()>(); // leg ids not yet paid
  let legsByOwner = Map.empty<Principal, List.List<Nat>>();
  let rounds = Map.empty<Nat, RoundRec>();
  var pendingSettings : ?{ settings : S.Settings; at : Nat64 } = null;
  // instructions of the last message of each kind (gate 5 and gate 11 read these)
  var meterEntry : Nat64 = 0;
  var meterCommit : Nat64 = 0;
  var meterClear : Nat64 = 0;
  var meterClearMax : Nat64 = 0;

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

  /// Lists a token by its ledger canister id (never by ticker). Reads fee, decimals, symbol from the ledger.
  public shared ({ caller }) func listToken(ledger : Principal, minPosition : Nat) : async { #ok; #err : Text } {
    if (not isGov(caller)) return #err("governance only");
    let l = L.actorOf(ledger);
    let (fee, dec, sym) = try {
      let f = await (with timeout = timeoutSec()) l.icrc1_fee();
      let d = await (with timeout = timeoutSec()) l.icrc1_decimals();
      let s = await (with timeout = timeoutSec()) l.icrc1_symbol();
      ignore await (with timeout = timeoutSec()) l.icrc3_get_blocks([{ start = 0; length = 0 }]);
      (f, d, s)
    } catch (e) { return #err("ledger did not answer: " # Error.message(e)) };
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

  public shared ({ caller }) func delistToken(ledger : Principal) : async { #ok; #err : Text } {
    if (not isGov(caller)) return #err("governance only");
    let ?t = Map.get(tokens, Principal.compare, ledger) else return #err("not listed");
    t.delisted := true;
    #ok
  };

  public shared ({ caller }) func setBreaker(ledger : Principal, on : Bool, reason : Text) : async { #ok; #err : Text } {
    if (not isGov(caller)) return #err("governance only");
    let ?t = Map.get(tokens, Principal.compare, ledger) else return #err("not listed");
    t.breaker := on; t.breakerReason := reason;
    #ok
  };

  public shared ({ caller }) func setPaused(p : Bool) : async { #ok; #err : Text } {
    if (not isGov(caller)) return #err("governance only");
    paused := p;
    #ok
  };

  func trip(t : TokenInfo, why : Text) { t.breaker := true; t.breakerReason := why };
  func feeOf(t : Principal) : Nat { switch (Map.get(tokens, Principal.compare, t)) { case (?i) i.fee; case null 0 } };

  // ── Settings: set by governance, checked against the hard bounds, effective after the delay ──

  /// The validator a DAO proposal calls before it can be submitted (same check as the setter).
  public query func validateSettings(s : S.Settings) : async { #Ok : Text; #Err : Text } {
    switch (S.check(s)) { case (?e) #Err(e); case null #Ok(debug_show s) }
  };

  /// Schedules new settings. They take effect `settingsDelaySec` (the current value) from now.
  public shared ({ caller }) func proposeSettings(s : S.Settings) : async { #ok : Nat64; #err : Text } {
    if (not isGov(caller)) return #err("governance only");
    switch (S.check(s)) { case (?e) return #err(e); case null {} };
    let at = now() + Nat64.fromNat(settings.settingsDelaySec * 1_000_000_000);
    pendingSettings := ?{ settings = s; at };
    #ok(at)
  };

  func activateDue() : Bool {
    switch (pendingSettings) {
      case (?ps) {
        if (now() < ps.at) return false;
        settings := ps.settings;
        pendingSettings := null;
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

  func verifyBlock(token : Principal, index : Nat, e : L.Expect) : async* Check {
    let l = L.actorOf(token);
    try {
      let r = await (with timeout = timeoutSec()) l.icrc3_get_blocks([{ start = index; length = 1 }]);
      for (b in r.blocks.values()) { if (b.id == index) return if (L.blockMatches(b.block, e)) #match else #mismatch };
      for (a in r.archived_blocks.values()) {
        let r2 = await (with timeout = timeoutSec()) a.callback(a.args);
        for (b in r2.blocks.values()) { if (b.id == index) return if (L.blockMatches(b.block, e)) #match else #mismatch };
      };
      if (index >= r.log_length) #mismatch else #unknown
    } catch (_) { #unknown }
  };

  /// Looks for our transfer by memo, newest block first, back to `since` (ns). Used once a transfer's
  /// dedupe window has passed, so the ledger can no longer tell us by refusing a repeat.
  func findByMemo(token : Principal, e : L.Expect, since : Nat64) : async* { #found : Nat; #absent; #unknown } {
    let l = L.actorOf(token);
    try {
      let tip = await (with timeout = timeoutSec()) l.icrc3_get_blocks([{ start = 0; length = 0 }]);
      var hi = tip.log_length;
      var scanned = 0;
      while (hi > 0 and scanned < 20_000) {
        let lo = if (hi > 100) hi - 100 : Nat else 0;
        let r = await (with timeout = timeoutSec()) l.icrc3_get_blocks([{ start = lo; length = hi - lo : Nat }]);
        let all = List.fromArray<{ id : Nat; block : L.Value }>(r.blocks);
        for (a in r.archived_blocks.values()) {
          let r2 = await (with timeout = timeoutSec()) a.callback(a.args);
          for (b in r2.blocks.values()) List.add(all, b);
        };
        var oldest : Nat = 2 ** 64;
        for (b in List.values(all)) {
          if (L.blockMatches(b.block, e)) return #found(b.id);
          switch (L.blockTs(b.block)) { case (?t) { if (t < oldest) oldest := t }; case null {} };
        };
        if (oldest + 120_000_000_000 < Nat64.toNat(since)) return #absent;
        scanned += hi - lo;
        hi := lo;
      };
      if (hi == 0) #absent else #unknown
    } catch (_) { #unknown }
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
      switch (await* findByMemo(p.token, pullExpect(p), p.created)) {
        case (#found b) creditPull(p, b);
        case (#absent) failPull(p, "not applied within the dedupe window");
        case (#unknown) {};
      };
      return;
    };
    p.state := #sending; p.attempts += 1; t.inFlight += 1;
    let l = L.actorOf(p.token);
    let args : L.TransferFromArgs = {
      spender_subaccount = null; from = p.from; to = main(); amount = p.amount; fee = null;
      memo = ?L.memo(0x50, p.id); created_at_time = ?p.created;
    };
    let reply = try { #r(await (with timeout = timeoutSec()) l.icrc2_transfer_from(args)) } catch (e) { #x(Error.message(e)) };
    t.inFlight -= 1;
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
        // show no transfer with our memo, while no earlier attempt can still be applied
        let why = debug_show e;
        switch (p.definitive) {
          case (?prev) {
            if (prev != why) { p.definitive := ?why; p.state := #unknown }
            else if (p.doubt) { p.state := #unknown } // the dedupe-window path decides
            else {
              switch (await* findByMemo(p.token, pullExpect(p), p.created)) {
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
      switch (await* findByMemo(g.token, legExpect(g), g.created)) {
        case (#found b) paidLeg(g, b);
        case (#absent) { g.created := now(); g.fee := t.fee; g.definitive := null; g.doubt := false; g.state := #queued };
        case (#unknown) {};
      };
      return;
    };
    if (t.inFlight >= settings.maxInFlightPerToken) return;
    g.state := #sending; g.attempts += 1; t.inFlight += 1;
    let l = L.actorOf(g.token);
    let args : L.TransferArgs = {
      from_subaccount = null; to = g.to; amount = g.amount - g.fee : Nat; fee = ?g.fee;
      memo = ?L.memo(0x4C, g.id); created_at_time = ?g.created;
    };
    let reply = try { #r(await (with timeout = timeoutSec()) l.icrc1_transfer(args)) } catch (e) { #x(Error.message(e)) };
    t.inFlight -= 1;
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
              // the same refusal twice: believed only if the ledger's blocks show no transfer with our memo
              switch (await* findByMemo(g.token, legExpect(g), g.created)) {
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
        for (pid in r.pulls.values()) { let p = pullOf(pid); if (p.state == #queued or p.state == #unknown) await* pullOnce(p) };
        var waiting = false;
        for (pid in r.pulls.values()) { switch (pullOf(pid).state) { case (#credited _ or #failed _) {}; case _ waiting := true } };
        if (not waiting) commit(r); // synchronous, after the last await
      };
      if (r.stage != #pulling) {
        for (lid in r.legs.values()) {
          switch (Map.get(legs, Nat.compare, lid)) { case (?g) { if (g.state == #queued or g.state == #unknown) await* payOnce(g) }; case null {} };
        };
        var open = false;
        for (lid in r.legs.values()) { switch (Map.get(legs, Nat.compare, lid)) { case (?g) { switch (g.state) { case (#paid _ or #claim _) {}; case _ open := true } }; case null {} } };
        if (not open and r.stage == #committed) r.stage := #done;
      };
    } catch (e) { r.result := "advance: " # Error.message(e) };
    r.busyUntil := 0;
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
      for ((tok, amt) in credited.values()) { subFrom(escrow, tok, amt); addLeg(r, tok, r.caller, { owner = r.caller; subaccount = null }, amt, "refund") };
      r.stage := #refused(why);
    };
    if (not allOk) { refundAll("payment did not arrive"); return };
    switch (r.kind) {
      case (#swap(q)) commitSwap(r, q, refundAll);
      case (#add(q)) commitAdd(r, q, refundAll);
      case (#exit _) { r.stage := #committed };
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
      let ?rec = Map.get(pools, Nat.compare, pid) else return #err("no pool " # Nat.toText(pid));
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

  func commitSwap(r : Row, q : SwapReq, refundAll : Text -> ()) {
    if (paused) return refundAll("trading paused");
    if (now() > q.deadline) return refundAll("deadline passed");
    for (pid in q.route.values()) {
      switch (Map.get(pools, Nat.compare, pid)) {
        case (?rec) { switch (tokenOpen(rec.token0), tokenOpen(rec.token1)) { case (null, null) {}; case (?e, _) return refundAll(e); case (_, ?e) return refundAll(e) } };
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
        // a large order, or an instant swap past the open round's band, joins its first pool's round
        if (isLarge(hops)) {
          switch (joinRound(r, hops[0].rec.pool)) { case (?e) return refundAll(e); case null {} };
          meterCommit := Prim.performanceCounter(0);
          return;
        };
        if (out < q.minOut) return refundAll("output below your minimum");
        for (h in hops.values()) {
          let reserveOut = if (h.plan.zeroForOne) h.rec.pool.reserve1 else h.rec.pool.reserve0;
          if (P.planOut(h.plan) > reserveOut) return refundAll("pool reserves short");
          let reserveIn = if (h.plan.zeroForOne) h.rec.pool.reserve0 else h.rec.pool.reserve1;
          if (reserveIn + P.planIn(h.plan) >= P.RESERVE_CAP) return refundAll("pool at its reserve cap");
        };
        // all checks passed: write everything
        for (h in hops.values()) { if (not P.applySwap(h.rec.pool, h.plan)) Runtime.trap("apply after check") };
        subFrom(escrow, q.tokenIn, q.amountIn);
        addLeg(r, q.tokenOut, r.caller, q.to, out, "swap output");
        for ((tok, amt) in leftovers.values()) {
          // unused input of the first hop is still escrow; unused intermediate output came out of a pool
          addLeg(r, tok, r.caller, { owner = r.caller; subaccount = null }, amt, "unfilled part");
        };
        r.result := "out " # Nat.toText(out);
        r.stage := #committed;
        meterCommit := Prim.performanceCounter(0);
      };
    };
  };

  /// Price move in basis points between two sqrt prices (price = sqrt^2).
  func moveBps(a : Nat, b : Nat) : Nat {
    let pa = a * a;
    let pb = b * b;
    if (pa == 0) return 10_000;
    ((if (pb > pa) pb - pa else pa - pb : Nat) * 10_000) / pa
  };

  /// Large: the first pool's price moves more than largeOrderBps. Also sent to the round: an instant
  /// swap that would take any pool on its route further than instantCapBps from that pool's open
  /// round's opening price.
  func isLarge(hops : [Hop]) : Bool {
    let h0 = hops[0];
    if (moveBps(h0.rec.pool.sqrtPriceX96, h0.plan.sqrtPriceX96) > settings.largeOrderBps) return true;
    for (h in hops.values()) {
      switch (Map.get(rounds, Nat.compare, h.rec.pool.id)) {
        case (?rd) { if (moveBps(rd.openSqrt, h.plan.sqrtPriceX96) > settings.instantCapBps) return true };
        case null {};
      };
    };
    false
  };

  func joinRound(r : Row, p : P.Pool) : ?Text {
    let rd = switch (Map.get(rounds, Nat.compare, p.id)) {
      case (?x) x;
      case null {
        let x : RoundRec = { pool = p.id; openSqrt = p.sqrtPriceX96; dueAt = now() + Nat64.fromNat(settings.roundSec * 1_000_000_000); orders = List.empty<Nat>() };
        Map.add(rounds, Nat.compare, p.id, x);
        x
      };
    };
    if (List.size(rd.orders) >= settings.maxOrdersPerRound) return ?"the next round is full, try again after it clears";
    List.add(rd.orders, r.id);
    r.stage := #inRound(p.id);
    r.result := "in the round of pool " # Nat.toText(p.id) # ", clears at " # Nat64.toText(rd.dueAt);
    null
  };

  public type SwapArgs = {
    tokenIn : Principal; amountIn : Nat; route : [Nat]; tokenOut : Principal; minOut : Nat;
    sqrtPriceLimitX96 : ?Nat; deadlineSec : ?Nat; to : ?Account; fromSubaccount : ?Blob;
  };
  public type Receipt = { row : Nat; stage : Text; result : Text; legs : [LegView] };
  public type LegView = { id : Nat; token : Principal; amount : Nat; to : Account; state : Text; why : Text };

  public shared ({ caller }) func swap(a : SwapArgs) : async { #ok : Receipt; #err : Text } {
    if (paused) return #err("trading paused");
    if (a.amountIn == 0) return #err("amount is zero");
    switch (tokenOpen(a.tokenIn)) { case (?e) return #err(e); case null {} };
    switch (tokenOpen(a.tokenOut)) { case (?e) return #err(e); case null {} };
    // the route: the one given, or the best one found now (fixed in the row; re-planned at commit)
    let route = if (a.route.size() > 0) a.route else {
      switch (best(a.tokenIn, a.amountIn, a.tokenOut)) { case (?(rt, _)) rt; case null return #err("no route") }
    };
    // plan first (pure), so a request that cannot work never pulls anything
    switch (planRoute(a.tokenIn, a.amountIn, route, a.sqrtPriceLimitX96)) {
      case (#err e) return #err(e);
      case (#ok((hops, out, _))) {
        if (hops[hops.size() - 1].tokenOut != a.tokenOut) return #err("route ends in another token");
        if (out == 0) return #err("nothing to fill at this price");
        if (out < a.minOut and not isLarge(hops)) return #err("output below your minimum (quote " # Nat.toText(out) # ")");
      };
    };
    meterEntry := Prim.performanceCounter(0);
    let ?t = Map.get(tokens, Principal.compare, a.tokenIn) else return #err("token not listed");
    if (t.inFlight >= settings.maxInFlightPerToken) return #err("token busy, try again");
    let deadline = now() + Nat64.fromNat(Nat.min(switch (a.deadlineSec) { case (?d) d; case null settings.defaultDeadlineSec }, 86_400) * 1_000_000_000);
    let r = newRow(caller, #swap({
      tokenIn = a.tokenIn; amountIn = a.amountIn; route; tokenOut = a.tokenOut; minOut = a.minOut;
      sqrtPriceLimitX96 = a.sqrtPriceLimitX96; deadline; to = switch (a.to) { case (?x) x; case null { { owner = caller; subaccount = null } } };
    }));
    ignore newPull(r, a.tokenIn, { owner = caller; subaccount = a.fromSubaccount }, a.amountIn);
    await* advance(r);
    #ok(receipt(r))
  };

  // ── Routing: every path of at most three pools through the hub tokens ────────────

  let ALL_FEES : [Nat] = [500, 3000, 10000];

  func poolsBetween(a : Principal, b : Principal) : [Nat] {
    let (x, y) = if (Principal.compare(a, b) == #less) (a, b) else (b, a);
    Array.filterMap<Nat, Nat>(ALL_FEES, func(f) { Map.get(pairs, Text.compare, pairKey(x, y, f)) })
  };

  /// Candidate routes in a fixed order: direct, one hub, two hubs.
  func candidates(tin : Principal, tout : Principal) : [[Nat]] {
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
    switch (best(tokenIn, amountIn, tokenOut)) { case (?(rt, o)) ?{ route = rt; out = o }; case null null }
  };
  public query func routeCandidates(tokenIn : Principal, tokenOut : Principal) : async [[Nat]] { candidates(tokenIn, tokenOut) };

  // ── Batch rounds ────────────────────────────────────────────────────────────────────

  /// Cancel a large order before its round clears; the input comes back through the journal.
  /// An exit: no pause check.
  public shared ({ caller }) func cancelOrder(row : Nat) : async { #ok : Receipt; #err : Text } {
    let ?r = Map.get(rows, Nat.compare, row) else return #err("no order");
    if (r.caller != caller) return #err("not your order");
    let pid = switch (r.stage) { case (#inRound p) p; case _ return #err("not waiting in a round") };
    let #swap(q) = r.kind else return #err("not a swap");
    switch (Map.get(rounds, Nat.compare, pid)) {
      case (?rd) {
        let rest = List.filter<Nat>(rd.orders, func(id) { id != row });
        List.clear(rd.orders);
        for (id in List.values(rest)) List.add(rd.orders, id);
      };
      case null {};
    };
    subFrom(escrow, q.tokenIn, q.amountIn);
    addLeg(r, q.tokenIn, r.caller, { owner = r.caller; subaccount = null }, q.amountIn, "refund");
    r.stage := #refused("cancelled");
    await* advance(r);
    #ok(receipt(r))
  };

  /// The smallest output an order accepts in a round: its minimum, at least 1, and, when it gave a price
  /// limit, the amount its input buys at that price (checked on the first pool's output).
  func roundFloor(q : SwapReq, zeroForOne : Bool) : Nat {
    switch (q.sqrtPriceLimitX96) {
      case (?l) {
        let lim = if (zeroForOne) (q.amountIn * l * l) / (U.Q96 * U.Q96) else (q.amountIn * U.Q96 * U.Q96) / (l * l);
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

  type Live = { r : Row; q : SwapReq; z : Bool };

  /// Clears one pool's round in one synchronous step.
  func clearRound(pid : Nat) {
    let ?rd = Map.get(rounds, Nat.compare, pid) else return;
    if (paused) return; // orders wait; cancelling stays open
    Map.remove(rounds, Nat.compare, pid);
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
                  case null { if (now() > q.deadline) List.add(refunds, (r, q, "deadline passed")) else List.add(live, { r; q; z }) };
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
      let res = R.solve(p, Array.map<Live, R.Order>(arr, func(o) { { id = o.r.id; zeroForOne = o.z; gross = o.q.amountIn } }), settings.tickCap);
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
        let floor = roundFloor(o.q, o.z);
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
        if (not ok or fin < Nat.max(o.q.minOut, 1)) List.add(failing, o.r.id);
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
    for ((r, q, why) in List.values(refunds)) {
      subFrom(escrow, q.tokenIn, q.amountIn);
      addLeg(r, q.tokenIn, r.caller, { owner = r.caller; subaccount = null }, q.amountIn, "refund");
      r.stage := #refused(why);
    };
    switch result {
      case null {};
      case (?(res, finals, leg)) {
        let arr = List.toArray(live);
        for (o in arr.values()) subFrom(escrow, o.q.tokenIn, o.q.amountIn);
        P.addFees(p, res.zeroIn, res.feeA);
        P.addFees(p, not res.zeroIn, res.feeB);
        switch (leg) { case (#leg pl) { if (not P.applySwap(p, pl)) Runtime.trap("round leg after check") }; case (#none or #bad) {} };
        P.addFees(p, res.zeroIn, res.dustA);
        P.addFees(p, not res.zeroIn, res.dustB);
        var k = 0;
        for (o in arr.values()) {
          let fl = res.fills[k];
          let (fin0, _) = finals[k];
          let mid = if (o.z) rec.token1 else rec.token0;
          if (fl.refund > 0) addLeg(o.r, o.q.tokenIn, o.r.caller, { owner = o.r.caller; subaccount = null }, fl.refund, "unfilled part");
          var fin = fl.out;
          if (o.q.route.size() > 1) {
            switch (tail(mid, fl.out, Array.sliceToArray<Nat>(o.q.route, 1, o.q.route.size()), func(id) { switch (Map.get(pools, Nat.compare, id)) { case (?x) ?x.pool; case null null } }, P.applySwap)) {
              case (?(f, left)) {
                fin := f;
                for ((t, a) in left.values()) addLeg(o.r, t, o.r.caller, { owner = o.r.caller; subaccount = null }, a, "unfilled part");
              };
              case null Runtime.trap("round route after check");
            };
            if (fin != fin0) Runtime.trap("round route differs from its check");
          };
          addLeg(o.r, o.q.tokenOut, o.r.caller, o.q.to, fin, "swap output");
          o.r.result := "round rate " # Nat.toText(res.rNum) # "/" # Nat.toText(res.rDen) # ", out " # Nat.toText(fin);
          o.r.stage := #committed;
          k += 1;
        };
      };
    };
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

  /// Clears every due round, in pool id order, in this one message.
  func clearDue() {
    let due = List.empty<Nat>();
    for ((pid, rd) in Map.entries(rounds)) { if (rd.dueAt <= now()) List.add(due, pid) };
    for (pid in List.values(due)) clearRound(pid);
  };

  func roundTimer() : async () { clearDue() };
  public func clearRounds() : async () { clearDue() };

  public type RoundView = { pool : Nat; openSqrt : Nat; dueAt : Nat64; orders : [Nat] };
  public query func getRound(pid : Nat) : async ?RoundView {
    switch (Map.get(rounds, Nat.compare, pid)) { case (?rd) ?{ pool = rd.pool; openSqrt = rd.openSqrt; dueAt = rd.dueAt; orders = List.toArray(rd.orders) }; case null null }
  };

  // ── Liquidity ──────────────────────────────────────────────────────────────────────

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
    let count = switch (Map.get(positionCount, Principal.compare, owner)) { case (?c) c; case null 0 };
    if (count >= settings.maxPositionsPerOwner) return #err("too many positions");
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
    let count = switch (Map.get(positionCount, Principal.compare, r.caller)) { case (?c) c; case null 0 };
    let posId = newId();
    switch (P.mint(p, posId, q.lower, q.upper, liq)) {
      case (#err e) return refundAll("mint: " # e);
      case (#ok((a0, a1))) {
        if (fresh) {
          Map.add(pools, Nat.compare, p.id, rec);
          Map.add(pairs, Text.compare, pairKey(rec.token0, rec.token1, p.fee), p.id);
        };
        Map.add(positions, Nat.compare, posId, { owner = r.caller; pool = p.id; locked = false });
        Map.add(positionCount, Principal.compare, r.caller, count + 1);
        subFrom(escrow, rec.token0, q.amount0);
        subFrom(escrow, rec.token1, q.amount1);
        addLeg(r, rec.token0, r.caller, { owner = r.caller; subaccount = null }, q.amount0 - a0 : Nat, "unused deposit");
        addLeg(r, rec.token1, r.caller, { owner = r.caller; subaccount = null }, q.amount1 - a1 : Nat, "unused deposit");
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
    if (paused) return #err("deposits paused");
    let (t0, t1, open) = switch (a.pool, a.open) {
      case (?pid, _) { let ?rec = Map.get(pools, Nat.compare, pid) else return #err("no pool"); (rec.token0, rec.token1, null) };
      case (null, ?o) {
        if (o.tokenA == o.tokenB) return #err("same token");
        let (x, y) = if (Principal.compare(o.tokenA, o.tokenB) == #less) (o.tokenA, o.tokenB) else (o.tokenB, o.tokenA);
        if (not S.hasTier(settings, o.fee)) return #err("fee level not open");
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
    let deadline = now() + Nat64.fromNat(Nat.min(switch (a.deadlineSec) { case (?d) d; case null settings.defaultDeadlineSec }, 86_400) * 1_000_000_000);
    let r = newRow(caller, #add({ pool = a.pool; open; lower = a.lower; upper = a.upper; amount0 = a.amount0; amount1 = a.amount1; minLiquidity = a.minLiquidity; deadline }));
    let from = { owner = caller; subaccount = a.fromSubaccount };
    if (a.amount0 > 0) ignore newPull(r, t0, from, a.amount0);
    if (a.amount1 > 0) ignore newPull(r, t1, from, a.amount1);
    await* advance(r);
    #ok(receipt(r))
  };

  // ── Exits: no pause check, no breaker check ────────────────────────────────────────

  /// Remove liquidity (all of it when `liquidity` is null) and collect everything owed.
  public shared ({ caller }) func removeLiquidity(position : Nat, liquidity : ?Nat, to : ?Account) : async { #ok : Receipt; #err : Text } {
    let ?pr = Map.get(positions, Nat.compare, position) else return #err("no position");
    if (pr.owner != caller) return #err("not your position");
    if (pr.locked) return #err("locked position: liquidity cannot be removed by anyone");
    let ?rec = Map.get(pools, Nat.compare, pr.pool) else return #err("no pool");
    let ?q = Map.get(rec.pool.positions, Nat.compare, position) else return #err("no position");
    let amt = switch liquidity { case (?l) Nat.min(l, q.liquidity); case null q.liquidity };
    let r = newRow(caller, #exit({ position; what = "remove" }));
    let dest = switch to { case (?x) x; case null { { owner = caller; subaccount = null } } };
    if (amt > 0 or q.liquidity > 0) {
      switch (P.burn(rec.pool, position, amt)) { case (#err e) return #err("burn: " # e); case (#ok _) {} };
    };
    switch (P.collect(rec.pool, position, U.MAX_U128, U.MAX_U128)) {
      case (#err e) return #err("collect: " # e);
      case (#ok((c0, c1))) {
        addLeg(r, rec.token0, caller, dest, c0, "withdrawal");
        addLeg(r, rec.token1, caller, dest, c1, "withdrawal");
      };
    };
    P.dropIfEmpty(rec.pool, position);
    if (Map.get(rec.pool.positions, Nat.compare, position) == null) {
      Map.remove(positions, Nat.compare, position);
      switch (Map.get(positionCount, Principal.compare, caller)) { case (?c) { if (c > 0) Map.add(positionCount, Principal.compare, caller, c - 1 : Nat) }; case null {} };
    };
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r))
  };

  /// Collect the fees a position has earned, leaving its liquidity in place.
  public shared ({ caller }) func collectFees(position : Nat, to : ?Account) : async { #ok : Receipt; #err : Text } {
    let ?pr = Map.get(positions, Nat.compare, position) else return #err("no position");
    if (pr.owner != caller) return #err("not your position");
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
      case (#ok((c0, c1))) { addLeg(r, rec.token0, caller, dest, c0, "fees"); addLeg(r, rec.token1, caller, dest, c1, "fees") };
    };
    r.stage := #committed;
    await* advance(r);
    #ok(receipt(r))
  };

  /// Take a claim (a payout that was not delivered) to any account. Only claims proven undelivered
  /// can be redirected; an attempt whose outcome is still unknown is first resolved.
  public shared ({ caller }) func takeClaim(leg : Nat, to : ?Account) : async { #ok : LegView; #err : Text } {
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
      case (#sending or #unknown) {};
    };
    await* payOnce(g);
    #ok(legView(g))
  };

  /// Merge all of the caller's undelivered claims in one token into one payout.
  public shared ({ caller }) func mergeClaims(token : Principal, to : ?Account) : async { #ok : LegView; #err : Text } {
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
    try {
      var n = 0;
      let pullIds = Iter.toArray(Map.keys(openPulls));
      let legIds = Iter.toArray(Map.keys(openLegs));
      for (pid in pullIds.values()) {
        if (n < 50) {
          switch (Map.get(pulls, Nat.compare, pid)) { case (?p) { switch (Map.get(rows, Nat.compare, p.row)) { case (?r) { await* advance(r); n += 1 }; case null {} } }; case null {} };
        };
      };
      for (lid in legIds.values()) {
        if (n < 100) {
          switch (Map.get(legs, Nat.compare, lid)) {
            case (?g) {
              switch (g.state) {
                case (#queued or #unknown) { await* payOnce(g); n += 1; settle(g.row) };
                case (#claim why) {
                  if (why != "below the ledger fee" and g.attempts < settings.claimAutoRetries) { g.created := now(); g.definitive := null; g.state := #queued; await* payOnce(g); n += 1; settle(g.row) };
                };
                case _ {};
              };
            };
            case null {};
          };
        };
      };
    } catch (_) {};
    sweepingUntil := 0;
  };

  func settle(rowId : Nat) {
    switch (Map.get(rows, Nat.compare, rowId)) {
      case (?r) {
        if (r.stage == #committed) {
          var open = false;
          for (lid in r.legs.values()) { switch (Map.get(legs, Nat.compare, lid)) { case (?g) { switch (g.state) { case (#paid _ or #claim _) {}; case _ open := true } }; case null {} } };
          if (not open) r.stage := #done;
        };
      };
      case null {};
    }
  };

  /// Re-armed on every install and upgrade (timers do not survive an upgrade).
  transient let _sweeper = Timer.recurringTimer<system>(#seconds 5, sweep);
  transient let _rounds = Timer.recurringTimer<system>(#seconds 1, roundTimer);

  public func runSweep() : async () { await sweep() };

  // ── Views ──────────────────────────────────────────────────────────────────────────

  func stageText(s : Stage) : Text { switch s { case (#pulling) "pulling"; case (#inRound p) "in round " # Nat.toText(p); case (#committed) "committed"; case (#refused w) "refused: " # w; case (#done) "done" } };
  func legState(s : LegState) : Text { switch s { case (#queued) "queued"; case (#sending) "sending"; case (#unknown) "unknown"; case (#paid b) "paid " # Nat.toText(b); case (#claim w) "claim: " # w; case (#merged l) "merged into " # Nat.toText(l) } };
  func legView(g : Leg) : LegView { { id = g.id; token = g.token; amount = g.amount; to = g.to; state = legState(g.state); why = g.why } };
  func receipt(r : Row) : Receipt {
    let ls = Array.filterMap<Nat, LegView>(r.legs, func(id) { switch (Map.get(legs, Nat.compare, id)) { case (?g) ?legView(g); case null null } });
    { row = r.id; stage = stageText(r.stage); result = r.result; legs = ls }
  };

  public type PullView = { id : Nat; token : Principal; from : Account; amount : Nat; state : Text };
  public query func getPulls(row : Nat) : async [PullView] {
    let ?r = Map.get(rows, Nat.compare, row) else return [];
    Array.map<Nat, PullView>(r.pulls, func(id) {
      let p = pullOf(id);
      { id; token = p.token; from = p.from; amount = p.amount;
        state = switch (p.state) { case (#queued) "queued"; case (#sending) "sending"; case (#unknown) "unknown"; case (#credited b) "credited " # Nat.toText(b); case (#failed w) "failed: " # w } }
    })
  };
  public query func rowCount() : async Nat { nextId };

  public query func getRow(id : Nat) : async ?Receipt { switch (Map.get(rows, Nat.compare, id)) { case (?r) ?receipt(r); case null null } };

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
  public query func getPool(id : Nat) : async ?PoolView { switch (Map.get(pools, Nat.compare, id)) { case (?x) ?poolView(x); case null null } };
  public query func listPools() : async [PoolView] { Iter.toArray(Iter.map<PoolRec, PoolView>(Map.values(pools), poolView)) };
  public query func poolFor(tokenA : Principal, tokenB : Principal, fee : Nat) : async ?Nat {
    let (x, y) = if (Principal.compare(tokenA, tokenB) == #less) (tokenA, tokenB) else (tokenB, tokenA);
    Map.get(pairs, Text.compare, pairKey(x, y, fee))
  };

  /// owed: credited to the position; earned: what a collection could take now (owed plus fees since its last update)
  public type PositionView = { id : Nat; owner : Principal; pool : Nat; lower : Int; upper : Int; liquidity : Nat; owed0 : Nat; owed1 : Nat; earned0 : Nat; earned1 : Nat; locked : Bool };
  public query func getPosition(id : Nat) : async ?PositionView {
    let ?pr = Map.get(positions, Nat.compare, id) else return null;
    let ?rec = Map.get(pools, Nat.compare, pr.pool) else return null;
    let ?q = Map.get(rec.pool.positions, Nat.compare, id) else return null;
    let (earned0, earned1) = P.earned(rec.pool, id);
    ?{ id; owner = pr.owner; pool = pr.pool; lower = q.lower; upper = q.upper; liquidity = q.liquidity; owed0 = q.owed0; owed1 = q.owed1; earned0; earned1; locked = pr.locked }
  };

  public type Quote = { out : Nat; hops : [{ pool : Nat; amountIn : Nat; amountOut : Nat; sqrtPriceAfter : Nat; ticksCrossed : Nat; capped : Bool }]; unfilled : [(Principal, Nat)] };
  public query func quote(tokenIn : Principal, amountIn : Nat, route : [Nat], sqrtPriceLimitX96 : ?Nat) : async { #ok : Quote; #err : Text } {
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
    s
  };

  public query func meters() : async { entry : Nat64; commit : Nat64; clear : Nat64; clearMax : Nat64 } {
    { entry = meterEntry; commit = meterCommit; clear = meterClear; clearMax = meterClearMax }
  };

  /// Initialized ticks of a pool with their net liquidity (the second implementations replay swaps from these).
  public query func poolTicks(pid : Nat) : async [(Int, Int)] {
    let ?x = Map.get(pools, Nat.compare, pid) else return [];
    Iter.toArray(Iter.map<(Int, P.TickInfo), (Int, Int)>(Map.entries(x.pool.ticks), func((t, i)) { (t, i.net) }))
  };

  public query func openWork() : async { pulls : Nat; legs : Nat } { { pulls = Map.size(openPulls); legs = Map.size(openLegs) } };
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
    sweepingUntil := 0;
    true
  };
  transient let _recovered = recover();
};
