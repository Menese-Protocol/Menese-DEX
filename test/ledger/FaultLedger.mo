/// FaultLedger.mo: ICRC-1/2/3 test ledger with scripted faults at every reply.
///
/// Pattern from Tachyon's FlakyLedger (core/fixtures/ledger), extended: besides failing a call it can
/// reject before applying, apply and then reject (outcome unknown to the caller), apply and then
/// reply with an error, reply Ok without applying, reply with a false Duplicate, hold a call open
/// for a number of rounds, or stay stuck. The ledger state itself is always honest, so ICRC-3
/// blocks tell the truth: that is what the exchange checks replies against.

import Map "mo:core/Map";
import List "mo:core/List";
import Blob "mo:core/Blob";
import Nat "mo:core/Nat";
import Nat8 "mo:core/Nat8";
import Nat64 "mo:core/Nat64";
import Int "mo:core/Int";
import Time "mo:core/Time";
import Principal "mo:core/Principal";
import Runtime "mo:core/Runtime";
import Array "mo:core/Array";
import Text "mo:core/Text";
import Iter "mo:core/Iter";

persistent actor class FaultLedger(init : { symbol : Text; decimals : Nat8; fee : Nat; minter : Principal; initial : [(Principal, Nat)] }) = self {

  public type Account = { owner : Principal; subaccount : ?Blob };
  public type TransferArgs = { from_subaccount : ?Blob; to : Account; amount : Nat; fee : ?Nat; memo : ?Blob; created_at_time : ?Nat64 };
  public type TransferError = {
    #BadFee : { expected_fee : Nat }; #BadBurn : { min_burn_amount : Nat }; #InsufficientFunds : { balance : Nat };
    #TooOld; #CreatedInFuture : { ledger_time : Nat64 }; #Duplicate : { duplicate_of : Nat };
    #TemporarilyUnavailable; #GenericError : { error_code : Nat; message : Text };
  };
  public type ApproveArgs = { from_subaccount : ?Blob; spender : Account; amount : Nat; expected_allowance : ?Nat; expires_at : ?Nat64; fee : ?Nat; memo : ?Blob; created_at_time : ?Nat64 };
  public type ApproveError = {
    #BadFee : { expected_fee : Nat }; #InsufficientFunds : { balance : Nat }; #AllowanceChanged : { current_allowance : Nat };
    #Expired : { ledger_time : Nat64 }; #TooOld; #CreatedInFuture : { ledger_time : Nat64 }; #Duplicate : { duplicate_of : Nat };
    #TemporarilyUnavailable; #GenericError : { error_code : Nat; message : Text };
  };
  public type TransferFromArgs = { spender_subaccount : ?Blob; from : Account; to : Account; amount : Nat; fee : ?Nat; memo : ?Blob; created_at_time : ?Nat64 };
  public type TransferFromError = {
    #BadFee : { expected_fee : Nat }; #BadBurn : { min_burn_amount : Nat }; #InsufficientFunds : { balance : Nat };
    #InsufficientAllowance : { allowance : Nat }; #TooOld; #CreatedInFuture : { ledger_time : Nat64 }; #Duplicate : { duplicate_of : Nat };
    #TemporarilyUnavailable; #GenericError : { error_code : Nat; message : Text };
  };
  public type Value = { #Blob : Blob; #Text : Text; #Nat : Nat; #Int : Int; #Array : [Value]; #Map : [(Text, Value)] };
  public type GetBlocksArgs = [{ start : Nat; length : Nat }];
  public type GetBlocksResult = { log_length : Nat; blocks : [{ id : Nat; block : Value }]; archived_blocks : [{ args : GetBlocksArgs; callback : shared query GetBlocksArgs -> async GetBlocksResult }] };

  /// #applyThenHold(g): apply, then hold the reply until gate g opens. #errGeneric: refuse without applying.
  /// #applyThenFalseErr: apply, then answer InsufficientFunds (a lie).
  public type Mode = { #none; #rejectBefore; #applyThenReject; #applyThenErr; #okWithoutApply; #dupLie; #errBusy; #delay : Nat; #hold : Text;
    #applyThenHold : Text; #errGeneric; #applyThenFalseErr };

  type Block = { btype : Text; from : ?Account; to : ?Account; spender : ?Account; amt : Nat; fee : ?Nat; memo : ?Blob; created : ?Nat64; ts : Nat64 };

  let TX_WINDOW : Nat64 = 86_400_000_000_000;
  let DRIFT : Nat64 = 60_000_000_000;
  let ZERO32 : Blob = Blob.fromArray(Array.repeat<Nat8>(0, 32));

  let balances = Map.empty<Blob, Nat>();
  let allowances = Map.empty<Blob, { amount : Nat; expires_at : ?Nat64 }>();
  let blocks = List.empty<Block>();
  let dedup = Map.empty<Text, (Nat, Nat64)>();
  var dedupOn = true;
  public func setDedup(on : Bool) : async () { dedupOn := on };
  let scripts = Map.empty<Text, List.List<Mode>>();
  var randomSeed : Nat = 0;
  var randomPermille : Nat = 0;
  var randomModes : [Mode] = [];
  var randomMethods : [Text] = [];
  var stuck = false;
  let calls = Map.empty<Text, Nat>();

  func now() : Nat64 { Nat64.fromNat(Int.abs(Time.now())) };

  func key(a : Account) : Blob {
    let sub = switch (a.subaccount) { case (?s) s; case null ZERO32 };
    Blob.fromArray(Array.concat(Blob.toArray(Principal.toBlob(a.owner)), Array.concat([Nat8.fromNat(255)], Blob.toArray(sub))))
  };
  func bal(a : Account) : Nat { switch (Map.get(balances, Blob.compare, key(a))) { case (?b) b; case null 0 } };
  func setBal(a : Account, v : Nat) { if (v == 0) Map.remove(balances, Blob.compare, key(a)) else Map.add(balances, Blob.compare, key(a), v) };
  func isMinter(a : Account) : Bool { a.owner == init.minter and (a.subaccount == null or a.subaccount == ?ZERO32) };

  for ((p, v) in init.initial.values()) { setBal({ owner = p; subaccount = null }, v) };

  // ── fault control (test only) ────────────────────────────────────────────────────
  public func setFaults(method : Text, modes : [Mode]) : async () {
    let l = List.empty<Mode>();
    for (m in modes.values()) List.add(l, m);
    Map.add(scripts, Text.compare, method, l);
  };
  public func setRandomFaults(seed : Nat, permille : Nat, modes : [Mode], methods : [Text]) : async () {
    randomSeed := seed; randomPermille := permille; randomModes := modes; randomMethods := methods;
  };
  public func setStuck(s : Bool) : async () { stuck := s };
  /// A call scripted with #hold(g) waits, before it applies anything, until gate g is opened.
  transient let gates = Map.empty<Text, Bool>();
  public func setGate(g : Text, open : Bool) : async () { Map.add(gates, Text.compare, g, open) };
  func gateOpen(g : Text) : Bool { switch (Map.get(gates, Text.compare, g)) { case (?o) o; case null true } };
  public func tick() : async () {};
  public query func callCount(method : Text) : async Nat { switch (Map.get(calls, Text.compare, method)) { case (?n) n; case null 0 } };
  public func mint(to : Account, amount : Nat) : async Nat { setBal(to, bal(to) + amount); push({ btype = "1mint"; from = null; to = ?to; spender = null; amt = amount; fee = null; memo = null; created = null; ts = now() }) };

  func nextMode(method : Text) : Mode {
    Map.add(calls, Text.compare, method, (switch (Map.get(calls, Text.compare, method)) { case (?n) n; case null 0 }) + 1);
    switch (Map.get(scripts, Text.compare, method)) {
      case (?l) {
        if (List.size(l) > 0) {
          let m = List.at(l, 0);
          let rest = List.empty<Mode>();
          var i = 1;
          while (i < List.size(l)) { List.add(rest, List.at(l, i)); i += 1 };
          Map.add(scripts, Text.compare, method, rest);
          return m;
        };
      };
      case null {};
    };
    if (randomPermille > 0 and randomModes.size() > 0 and Array.find<Text>(randomMethods, func(x) { x == method }) != null) {
      randomSeed := (randomSeed * 6364136223846793005 + 1442695040888963407) % 18446744073709551616;
      let r = (randomSeed / 65536) % 1000;
      if (r < randomPermille) {
        randomSeed := (randomSeed * 6364136223846793005 + 1442695040888963407) % 18446744073709551616;
        return randomModes[(randomSeed / 65536) % randomModes.size()];
      };
    };
    #none
  };

  func push(b : Block) : Nat { List.add(blocks, b); List.size(blocks) - 1 };

  func before(m : Mode) : async () {
    while (stuck) { await tick() };
    switch m {
      case (#rejectBefore) Runtime.trap("injected: reject before apply");
      case (#delay n) { var i = 0; while (i < n) { await tick(); i += 1 } };
      case (#hold g) { while (not gateOpen(g)) { await tick() } };
      case _ {};
    }
  };

  func dedupCheck(id : Text, created : ?Nat64) : { #ok; #TooOld; #InFuture : Nat64; #Dup : Nat } {
    let n = now();
    switch created {
      case null #ok;
      case (?t) {
        if (t + TX_WINDOW + DRIFT < n) return #TooOld;
        if (t > n + DRIFT) return #InFuture(n);
        if (not dedupOn) return #ok; // setDedup(false): a ledger that applies a repeat as a new transfer
        switch (Map.get(dedup, Text.compare, id)) { case (?(i, _)) #Dup(i); case null #ok };
      };
    }
  };

  // ── ICRC-1 ─────────────────────────────────────────────────────────────────────────
  // concurrency and calls per memo (test only): transfers inside this ledger at once, the most seen, and how many
  // calls each memo has had (docs/TESTS.md, 4-4 and 4-6)
  transient var inside = 0;
  transient var insideMax = 0;
  let memoCalls = Map.empty<Blob, Nat>();
  transient let insideMemo = Map.empty<Blob, Nat>();
  let insideMemoMax = Map.empty<Blob, Nat>();
  func leave(memo : ?Blob) {
    inside -= 1;
    switch memo { case (?k) { switch (Map.get(insideMemo, Blob.compare, k)) { case (?n) { if (n > 0) Map.add(insideMemo, Blob.compare, k, n - 1 : Nat) }; case null {} } }; case null {} };
  };
  /// the most calls with this memo that were inside this ledger at once
  public query func memoConcurrency(memo : Blob) : async Nat { switch (Map.get(insideMemoMax, Blob.compare, memo)) { case (?n) n; case null 0 } };
  func enter(memo : ?Blob) {
    switch memo {
      case (?k) {
        let n = 1 + (switch (Map.get(insideMemo, Blob.compare, k)) { case (?x) x; case null 0 });
        Map.add(insideMemo, Blob.compare, k, n);
        if (n > (switch (Map.get(insideMemoMax, Blob.compare, k)) { case (?x) x; case null 0 })) Map.add(insideMemoMax, Blob.compare, k, n);
      };
      case null {};
    };
    inside += 1; if (inside > insideMax) insideMax := inside;
    switch memo { case (?k) Map.add(memoCalls, Blob.compare, k, 1 + (switch (Map.get(memoCalls, Blob.compare, k)) { case (?n) n; case null 0 })); case null {} };
  };
  public query func concurrency() : async { inside : Nat; max : Nat } { { inside; max = insideMax } };
  public func resetConcurrency() : async () { insideMax := inside };
  public query func callsByMemo() : async [(Blob, Nat)] { Iter.toArray(Map.entries(memoCalls)) };

  public shared ({ caller }) func icrc1_transfer(a : TransferArgs) : async { #Ok : Nat; #Err : TransferError } {
    enter(a.memo);
    try { await* transferDo(caller, a) } finally { leave(a.memo) }
  };
  func transferDo(caller : Principal, a : TransferArgs) : async* { #Ok : Nat; #Err : TransferError } {
    let m = nextMode("icrc1_transfer");
    await before(m);
    switch m { case (#errBusy) return #Err(#TemporarilyUnavailable); case (#okWithoutApply) return #Ok(List.size(blocks) + 1_000_000); case (#dupLie) return #Err(#Duplicate({ duplicate_of = 0 }));
      case (#errGeneric) return #Err(#GenericError({ error_code = 9; message = "injected refusal" })); case _ {} };
    let from = { owner = caller; subaccount = a.from_subaccount };
    let r = doTransfer(caller, debug_show (caller, a), from, a.to, null, a.amount, a.fee, a.memo, a.created_at_time, false);
    switch m {
      case (#applyThenReject) { await tick(); Runtime.trap("injected: reject after apply") };
      case (#applyThenErr) { switch r { case (#Ok _) return #Err(#TemporarilyUnavailable); case _ {} } };
      case (#applyThenHold g) { while (not gateOpen(g)) { await tick() } };
      case (#applyThenFalseErr) { switch r { case (#Ok _) return #Err(#InsufficientFunds({ balance = 0 })); case _ {} } };
      case _ {};
    };
    switch r { case (#Ok i) #Ok i; case (#Err e) #Err(toTransferError(e)) }
  };

  type AnyErr = { #BadFee : { expected_fee : Nat }; #InsufficientFunds : { balance : Nat }; #InsufficientAllowance : { allowance : Nat }; #TooOld; #CreatedInFuture : { ledger_time : Nat64 }; #Duplicate : { duplicate_of : Nat }; #GenericError : { error_code : Nat; message : Text } };

  func toTransferError(e : AnyErr) : TransferError {
    switch e {
      case (#BadFee x) #BadFee x; case (#InsufficientFunds x) #InsufficientFunds x; case (#TooOld) #TooOld;
      case (#CreatedInFuture x) #CreatedInFuture x; case (#Duplicate x) #Duplicate x; case (#GenericError x) #GenericError x;
      case (#InsufficientAllowance _) #GenericError({ error_code = 1; message = "allowance" });
    }
  };

  func doTransfer(_caller : Principal, id : Text, from : Account, to : Account, spender : ?Account, amount : Nat, fee : ?Nat, memo : ?Blob, created : ?Nat64, viaAllowance : Bool) : { #Ok : Nat; #Err : AnyErr } {
    switch memo { case (?mm) { if (mm.size() > 32) return #Err(#GenericError({ error_code = 2; message = "memo too long" })) }; case null {} };
    switch (dedupCheck(id, created)) {
      case (#TooOld) return #Err(#TooOld);
      case (#InFuture t) return #Err(#CreatedInFuture({ ledger_time = t }));
      case (#Dup i) return #Err(#Duplicate({ duplicate_of = i }));
      case (#ok) {};
    };
    let mintOp = isMinter(from);
    let burnOp = isMinter(to);
    let eff : Nat = if (mintOp or burnOp) 0 else init.fee;
    switch fee { case (?f) { if (f != eff) return #Err(#BadFee({ expected_fee = eff })) }; case null {} };
    if (not mintOp) {
      let b = bal(from);
      if (b < amount + eff) return #Err(#InsufficientFunds({ balance = b }));
    };
    if (viaAllowance) {
      let ?sp = spender else return #Err(#GenericError({ error_code = 3; message = "spender" }));
      let k = Blob.fromArray(Array.concat(Blob.toArray(key(from)), Blob.toArray(key(sp))));
      let al = switch (Map.get(allowances, Blob.compare, k)) { case (?x) x; case null { { amount = 0; expires_at = null } } };
      let live = switch (al.expires_at) { case (?e) e > now(); case null true };
      let have = if (live) al.amount else 0;
      if (have < amount + eff) return #Err(#InsufficientAllowance({ allowance = have }));
      Map.add(allowances, Blob.compare, k, { al with amount = have - (amount + eff) : Nat });
    };
    if (not mintOp) setBal(from, bal(from) - (amount + eff) : Nat);
    if (not burnOp) setBal(to, bal(to) + amount);
    let i = push({
      btype = if (mintOp) "1mint" else if (burnOp) "1burn" else if (viaAllowance) "2xfer" else "1xfer";
      from = if (mintOp) null else ?from; to = if (burnOp) null else ?to; spender; amt = amount; fee = if (eff > 0) ?eff else null;
      memo; created; ts = now();
    });
    switch created { case (?t) Map.add(dedup, Text.compare, id, (i, t)); case null {} };
    #Ok i
  };

  public query func icrc1_balance_of(a : Account) : async Nat { bal(a) };
  public query func icrc1_fee() : async Nat { init.fee };
  public query func icrc1_decimals() : async Nat8 { init.decimals };
  public query func icrc1_symbol() : async Text { init.symbol };
  public query func icrc1_name() : async Text { init.symbol };
  public query func icrc1_minting_account() : async ?Account { ?{ owner = init.minter; subaccount = null } };
  public query func icrc1_total_supply() : async Nat { var s = 0; for ((_, v) in Map.entries(balances)) s += v; s };
  public query func icrc1_metadata() : async [(Text, Value)] { [("icrc1:fee", #Nat(init.fee)), ("icrc1:symbol", #Text(init.symbol)), ("icrc1:decimals", #Nat(Nat8.toNat(init.decimals)))] };
  public query func icrc1_supported_standards() : async [{ name : Text; url : Text }] {
    [{ name = "ICRC-1"; url = "https://github.com/dfinity/ICRC-1" }, { name = "ICRC-2"; url = "https://github.com/dfinity/ICRC-1" }, { name = "ICRC-3"; url = "https://github.com/dfinity/ICRC-1" }]
  };

  // ── ICRC-2 ─────────────────────────────────────────────────────────────────────────
  public shared ({ caller }) func icrc2_approve(a : ApproveArgs) : async { #Ok : Nat; #Err : ApproveError } {
    let from = { owner = caller; subaccount = a.from_subaccount };
    switch (a.fee) { case (?f) { if (f != init.fee) return #Err(#BadFee({ expected_fee = init.fee })) }; case null {} };
    let b = bal(from);
    if (b < init.fee) return #Err(#InsufficientFunds({ balance = b }));
    let k = Blob.fromArray(Array.concat(Blob.toArray(key(from)), Blob.toArray(key(a.spender))));
    switch (a.expected_allowance) {
      case (?e) { let cur = switch (Map.get(allowances, Blob.compare, k)) { case (?x) x.amount; case null 0 }; if (cur != e) return #Err(#AllowanceChanged({ current_allowance = cur })) };
      case null {};
    };
    setBal(from, b - init.fee : Nat);
    Map.add(allowances, Blob.compare, k, { amount = a.amount; expires_at = a.expires_at });
    #Ok(push({ btype = "2approve"; from = ?from; to = null; spender = ?a.spender; amt = a.amount; fee = ?init.fee; memo = a.memo; created = a.created_at_time; ts = now() }))
  };

  public query func icrc2_allowance(a : { account : Account; spender : Account }) : async { allowance : Nat; expires_at : ?Nat64 } {
    let k = Blob.fromArray(Array.concat(Blob.toArray(key(a.account)), Blob.toArray(key(a.spender))));
    switch (Map.get(allowances, Blob.compare, k)) { case (?x) { { allowance = x.amount; expires_at = x.expires_at } }; case null { { allowance = 0; expires_at = null } } }
  };

  public shared ({ caller }) func icrc2_transfer_from(a : TransferFromArgs) : async { #Ok : Nat; #Err : TransferFromError } {
    enter(a.memo);
    try { await* transferFromDo(caller, a) } finally { leave(a.memo) }
  };
  func transferFromDo(caller : Principal, a : TransferFromArgs) : async* { #Ok : Nat; #Err : TransferFromError } {
    let m = nextMode("icrc2_transfer_from");
    await before(m);
    switch m { case (#errBusy) return #Err(#TemporarilyUnavailable); case (#okWithoutApply) return #Ok(List.size(blocks) + 1_000_000); case (#dupLie) return #Err(#Duplicate({ duplicate_of = 0 }));
      case (#errGeneric) return #Err(#GenericError({ error_code = 9; message = "injected refusal" })); case _ {} };
    let sp = { owner = caller; subaccount = a.spender_subaccount };
    let r = doTransfer(caller, debug_show (caller, a), a.from, a.to, ?sp, a.amount, a.fee, a.memo, a.created_at_time, true);
    switch m {
      case (#applyThenReject) { await tick(); Runtime.trap("injected: reject after apply") };
      case (#applyThenErr) { switch r { case (#Ok _) return #Err(#TemporarilyUnavailable); case _ {} } };
      case (#applyThenHold g) { while (not gateOpen(g)) { await tick() } };
      case (#applyThenFalseErr) { switch r { case (#Ok _) return #Err(#InsufficientFunds({ balance = 0 })); case _ {} } };
      case _ {};
    };
    switch r {
      case (#Ok i) #Ok i;
      case (#Err e) {
        #Err(switch e {
          case (#BadFee x) #BadFee x; case (#InsufficientFunds x) #InsufficientFunds x; case (#InsufficientAllowance x) #InsufficientAllowance x;
          case (#TooOld) #TooOld; case (#CreatedInFuture x) #CreatedInFuture x; case (#Duplicate x) #Duplicate x; case (#GenericError x) #GenericError x;
        })
      };
    }
  };

  // ── ICRC-3 (blocks always tell the truth) ───────────────────────────────────────────
  func acct(a : Account) : Value {
    switch (a.subaccount) { case (?s) #Array([#Blob(Principal.toBlob(a.owner)), #Blob(s)]); case null #Array([#Blob(Principal.toBlob(a.owner))]) }
  };

  func blockValue(b : Block) : Value {
    let tx = List.empty<(Text, Value)>();
    List.add(tx, ("amt", #Nat(b.amt)));
    switch (b.from) { case (?a) List.add(tx, ("from", acct(a))); case null {} };
    switch (b.to) { case (?a) List.add(tx, ("to", acct(a))); case null {} };
    switch (b.spender) { case (?a) List.add(tx, ("spender", acct(a))); case null {} };
    switch (b.memo) { case (?m) List.add(tx, ("memo", #Blob(m))); case null {} };
    switch (b.created) { case (?t) List.add(tx, ("ts", #Nat(Nat64.toNat(t)))); case null {} };
    let top = List.empty<(Text, Value)>();
    List.add(top, ("btype", #Text(b.btype)));
    List.add(top, ("ts", #Nat(Nat64.toNat(b.ts))));
    switch (b.fee) { case (?f) List.add(top, ("fee", #Nat(f))); case null {} };
    List.add(top, ("tx", #Map(List.toArray(tx))));
    #Map(List.toArray(top))
  };

  /// Blocks always tell the truth, but the call itself can be rejected, delayed or held (an update
  /// method here so a reply can wait; a real ledger serves it as a query). Tests read through the query.
  public func icrc3_get_blocks(args : GetBlocksArgs) : async GetBlocksResult {
    let m = nextMode("icrc3_get_blocks");
    // a read of the tip alone (one range of length 0 at 0) starts one block search: counted for the tests
    if (args.size() == 1 and args[0].start == 0 and args[0].length == 0) tipReads += 1;
    await before(m);
    var r = blocksOf(args);
    if (hideBelow > 0) r := { r with blocks = Array.filter<{ id : Nat; block : Value }>(r.blocks, func(b) { b.id >= hideBelow }) };
    // blocks below archiveBelow are served by an archive pointer (this canister's archiveBlocks), as a ledger that
    // has archived them
    if (archiveBelow > 0) {
      let arch = List.empty<{ start : Nat; length : Nat }>();
      for (q in args.values()) {
        if (q.start < archiveBelow and q.length > 0) {
          let e = Nat.min(q.start + q.length, archiveBelow);
          List.add(arch, { start = q.start; length = e - q.start : Nat });
        };
      };
      r := { r with blocks = Array.filter<{ id : Nat; block : Value }>(r.blocks, func(b) { b.id >= archiveBelow });
                    archived_blocks = if (List.size(arch) == 0) [] else [{ args = List.toArray(arch); callback = archiveBlocks }] };
    };
    // a ledger that answers part of a range: every partialEvery-th block of a range longer than one is left out
    var asked = 0;
    for (q in args.values()) asked += q.length;
    if (partialEvery > 0 and asked > 1) r := { r with blocks = Array.filter<{ id : Nat; block : Value }>(r.blocks, func(b) { b.id % partialEvery != partialEvery - 1 }) };
    if (logLie > 0) r := { r with log_length = logLie };
    r
  };

  // Test controls for the block search (docs/TESTS.md, S-1 to S-6): filler blocks, archived blocks, an archive that fails, a
  // ledger that answers part of a range, and a log length that shrinks. None of them changes what the test
  // query (icrc3_get_blocks_q) returns.
  transient var archiveBelow : Nat = 0;
  transient var archiveFail : Bool = false;
  transient var partialEvery : Nat = 0;
  transient var logLie : Nat = 0;
  transient var tipReads : Nat = 0;
  public query func searchTipReads() : async Nat { tipReads };
  public func setArchiveBelow(n : Nat, fail : Bool) : async () { archiveBelow := n; archiveFail := fail };
  public func setPartial(every : Nat) : async () { partialEvery := every };
  public func setLogLie(n : Nat) : async () { logLie := n };
  public query func archiveBlocks(args : GetBlocksArgs) : async GetBlocksResult {
    if (archiveFail) Runtime.trap("archive not answering");
    let r = blocksOf(args);
    { r with archived_blocks = [] }
  };
  /// Appends n blocks (mints of 1 unit to a filler account) so a transfer ends up n blocks behind the tip.
  public func fill(n : Nat) : async Nat {
    let to : Account = { owner = Principal.fromBlob("\de\ad\f1\11"); subaccount = null };
    var i = 0;
    while (i < n) { setBal(to, bal(to) + 1); ignore push({ btype = "1mint"; from = null; to = ?to; spender = null; amt = 1; fee = null; memo = null; created = null; ts = now() }); i += 1 };
    List.size(blocks)
  };

  /// Blocks below this index are left out of icrc3_get_blocks (the exchange's path) with no archive
  /// pointer, as a ledger that archives without telling; the query the tests read stays complete.
  transient var hideBelow : Nat = 0;
  public func setHideBelow(n : Nat) : async () { hideBelow := n };
  public query func icrc3_get_blocks_q(args : GetBlocksArgs) : async GetBlocksResult { blocksOf(args) };
  func blocksOf(args : GetBlocksArgs) : GetBlocksResult {
    let out = List.empty<{ id : Nat; block : Value }>();
    let n = List.size(blocks);
    for (r in args.values()) {
      var i = r.start;
      while (i < r.start + r.length and i < n) { List.add(out, { id = i; block = blockValue(List.at(blocks, i)) }); i += 1 };
    };
    { log_length = n; blocks = List.toArray(out); archived_blocks = [] }
  };

  public query func icrc3_supported_block_types() : async [{ block_type : Text; url : Text }] {
    [{ block_type = "1xfer"; url = "https://github.com/dfinity/ICRC-1/tree/main/standards/ICRC-3" }, { block_type = "2xfer"; url = "https://github.com/dfinity/ICRC-1/tree/main/standards/ICRC-3" }]
  };
};
