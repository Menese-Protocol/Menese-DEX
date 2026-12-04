/// A test stand-in for an SNS root canister: the three methods the exchange's launch control and
/// its tests use, with the types of the SNS root canister's candid. As in the real root, register_dapp_canisters is
/// governance's and needs root among the canister's controllers (it reads canister_status, which only a controller
/// can), and get_sns_canisters_summary reads each dapp's status from the management canister.
import List "mo:core/List";
import Principal "mo:core/Principal";
import Runtime "mo:core/Runtime";

persistent actor class TestSnsRoot(init : { governance : Principal }) = self {
  type CanisterStatusType = { #running; #stopping; #stopped };
  type DefiniteCanisterSettingsArgs = { controllers : [Principal]; compute_allocation : Nat; memory_allocation : Nat; freezing_threshold : Nat };
  type CanisterStatusResultV2 = {
    status : CanisterStatusType;
    memory_size : Nat;
    cycles : Nat;
    settings : DefiniteCanisterSettingsArgs;
    idle_cycles_burned_per_day : Nat;
    module_hash : ?Blob;
  };
  type CanisterSummary = { status : ?CanisterStatusResultV2; canister_id : ?Principal };
  type Mgmt = actor {
    canister_status : ({ canister_id : Principal }) -> async {
      status : CanisterStatusType;
      memory_size : Nat;
      cycles : Nat;
      settings : DefiniteCanisterSettingsArgs;
      idle_cycles_burned_per_day : Nat;
      module_hash : ?Blob;
    };
  };
  transient let ic : Mgmt = actor "aaaaa-aa";
  let dapps = List.empty<Principal>();

  public query func list_sns_canisters(_ : {}) : async {
    root : ?Principal; swap : ?Principal; ledger : ?Principal; index : ?Principal; governance : ?Principal;
    dapps : [Principal]; archives : [Principal];
  } {
    { root = ?Principal.fromActor(self); swap = null; ledger = null; index = null; governance = ?init.governance; dapps = List.toArray(dapps); archives = [] };
  };

  public shared ({ caller }) func register_dapp_canisters(r : { canister_ids : [Principal] }) : async {} {
    if (caller != init.governance) Runtime.trap("only the SNS governance canister may register dapp canisters");
    for (c in r.canister_ids.values()) {
      ignore await ic.canister_status({ canister_id = c }); // refused unless root is a controller
      if (not List.contains(dapps, Principal.equal, c)) List.add(dapps, c);
    };
    {};
  };

  public shared ({ caller }) func get_sns_canisters_summary(r : { update_canister_list : ?Bool }) : async {
    root : ?CanisterSummary; swap : ?CanisterSummary; ledger : ?CanisterSummary; index : ?CanisterSummary;
    governance : ?CanisterSummary; dapps : [CanisterSummary]; archives : [CanisterSummary];
  } {
    if (r.update_canister_list == ?true and caller != init.governance) Runtime.trap("only governance may update the canister list");
    let out = List.empty<CanisterSummary>();
    for (c in List.values(dapps)) {
      let s = try { ?(await ic.canister_status({ canister_id = c })) } catch (_) { null };
      List.add(out, { status = s; canister_id = ?c });
    };
    { root = null; swap = null; ledger = null; index = null; governance = null; dapps = List.toArray(out); archives = [] };
  };
};
