/// Curve.mo: the launch bonding curve. Pure functions over a curve record.
///
/// Constant product with virtual reserves: q starts at Q0, t at T0, k = Q0 * T0. S tokens are sold on
/// the curve, L = Tg - Tg^2 / T0 (Tg = T0 - S) go to the pool at graduation. Rounding always favours the
/// curve: q * t >= k at all times, so the real quote reserve q - Q0 never goes below zero.

import Nat "mo:core/Nat";
import Array "mo:core/Array";

module {

  public type Curve = {
    q0 : Nat;
    t0 : Nat;
    s : Nat;
    feeBps : Nat;
    var q : Nat;
    var t : Nat;
    var sold : Nat;
  };

  public func new(q0 : Nat, t0 : Nat, s : Nat, feeBps : Nat) : Curve {
    { q0; t0; s; feeBps; var q = q0; var t = t0; var sold = 0 };
  };

  /// Share of the supply sold on the curve, in basis points (the published pump.fun shape).
  public let SHARE_BPS : Nat = 7931;

  /// Curve parameters from the graduation target r and the supply n: (q0, t0, s), with
  /// s = n * 7931 / 10^4, t0 = s^2 / (2s - n) (so that s + poolTokens = n), q0 = r * (t0 - s) / s.
  public func params(r : Nat, n : Nat) : (Nat, Nat, Nat) {
    let s = (n * SHARE_BPS) / 10_000;
    let t0 = (s * s) / (2 * s - n : Nat);
    let q0 = (r * (t0 - s : Nat)) / s;
    (q0, t0, s);
  };

  /// floor(sqrt(n)) (Newton's method from a power of two above the root).
  public func isqrt(n : Nat) : Nat {
    if (n < 2) return n;
    var bits = 0;
    var m = n;
    while (m > 0) { m /= 2; bits += 1 };
    var x = 2 ** ((bits + 1) / 2);
    label newton loop {
      let y = (x + n / x) / 2;
      if (y >= x) break newton;
      x := y;
    };
    x;
  };

  /// sqrtPriceX96 of the graduation pool: floor(sqrt(a1 * 2^192 / a0)), price = token1 per token0.
  public func sqrtPriceX96(a0 : Nat, a1 : Nat) : Nat { isqrt((a1 * 2 ** 192) / a0) };

  func ceilDiv(a : Nat, b : Nat) : Nat { (a + b - 1) / b };

  public func k(c : Curve) : Nat { c.q0 * c.t0 };

  /// Tokens left for the pool at graduation.
  public func poolTokens(c : Curve) : Nat { let tg = c.t0 - c.s : Nat; tg - (tg * tg) / c.t0 };

  /// Total supply of a launch: S + L.
  public func supply(c : Curve) : Nat { c.s + poolTokens(c) };

  public func fee(c : Curve, amount : Nat) : Nat { ceilDiv(amount * c.feeBps, 10_000) };

  /// Tokens a net quote amount buys at the current state, before the S cap.
  public func tokensFor(c : Curve, net : Nat) : Nat { c.t - ceilDiv(k(c), c.q + net) };

  /// Real quote reserve.
  public func realQuote(c : Curve) : Nat { c.q - c.q0 };

  public type Buy = { out : Nat; used : Nat; back : Nat; fee : Nat; graduates : Bool };

  /// Plans a buy of `gross` quote. A buy reaching S uses the smallest gross whose net buys the rest of S.
  public func planBuy(c : Curve, gross : Nat) : Buy {
    let left = c.s - c.sold : Nat;
    let f = Nat.min(fee(c, gross), gross);
    let out = tokensFor(c, gross - f);
    if (out < left) return { out; used = gross; back = 0; fee = f; graduates = false };
    var lo = 0;
    var hi = gross;
    while (hi - lo > 1) {
      let m = (lo + hi) / 2;
      let fm = Nat.min(fee(c, m), m);
      if (tokensFor(c, m - fm) >= left) hi := m else lo := m;
    };
    let fu = Nat.min(fee(c, hi), hi);
    { out = left; used = hi; back = gross - hi; fee = fu; graduates = true };
  };

  public func applyBuy(c : Curve, b : Buy) { c.q += b.used - b.fee; c.t -= b.out; c.sold += b.out };

  public type Sell = { gross : Nat; out : Nat; fee : Nat };

  /// Plans a sale of n tokens back to the curve; `n` must not exceed what the curve has sold.
  public func planSell(c : Curve, n : Nat) : ?Sell {
    if (n > c.sold) return null;
    let gross = c.q - ceilDiv(k(c), c.t + n) : Nat;
    let f = Nat.min(fee(c, gross), gross);
    ?{ gross; out = gross - f; fee = f };
  };

  public func applySell(c : Curve, n : Nat, s : Sell) { c.q -= s.gross; c.t += n; c.sold -= n };

  /// fills: (id, tokens, fee). The round's rate is `rateQuote` quote per `rateTokens` tokens. `pricedOut` is X minus
  /// the tokens delivered: moved off the curve, held for the graduation pool.
  public type Opening = {
    fills : [(Nat, Nat, Nat)];
    net : Nat;
    tokens : Nat;
    delivered : Nat;
    pricedOut : Nat;
    rateQuote : Nat;
    rateTokens : Nat;
  };

  /// The opening round's rate for a round total b (after fees): (X, rateQuote, rateTokens). X is the tokens b buys
  /// (capped at S). The rate is the curve's price after the round, q1 / t1 with q1 = q + b and t1 = t - X, unless
  /// the average b / X is higher: then the average. Each buyer gets floor(net * rateTokens / rateQuote), so the
  /// round delivers at most X tokens, and none at a price below the curve's price after the round.
  public func openingRate(c : Curve, b : Nat) : (Nat, Nat, Nat) {
    let x = Nat.min(tokensFor(c, b), c.s - c.sold : Nat);
    let q1 = c.q + b;
    let t1 = c.t - x : Nat;
    if (b * t1 <= x * q1) (x, q1, t1) else (x, b, x);
  };

  /// Opening round: every buy (id, gross) at one rate (openingRate).
  public func planOpening(c : Curve, buys : [(Nat, Nat)]) : Opening {
    var b = 0;
    let nets = Array.map<(Nat, Nat), (Nat, Nat, Nat)>(buys, func((id, g)) { let f = Nat.min(fee(c, g), g); b += g - f; (id, g - f, f) });
    let (x, rq, rt) = openingRate(c, b);
    var d = 0;
    let fills = Array.map<(Nat, Nat, Nat), (Nat, Nat, Nat)>(nets, func((id, n, f)) { let got = if (rq == 0) 0 else (n * rt) / rq; d += got; (id, got, f) });
    { fills; net = b; tokens = x; delivered = d; pricedOut = x - d : Nat; rateQuote = rq; rateTokens = rt };
  };

  /// What a buy of `gross` gets in the opening round when the round already holds `roundNet` and no other buy
  /// joins: (tokens, fee). Each further buy raises the round's rate, so this is the most the buy can get.
  public func openingQuote(c : Curve, roundNet : Nat, gross : Nat) : (Nat, Nat) {
    let f = Nat.min(fee(c, gross), gross);
    let n = gross - f : Nat;
    let (_, rq, rt) = openingRate(c, roundNet + n);
    (if (rq == 0) 0 else (n * rt) / rq, f);
  };

  /// The curve moves as one buy of the round's total: q += B, t -= X, sold += X. The tokens X counts beyond
  /// those delivered stay out of the curve (Opening.pricedOut).
  public func applyOpening(c : Curve, o : Opening) { c.q += o.net; c.t -= o.tokens; c.sold += o.tokens };
};
