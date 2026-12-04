/// Round.mo: clearing one pool's batch round. Pure: writes nothing.
///
/// Every order pays the pool's fee on its whole amount first: fee = ceil(gross * fee / 10^6), and the
/// rest (net) takes part in the round. Side A is the token that goes into the pool overall (net flow at
/// the round's opening price), side B the other. Only the difference x goes through the pool, with fee 0
/// (the fee is already paid), and everyone gets one rate. In integers:
///
///   f(x)  = pool output for input x (fee 0, tick cap, never past the price range or the reserve cap)
///   g(x)  = (f(x) + NB) * (NA - x) - NB * NA
///   x     = the largest x in [0, min(NA, Xmax)] with g(x) >= 0 (bisection; g is 0 at 0, rises, then falls)
///   rate  = rNum / rDen with rNum = f(x) + NB and rDen = NA      (side B per unit of side A)
///   side A order gets floor(net * rNum / rDen) of token B; side B order gets floor(net * rDen / rNum) of A.
///
/// At the exact root rNum / rDen = f(x) / x, the pool leg's average rate. g(x) >= 0 is exactly the
/// condition that both payouts fit: token B paid <= f(x) + NB, token A paid <= NA - x. The few units
/// left over by flooring (dust) go to the pool as fees.
///
/// If the pool cannot take all of side A (tick cap, price range, reserve cap, the band), side A is filled in
/// arrival order (row id), each order fully before the next (arrival priority): the order at the boundary
/// takes what is left, the orders after it use nothing and come back whole, their fee with them. When the pool
/// can take none of side A, side A is filled to what side B balances at the pool price.
///
/// The band bounds the round's rate: each fill carries its band floor, its net input at the band's edge on its own
/// side (at the opening price), and its output at the round's rate (atRate, before the cap at its own instant quote);
/// the exchange refuses a fill whose rate is below the floor. The instant cap still pays a member no more than it
/// would get alone at once. A fill with no instant quote to compare with is paid at most its net input at the
/// band's other edge.

import Nat "mo:core/Nat";
import Array "mo:core/Array";
import VarArray "mo:core/VarArray";
import P "Pool";
import TM "../math/TickMath";
import U "../math/U256";

module {

  public type Order = { id : Nat; zeroForOne : Bool; gross : Nat };

  public type Fill = {
    id : Nat;
    sideA : Bool;
    fee : Nat; // fee kept by the pool
    refund : Nat; // input coming back (unfilled part plus its share of the fee)
    used : Nat; // net input taking part
    out : Nat; // output, in the other token
    bandFloor : Nat; // the least this fill accepts at the round's rate: `used` at the band's edge on its own side
    atRate : Nat; // the fill's output at the round's rate, before the cap at its own instant quote
  };

  public type Result = {
    zeroIn : Bool; // side A is token0
    x : Nat; // side A amount through the pool
    f : Nat; // pool output for x, in token B
    rNum : Nat;
    rDen : Nat;
    plan : ?P.Plan; // the pool leg, when x > 0
    fills : [Fill];
    feeA : Nat; // fees kept, per side token
    feeB : Nat;
    dustA : Nat;
    dustB : Nat;
    scaled : Bool; // side A was larger than the pool takes, and filled in arrival order
    consistent : Bool; // the engine's plan for x equals the ladder (false: the round must not apply)
  };

  let MILLION = 1_000_000;

  public func feeOf(gross : Nat, feePips : Nat) : Nat { (gross * feePips + MILLION - 1) / MILLION };

  public func extreme(z : Bool) : Nat { if (z) TM.MIN_SQRT_RATIO + 1 else TM.MAX_SQRT_RATIO - 1 };

  /// Pool leg output for input x of token A, or null when the pool cannot take all of x (tick cap,
  /// price range, reserve cap, output above the reserve). Read from the ladder.
  func out(p : P.Pool, lad : P.Ladder, zeroIn : Bool, x : Nat, feesIn : Nat) : ?Nat {
    if (x == 0) return ?0;
    let resIn = if (zeroIn) p.reserve0 else p.reserve1;
    if (resIn + x + feesIn >= P.RESERVE_CAP) return null;
    let ?o = P.ladderOut(lad, x) else return null;
    let resOut = if (zeroIn) p.reserve1 else p.reserve0;
    if (o > resOut) null else ?o;
  };

  /// Largest x in [0, hi] the pool can take (feasibility is monotone in x).
  func maxInput(p : P.Pool, lad : P.Ladder, zeroIn : Bool, hi : Nat, feesIn : Nat) : Nat {
    if (out(p, lad, zeroIn, hi, feesIn) != null) return hi;
    var lo = 0;
    var top = hi; // infeasible
    while (top - lo > 1) {
      let m = (lo + top) / 2;
      if (out(p, lad, zeroIn, m, feesIn) != null) lo := m else top := m;
    };
    lo;
  };

  /// Largest x in [0, hi] with the pool able to take it and g(x) >= 0.
  func root(p : P.Pool, lad : P.Ladder, zeroIn : Bool, na : Nat, nb : Nat, hi : Nat, feesIn : Nat) : Nat {
    func ok(x : Nat) : Bool {
      switch (out(p, lad, zeroIn, x, feesIn)) {
        case null false;
        case (?f) { (f + nb) * (na - x : Nat) >= nb * na };
      };
    };
    if (ok(hi)) return hi;
    var lo = 0;
    var top = hi;
    while (top - lo > 1) {
      let m = (lo + top) / 2;
      if (ok(m)) lo := m else top := m;
    };
    lo;
  };

  /// What one order alone gets in the instant lane on pool state p, for `input` of its input token
  /// (planSwapFee with the pool's fee, per step, as the instant lane plans it). Null when the instant lane
  /// could not fill all of it: then there is no instant quote to compare with.
  public func instantOut(p : P.Pool, zeroForOne : Bool, input : Nat, tickCap : Nat) : ?Nat {
    if (input == 0) return null;
    switch (P.planSwapFee(p, zeroForOne, input, extreme(zeroForOne), tickCap, p.fee)) {
      case (#ok pl) {
        if (pl.capped or P.planIn(pl) != input) return null;
        let resIn = if (zeroForOne) p.reserve0 else p.reserve1;
        let resOut = if (zeroForOne) p.reserve1 else p.reserve0;
        if (resIn + input >= P.RESERVE_CAP or P.planOut(pl) > resOut) null else ?P.planOut(pl);
      };
      case (#err _) null;
    };
  };

  func isqrt(n : Nat) : Nat {
    if (n < 2) return n;
    var x = n;
    var y = (x + 1) / 2;
    while (y < x) { x := y; y := (x + n / x) / 2 };
    x;
  };

  /// Design A: the band. Price may move by at most 3 x the fee level in one round (fee 3000 pips: 90 bps).
  public func bandBps(feePips : Nat) : Nat { 3 * feePips / 100 };

  /// Input of side A that takes the pool to the band's edge (fee 0), or all of `na` when it stops first.
  func bandInput(p : P.Pool, zeroIn : Bool, na : Nat, tickCap : Nat) : Nat {
    if (na == 0) return 0;
    let s2 = p.sqrtPriceX96 * p.sqrtPriceX96;
    let b = bandBps(p.fee);
    let lim = if (zeroIn) isqrt(s2 * (10_000 - b) / 10_000) + 1 else isqrt(s2 * (10_000 + b) / 10_000);
    switch (P.planSwapFee(p, zeroIn, na, lim, tickCap, 0)) {
      case (#ok pl) P.planIn(pl);
      case (#err _) 0;
    };
  };

  /// Clears a round. `orders` must be in increasing id order and non-empty.
  public func solve(p : P.Pool, orders : [Order], tickCap : Nat) : Result {
    let fees = Array.map<Order, Nat>(orders, func(o) { Nat.min(feeOf(o.gross, p.fee), o.gross) });
    var n0 = 0;
    var n1 = 0;
    var i = 0;
    for (o in orders.values()) {
      let net = o.gross - fees[i] : Nat;
      if (o.zeroForOne) n0 += net else n1 += net;
      i += 1;
    };
    // Side A = token whose value exceeds the other side's at the opening price: n0 * P >= n1.
    let sp = p.sqrtPriceX96;
    let zeroIn = n0 * sp * sp >= n1 * U.Q96 * U.Q96;
    let na = if (zeroIn) n0 else n1;
    let nb = if (zeroIn) n1 else n0;
    var feeIn = 0; // fees in token A, before any pro-rata refund
    i := 0;
    for (o in orders.values()) { if (o.zeroForOne == zeroIn) feeIn += fees[i]; i += 1 };

    // One walk of the pool; every quote below reads it.
    let lad = P.ladder(p, zeroIn, tickCap, na);
    // Can the pool take what side A needs to put in?
    let xmax = Nat.min(maxInput(p, lad, zeroIn, na, feeIn), bandInput(p, zeroIn, na, tickCap));
    var naUse = na;
    var scaled = false;
    let x0 = root(p, lad, zeroIn, na, nb, Nat.min(na, xmax), feeIn);
    if (x0 == xmax and xmax < na) {
      // g(xmax) > 0 means side A is larger than the pool and side B together can absorb.
      let fmax = switch (out(p, lad, zeroIn, xmax, feeIn)) {
        case (?f) f;
        case null 0;
      };
      // fmax = 0: the pool takes none of side A (xmax = 0, or an output that rounds to 0). The test below then reads
      // nb * na > nb * na, which is false, so it is taken on its own: side A is rationed at the pool price.
      if (fmax == 0 or (fmax + nb) * (na - xmax : Nat) > nb * na) {
        // Side A amount that balances exactly at xmax: xmax + nb * xmax / f(xmax) (pool price when f = 0).
        let cap = if (fmax > 0) xmax + (nb * xmax) / fmax else {
          if (zeroIn) (nb * U.Q96 * U.Q96) / (sp * sp) else (nb * sp * sp) / (U.Q96 * U.Q96);
        };
        naUse := Nat.min(cap, na);
        scaled := naUse < na;
      };
    };

    // Per order: net used, refunds. Side A, when scaled, fills in arrival order (row id), each order fully before
    // the next (design P): an order that arrives after a large flow fills only after it.
    let byId = Array.sort<Nat>(Array.tabulate<Nat>(orders.size(), func(k) { k }), func(a, b) { Nat.compare(orders[a].id, orders[b].id) });
    let usedV = VarArray.repeat<Nat>(0, orders.size());
    var room = naUse;
    for (k in byId.values()) {
      let o = orders[k];
      let net = o.gross - fees[k] : Nat;
      if (o.zeroForOne == zeroIn and scaled) { let u = Nat.min(net, room); usedV[k] := u; room -= u } else usedV[k] := net;
    };
    let used = Array.fromVarArray<Nat>(usedV);
    var na2 = 0;
    var k = 0;
    for (o in orders.values()) { if (o.zeroForOne == zeroIn) na2 += used[k]; k += 1 };
    let kept = Array.tabulate<Nat>(
      orders.size(),
      func(j) {
        let o = orders[j];
        let net = o.gross - fees[j] : Nat;
        if (net == 0 or used[j] == net) fees[j] else {
          let back = (fees[j] * (net - used[j] : Nat)) / net;
          fees[j] - back : Nat;
        };
      },
    );
    var feeA = 0;
    var feeB = 0;
    k := 0;
    for (o in orders.values()) { if (o.zeroForOne == zeroIn) feeA += kept[k] else feeB += kept[k]; k += 1 };

    let x = if (scaled) root(p, lad, zeroIn, na2, nb, Nat.min(na2, xmax), feeA) else x0;
    let f = switch (out(p, lad, zeroIn, x, feeA)) {
      case (?v) v;
      case null 0;
    };
    // The pool leg itself, planned by the engine; it must agree with the ladder.
    var consistent = true;
    let plan : ?P.Plan = if (x == 0) null else {
      switch (P.planSwapFee(p, zeroIn, x, extreme(zeroIn), tickCap, 0)) {
        case (#ok pl) { if (pl.capped or P.planIn(pl) != x or P.planOut(pl) != f) consistent := false; ?pl };
        case (#err _) { consistent := false; null };
      };
    };
    let rNum = f + nb;
    let rDen = na2;
    // The band's two edges, as rates from the opening price, for one direction: out per in is s^2 / 2^192 for token0
    // in and 2^192 / s^2 for token1 in. lo is the band floor (the price moved b against the order), hi the cap.
    let bps = bandBps(p.fee);
    let s2 = sp * sp;
    let q2 = U.Q96 * U.Q96;
    func edgeLo(z : Bool, u : Nat) : Nat {
      if (z) (u * s2 * (10_000 - bps)) / (q2 * 10_000) else (u * q2 * (10_000 - bps)) / (s2 * 10_000);
    };
    func edgeHi(z : Bool, u : Nat) : Nat {
      if (z) (u * s2 * 10_000) / (q2 * (10_000 - bps)) else (u * q2 * 10_000) / (s2 * (10_000 - bps));
    };
    var paidB = 0; // token B paid to side A
    var paidA = 0; // token A paid to side B
    let fills = Array.tabulate<Fill>(
      orders.size(),
      func(j) {
        let o = orders[j];
        let a = o.zeroForOne == zeroIn;
        let even = if (a) { if (rDen == 0) 0 else (used[j] * rNum) / rDen } else {
          if (rNum == 0) 0 else (used[j] * rDen) / rNum;
        };
        // Never more than the same order alone would get at once (the cut stays in the pool, in the dust).
        // With no instant quote (the pool cannot fill the order alone), the band's other edge is the cap instead.
        let got = switch (instantOut(p, o.zeroForOne, used[j] + kept[j], tickCap)) {
          case (?q) Nat.min(even, q);
          case null Nat.min(even, edgeHi(o.zeroForOne, used[j]));
        };
        if (a) paidB += got else paidA += got;
        {
          id = o.id;
          sideA = a;
          fee = kept[j];
          refund = o.gross - kept[j] - used[j] : Nat;
          used = used[j];
          out = got;
          bandFloor = edgeLo(o.zeroForOne, used[j]);
          atRate = even;
        };
      },
    );
    {
      zeroIn;
      x;
      f;
      rNum;
      rDen;
      plan;
      fills;
      feeA;
      feeB;
      dustA = (na2 - x : Nat) - paidA : Nat;
      dustB = rNum - paidB : Nat;
      scaled;
      consistent;
    };
  };
};
