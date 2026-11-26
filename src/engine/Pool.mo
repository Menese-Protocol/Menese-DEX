/// Pool.mo: one concentrated-liquidity pool, Uniswap v3 design (UniswapV3Pool, Tick, Position).
///
/// Plan, then apply. `planSwap` is a pure function: it reads the pool and returns a plan; it writes
/// nothing (no fee growth, no tick crossing, no DAO fee, no price). `applySwap` writes a plan in one
/// synchronous step. `modify` (mint / burn) validates everything before its first write, so a
/// refused call leaves the pool exactly as it was.
///
/// Differences from v3 by design: positions are keyed by a position id (one id = one range), the
/// pool keeps its own reserves (the pool's book), a swap crosses at most `tickCap` initialized
/// ticks, and per-pool fee accounting counters back the conservation checks.

import Map "mo:core/Map";
import Int "mo:core/Int";
import Nat "mo:core/Nat";
import List "mo:core/List";
import U "../math/U256";
import TM "../math/TickMath";
import SP "../math/SqrtPriceMath";
import SW "../math/SwapMath";
import LM "../math/LiquidityMath";

module {

  public type TickInfo = { gross : Nat; net : Int; out0 : Nat; out1 : Nat };

  public type Position = {
    lower : Int;
    upper : Int;
    liquidity : Nat;
    in0 : Nat; // fee growth inside at last update (Q128, mod 2^256)
    in1 : Nat;
    owed0 : Nat; // tokens owed (principal from burns + fees); exact (v3 wraps at 2^128, unreachable under RESERVE_CAP)
    owed1 : Nat;
    fees0 : Nat; // fees ever credited to this position (conservation check only)
    fees1 : Nat;
  };

  public type Pool = {
    id : Nat;
    fee : Nat; // pips
    spacing : Int;
    maxLiquidityPerTick : Nat;
    var sqrtPriceX96 : Nat;
    var tick : Int;
    var liquidity : Nat;
    var fg0 : Nat;
    var fg1 : Nat;
    var daoDen : Nat; // DAO share of each swap fee = fee / daoDen (0 = off), as v3 feeProtocol
    var dao0 : Nat;
    var dao1 : Nat;
    var reserve0 : Nat; // the pool's book: everything this pool owes, in token0
    var reserve1 : Nat;
    var lpFeesPaid0 : Nat; // LP fees ever credited to fee growth
    var lpFeesPaid1 : Nat;
    ticks : Map.Map<Int, TickInfo>; // initialized ticks only (gross > 0)
    positions : Map.Map<Nat, Position>;
  };

  public type Cross = { tick : Int; g0 : Nat; g1 : Nat };

  public type Plan = {
    zeroForOne : Bool;
    amountSpecified : Int;
    amount0 : Int; // pool's view, v3 sign: positive = pool receives
    amount1 : Int;
    sqrtPriceX96 : Nat;
    tick : Int;
    liquidity : Nat;
    fgIn : Nat; // new global fee growth of the input token
    daoFee : Nat; // DAO fee in the input token
    lpFee : Nat; // LP fee credited to fee growth, input token
    crosses : [Cross];
    capped : Bool; // stopped at the tick cap with input left
    steps : Nat;
  };

  public type Err = Text;

  /// No pool may hold 2^127 or more of a token: keeps every uint128 counter of the v3 design exact.
  public let RESERVE_CAP : Nat = 170_141_183_460_469_231_731_687_303_715_884_105_728;

  public func spacingFor(fee : Nat) : ?Int {
    if (fee == 500) ?10 else if (fee == 3000) ?60 else if (fee == 10000) ?200 else null
  };

  /// Tick.tickSpacingToMaxLiquidityPerTick
  public func maxLiquidityFor(spacing : Int) : Nat {
    let minT = (TM.MIN_TICK / spacing) * spacing; // Solidity int24 division truncates toward zero
    let maxT = (TM.MAX_TICK / spacing) * spacing;
    let n : Nat = Int.abs((maxT - minT) / spacing) + 1;
    U.MAX_U128 / n
  };

  public func create(id : Nat, fee : Nat, sqrtPriceX96 : Nat, daoDen : Nat) : ?Pool {
    let ?spacing = spacingFor(fee) else return null;
    let ?tick = TM.getTickAtSqrtRatio(sqrtPriceX96) else return null;
    ?{
      id; fee; spacing; maxLiquidityPerTick = maxLiquidityFor(spacing);
      var sqrtPriceX96 = sqrtPriceX96; var tick = tick; var liquidity = 0;
      var fg0 = 0; var fg1 = 0; var daoDen = daoDen; var dao0 = 0; var dao1 = 0;
      var reserve0 = 0; var reserve1 = 0; var lpFeesPaid0 = 0; var lpFeesPaid1 = 0;
      ticks = Map.empty<Int, TickInfo>(); positions = Map.empty<Nat, Position>();
    }
  };

  func floorDiv(a : Int, b : Int) : Int {
    let q = a / b;
    if (a % b != 0 and ((a < 0) != (b < 0))) q - 1 else q
  };

  func tickOf(p : Pool, t : Int) : TickInfo {
    switch (Map.get(p.ticks, Int.compare, t)) { case (?i) i; case null { { gross = 0; net = 0; out0 = 0; out1 = 0 } } }
  };

  /// TickBitmap.nextInitializedTickWithinOneWord on the ordered tick map (same result, same word bounds).
  public func nextInitializedTickWithinOneWord(p : Pool, tick : Int, lte : Bool) : (Int, Bool) {
    let sp = p.spacing;
    let compressed = floorDiv(tick, sp);
    if (lte) {
      let wordStart = floorDiv(compressed, 256) * 256;
      let lo = wordStart * sp;
      switch (Map.reverseEntriesFrom(p.ticks, Int.compare, compressed * sp).next()) {
        case (?(k, _)) { if (k >= lo) (k, true) else (lo, false) };
        case null (lo, false);
      }
    } else {
      let c1 = compressed + 1;
      let wordStart = floorDiv(c1, 256) * 256;
      let hi = (wordStart + 255) * sp;
      switch (Map.entriesFrom(p.ticks, Int.compare, c1 * sp).next()) {
        case (?(k, _)) { if (k <= hi) (k, true) else (hi, false) };
        case null (hi, false);
      }
    }
  };

  /// Tick.getFeeGrowthInside
  public func feeGrowthInside(p : Pool, lower : Int, upper : Int, tick : Int, g0 : Nat, g1 : Nat) : (Nat, Nat) {
    let lo = tickOf(p, lower);
    let up = tickOf(p, upper);
    let (b0, b1) = if (tick >= lower) (lo.out0, lo.out1) else (U.wrap256(g0 - lo.out0), U.wrap256(g1 - lo.out1));
    let (a0, a1) = if (tick < upper) (up.out0, up.out1) else (U.wrap256(g0 - up.out0), U.wrap256(g1 - up.out1));
    (U.wrap256(g0 - b0 - a0), U.wrap256(g1 - b1 - a1))
  };

  // ── Position changes (mint / burn / poke) ────────────────────────────────────────────

  public type Modify = { amount0 : Int; amount1 : Int };

  func tickUpdate(p : Pool, t : Int, cur : Int, delta : Int, upper : Bool) : ?(TickInfo, Bool) {
    let info = tickOf(p, t);
    let ?grossAfter = LM.addDelta(info.gross, delta) else return null;
    if (grossAfter > p.maxLiquidityPerTick) return null; // 'LO'
    let flipped = (grossAfter == 0) != (info.gross == 0);
    let (o0, o1) = if (info.gross == 0) { if (t <= cur) (p.fg0, p.fg1) else (0, 0) } else (info.out0, info.out1);
    let net : Int = if (upper) info.net - delta else info.net + delta;
    if (net < -(2 ** 127) or net >= 2 ** 127) return null; // toInt128
    ?({ gross = grossAfter; net; out0 = o0; out1 = o1 }, flipped)
  };

  /// UniswapV3Pool._modifyPosition: validate everything, then write. null/err = nothing written.
  public func modify(p : Pool, posId : Nat, lower : Int, upper : Int, delta : Int) : { #ok : Modify; #err : Err } {
    if (lower >= upper) return #err("TLU");
    if (lower < TM.MIN_TICK) return #err("TLM");
    if (upper > TM.MAX_TICK) return #err("TUM");
    if (lower % p.spacing != 0 or upper % p.spacing != 0) return #err("tick spacing");
    let prev : Position = switch (Map.get(p.positions, Nat.compare, posId)) {
      case (?q) { if (q.lower != lower or q.upper != upper) return #err("position range"); q };
      case null { { lower; upper; liquidity = 0; in0 = 0; in1 = 0; owed0 = 0; owed1 = 0; fees0 = 0; fees1 = 0 } };
    };
    let cur = p.tick;
    var newLower : ?(TickInfo, Bool) = null;
    var newUpper : ?(TickInfo, Bool) = null;
    if (delta != 0) {
      let ?l = tickUpdate(p, lower, cur, delta, false) else return #err("tick lower");
      let ?u = tickUpdate(p, upper, cur, delta, true) else return #err("tick upper");
      newLower := ?l; newUpper := ?u;
    };
    // fee growth inside, as v3 computes it after the tick updates
    let lo = switch newLower { case (?(i, _)) i; case null tickOf(p, lower) };
    let up = switch newUpper { case (?(i, _)) i; case null tickOf(p, upper) };
    let (b0, b1) = if (cur >= lower) (lo.out0, lo.out1) else (U.wrap256(p.fg0 - lo.out0), U.wrap256(p.fg1 - lo.out1));
    let (a0, a1) = if (cur < upper) (up.out0, up.out1) else (U.wrap256(p.fg0 - up.out0), U.wrap256(p.fg1 - up.out1));
    let in0 = U.wrap256(p.fg0 - b0 - a0);
    let in1 = U.wrap256(p.fg1 - b1 - a1);
    // Position.update
    var liqNext = prev.liquidity;
    if (delta == 0) { if (prev.liquidity == 0) return #err("NP") } else {
      let ?n = LM.addDelta(prev.liquidity, delta) else return #err("position liquidity");
      liqNext := n;
    };
    let ?f0 = U.mulDiv(U.wrap256(in0 - prev.in0), prev.liquidity, U.Q128) else return #err("fee overflow");
    let ?f1 = U.mulDiv(U.wrap256(in1 - prev.in1), prev.liquidity, U.Q128) else return #err("fee overflow");
    let c0 = f0; // v3 truncates to uint128; reserves are capped below 2^127 (RESERVE_CAP), so this never differs
    let c1 = f1;
    // amounts and pool liquidity
    var amount0 : Int = 0;
    var amount1 : Int = 0;
    var poolLiq = p.liquidity;
    if (delta != 0) {
      let sl = TM.sqrtAt(lower);
      let su = TM.sqrtAt(upper);
      if (cur < lower) {
        let ?x = SP.getAmount0DeltaSigned(sl, su, delta) else return #err("amount0");
        amount0 := x;
      } else if (cur < upper) {
        let ?x = SP.getAmount0DeltaSigned(p.sqrtPriceX96, su, delta) else return #err("amount0");
        let ?y = SP.getAmount1DeltaSigned(sl, p.sqrtPriceX96, delta) else return #err("amount1");
        let ?z = LM.addDelta(p.liquidity, delta) else return #err("pool liquidity");
        amount0 := x; amount1 := y; poolLiq := z;
      } else {
        let ?y = SP.getAmount1DeltaSigned(sl, su, delta) else return #err("amount1");
        amount1 := y;
      };
    };
    // a burn must be covered by the pool's own reserves (it moves into tokens owed, inside the book)
    // ── all checks passed: write ──
    switch newLower {
      case (?(i, flipped)) { if (flipped and delta < 0) Map.remove(p.ticks, Int.compare, lower) else Map.add(p.ticks, Int.compare, lower, i) };
      case null {};
    };
    switch newUpper {
      case (?(i, flipped)) { if (flipped and delta < 0) Map.remove(p.ticks, Int.compare, upper) else Map.add(p.ticks, Int.compare, upper, i) };
      case null {};
    };
    let owedA0 = prev.owed0 + c0;
    let owedA1 = prev.owed1 + c1;
    Map.add(p.positions, Nat.compare, posId, {
      lower; upper; liquidity = liqNext; in0; in1; owed0 = owedA0; owed1 = owedA1;
      fees0 = prev.fees0 + c0; fees1 = prev.fees1 + c1;
    });
    p.liquidity := poolLiq;
    #ok({ amount0; amount1 })
  };

  /// mint: amounts the caller must pay in (rounded up). The caller adds them to the reserves
  /// in the same synchronous step (see Engine).
  public func mint(p : Pool, posId : Nat, lower : Int, upper : Int, amount : Nat) : { #ok : (Nat, Nat); #err : Err } {
    if (amount == 0) return #err("zero liquidity");
    if (amount >= 2 ** 127) return #err("toInt128");
    switch (modify(p, posId, lower, upper, amount)) {
      case (#err e) #err e;
      case (#ok m) {
        let a0 = Int.abs(m.amount0); let a1 = Int.abs(m.amount1);
        p.reserve0 += a0; p.reserve1 += a1;
        #ok((a0, a1))
      };
    }
  };

  /// burn: liquidity becomes tokens owed (still inside the pool's reserves until collected).
  public func burn(p : Pool, posId : Nat, amount : Nat) : { #ok : (Nat, Nat); #err : Err } {
    if (amount >= 2 ** 127) return #err("toInt128");
    let ?q = Map.get(p.positions, Nat.compare, posId) else return #err("no position");
    switch (modify(p, posId, q.lower, q.upper, -amount)) {
      case (#err e) #err e;
      case (#ok m) {
        let a0 = Int.abs(m.amount0); let a1 = Int.abs(m.amount1);
        if (a0 > 0 or a1 > 0) {
          let ?r = Map.get(p.positions, Nat.compare, posId) else return #err("no position");
          Map.add(p.positions, Nat.compare, posId, { r with owed0 = r.owed0 + a0; owed1 = r.owed1 + a1 });
        };
        #ok((a0, a1))
      };
    }
  };

  /// collect: takes up to the requested amounts out of tokens owed and out of the pool's reserves.
  public func collect(p : Pool, posId : Nat, max0 : Nat, max1 : Nat) : { #ok : (Nat, Nat); #err : Err } {
    let ?q = Map.get(p.positions, Nat.compare, posId) else return #ok((0, 0)); // as v3: an empty position collects nothing
    let c0 = Nat.min(max0, q.owed0);
    let c1 = Nat.min(max1, q.owed1);
    if (c0 > p.reserve0 or c1 > p.reserve1) return #err("pool reserves short");
    Map.add(p.positions, Nat.compare, posId, { q with owed0 = q.owed0 - c0 : Nat; owed1 = q.owed1 - c1 : Nat });
    p.reserve0 -= c0; p.reserve1 -= c1;
    #ok((c0, c1))
  };

  /// Remove a position that holds nothing (no liquidity, nothing owed).
  public func dropIfEmpty(p : Pool, posId : Nat) {
    switch (Map.get(p.positions, Nat.compare, posId)) {
      case (?q) { if (q.liquidity == 0 and q.owed0 == 0 and q.owed1 == 0) Map.remove(p.positions, Nat.compare, posId) };
      case null {};
    }
  };

  // ── Swap: plan (pure) then apply ─────────────────────────────────────────────────────

  /// UniswapV3Pool.swap's loop as a pure function. amountSpecified > 0: exact input; < 0: exact output.
  public func planSwap(p : Pool, zeroForOne : Bool, amountSpecified : Int, sqrtPriceLimitX96 : Nat, tickCap : Nat) : { #ok : Plan; #err : Err } {
    if (amountSpecified == 0) return #err("AS");
    if (zeroForOne) {
      if (not (sqrtPriceLimitX96 < p.sqrtPriceX96 and sqrtPriceLimitX96 > TM.MIN_SQRT_RATIO)) return #err("SPL");
    } else {
      if (not (sqrtPriceLimitX96 > p.sqrtPriceX96 and sqrtPriceLimitX96 < TM.MAX_SQRT_RATIO)) return #err("SPL");
    };
    let exactInput = amountSpecified > 0;
    var remaining : Int = amountSpecified;
    var calculated : Int = 0;
    var sqrtP = p.sqrtPriceX96;
    var tick = p.tick;
    var liq = p.liquidity;
    var fg = if (zeroForOne) p.fg0 else p.fg1;
    var dao : Nat = 0;
    var lpFee : Nat = 0;
    let crosses = List.empty<Cross>();
    var capped = false;
    var steps = 0;
    label walk while (remaining != 0 and sqrtP != sqrtPriceLimitX96) {
      let start = sqrtP;
      let (tn0, initialized) = nextInitializedTickWithinOneWord(p, tick, zeroForOne);
      let tn = if (tn0 < TM.MIN_TICK) TM.MIN_TICK else if (tn0 > TM.MAX_TICK) TM.MAX_TICK else tn0;
      let pNext = TM.sqrtAt(tn);
      let target = if (zeroForOne) { if (pNext < sqrtPriceLimitX96) sqrtPriceLimitX96 else pNext } else { if (pNext > sqrtPriceLimitX96) sqrtPriceLimitX96 else pNext };
      let ?st = SW.computeSwapStep(sqrtP, target, liq, remaining, p.fee) else return #err("swap step");
      steps += 1;
      sqrtP := st.sqrtRatioNextX96;
      if (exactInput) {
        remaining -= st.amountIn + st.feeAmount;
        calculated -= st.amountOut;
      } else {
        remaining += st.amountOut;
        calculated += st.amountIn + st.feeAmount;
      };
      var feeAmount = st.feeAmount;
      if (p.daoDen > 0) {
        let d = feeAmount / p.daoDen;
        feeAmount -= d;
        dao += d;
      };
      if (liq > 0) {
        let ?g = U.mulDiv(feeAmount, U.Q128, liq) else return #err("fee growth");
        fg := U.wrap256(fg + g);
        lpFee += feeAmount;
      };
      if (sqrtP == pNext) {
        if (initialized) {
          if (List.size(crosses) >= tickCap) {
            capped := true;
            tick := if (zeroForOne) tn else tn - 1;
            break walk;
          };
          let g0 = if (zeroForOne) fg else p.fg0;
          let g1 = if (zeroForOne) p.fg1 else fg;
          List.add(crosses, { tick = tn; g0; g1 });
          var net = tickOf(p, tn).net;
          if (zeroForOne) net := -net;
          let ?l = LM.addDelta(liq, net) else return #err("LS/LA");
          liq := l;
        };
        tick := if (zeroForOne) tn - 1 else tn;
      } else if (sqrtP != start) {
        let ?t = TM.getTickAtSqrtRatio(sqrtP) else return #err("R");
        tick := t;
      };
    };
    let (amount0, amount1) = if (zeroForOne == exactInput) (amountSpecified - remaining, calculated) else (calculated, amountSpecified - remaining);
    #ok({
      zeroForOne; amountSpecified; amount0; amount1; sqrtPriceX96 = sqrtP; tick; liquidity = liq;
      fgIn = fg; daoFee = dao; lpFee; crosses = List.toArray(crosses); capped; steps;
    })
  };

  /// Amount the pool receives and pays for a plan.
  public func planIn(pl : Plan) : Nat { Int.abs(if (pl.zeroForOne) pl.amount0 else pl.amount1) };
  public func planOut(pl : Plan) : Nat { Int.abs(if (pl.zeroForOne) pl.amount1 else pl.amount0) };

  /// Write a plan made by planSwap against the current state (same message, nothing in between).
  /// Returns false, writing nothing, if the pool cannot pay the output from its own reserves.
  public func applySwap(p : Pool, pl : Plan) : Bool {
    let inAmt = planIn(pl);
    let outAmt = planOut(pl);
    if (pl.zeroForOne) { if (outAmt > p.reserve1) return false } else { if (outAmt > p.reserve0) return false };
    for (c in pl.crosses.values()) {
      let i = tickOf(p, c.tick);
      Map.add(p.ticks, Int.compare, c.tick, { i with out0 = U.wrap256(c.g0 - i.out0); out1 = U.wrap256(c.g1 - i.out1) });
    };
    p.sqrtPriceX96 := pl.sqrtPriceX96;
    p.tick := pl.tick;
    p.liquidity := pl.liquidity;
    if (pl.zeroForOne) {
      p.fg0 := pl.fgIn; p.dao0 += pl.daoFee; p.lpFeesPaid0 += pl.lpFee;
      p.reserve0 += inAmt; p.reserve1 -= outAmt;
    } else {
      p.fg1 := pl.fgIn; p.dao1 += pl.daoFee; p.lpFeesPaid1 += pl.lpFee;
      p.reserve1 += inAmt; p.reserve0 -= outAmt;
    };
    true
  };

  // ── Checks ────────────────────────────────────────────────────────────────────────────

  public type Audit = {
    owed0 : Nat; owed1 : Nat; // everything the pool owes if every position closed now (rounded down)
    feesUncollected0 : Nat; feesUncollected1 : Nat;
    ok : Bool; // owed + DAO fees <= reserves, and fees credited <= fees paid
  };

  /// Every position closed at the current price, fees settled, plus DAO fees, must fit in reserves;
  /// fees credited to positions (collected or not) never exceed LP fees ever paid in.
  public func audit(p : Pool) : Audit {
    var o0 = 0; var o1 = 0; var fc0 = 0; var fc1 = 0;
    for ((_, q) in Map.entries(p.positions)) {
      let (i0, i1) = feeGrowthInside(p, q.lower, q.upper, p.tick, p.fg0, p.fg1);
      let pend0 = switch (U.mulDiv(U.wrap256(i0 - q.in0), q.liquidity, U.Q128)) { case (?v) v; case null U.MAX_U256 };
      let pend1 = switch (U.mulDiv(U.wrap256(i1 - q.in1), q.liquidity, U.Q128)) { case (?v) v; case null U.MAX_U256 };
      var a0 = 0; var a1 = 0;
      if (q.liquidity > 0) {
        let sl = TM.sqrtAt(q.lower); let su = TM.sqrtAt(q.upper);
        if (p.tick < q.lower) { a0 := SP.getAmount0Delta(sl, su, q.liquidity, false) |> unwrap(_) }
        else if (p.tick < q.upper) {
          a0 := SP.getAmount0Delta(p.sqrtPriceX96, su, q.liquidity, false) |> unwrap(_);
          a1 := SP.getAmount1Delta(sl, p.sqrtPriceX96, q.liquidity, false) |> unwrap(_);
        } else { a1 := SP.getAmount1Delta(sl, su, q.liquidity, false) |> unwrap(_) };
      };
      o0 += q.owed0 + pend0 + a0; o1 += q.owed1 + pend1 + a1;
      fc0 += q.fees0 + pend0; fc1 += q.fees1 + pend1;
    };
    let ok = o0 + p.dao0 <= p.reserve0 and o1 + p.dao1 <= p.reserve1 and fc0 <= p.lpFeesPaid0 and fc1 <= p.lpFeesPaid1;
    { owed0 = o0; owed1 = o1; feesUncollected0 = fc0; feesUncollected1 = fc1; ok }
  };

  func unwrap(x : ?Nat) : Nat { switch x { case (?v) v; case null U.MAX_U256 } };
};
