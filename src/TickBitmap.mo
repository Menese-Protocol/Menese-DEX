import Map "mo:core/Map";
import Int "mo:core/Int";
import Nat "mo:core/Nat";

module {

  public type Bitmap = Map.Map<Int, Nat>;

  func floorDiv(a : Int, b : Int) : Int {
    let d = a / b;
    if (a < 0 and a % b != 0) { d - 1 } else { d }
  };

  func floorMod(a : Int, b : Int) : Int {
    let m = a % b;
    if (m < 0) { m + b } else { m }
  };

  func position(compressedTick : Int) : (Int, Nat) {
    let wordPos : Int = if (compressedTick >= 0) {
      compressedTick / 256
    } else {
      (compressedTick - 255) / 256
    };
    let bitPos : Nat = Int.abs(compressedTick - wordPos * 256);
    (wordPos, bitPos)
  };

  public func flipTick(bitmap : Bitmap, tick : Int, tickSpacing : Int) {
    assert(floorMod(tick, tickSpacing) == 0);
    let compressed = floorDiv(tick, tickSpacing);
    let (wordPos, bitPos) = position(compressed);

    let mask : Nat = 2 ** bitPos;
    let current = switch (Map.get(bitmap, Int.compare, wordPos)) {
      case (?v) v;
      case null 0;
    };
    let updated = if ((current / mask) % 2 == 1) {
      current - mask
    } else {
      current + mask
    };

    if (updated == 0) {
      ignore Map.delete(bitmap, Int.compare, wordPos);
    } else {
      Map.add(bitmap, Int.compare, wordPos, updated);
    };
  };

  public func nextInitializedTickWithinOneWord(
    bitmap : Bitmap,
    compressedTick : Int,
    lte : Bool
  ) : (Int, Bool) {
    let (wordPos, bitPos) = position(compressedTick);

    let word = switch (Map.get(bitmap, Int.compare, wordPos)) {
      case (?v) v;
      case null 0;
    };

    if (lte) {
      let mask : Nat = (2 ** (bitPos + 1)) - 1;
      let masked = word % (mask + 1);

      if (masked == 0) {
        (wordPos * 256 - 1, false)
      } else {
        let msb = mostSignificantBit(masked);
        (wordPos * 256 + msb, true)
      };
    } else {
      let mask : Nat = if (bitPos >= 255) { 0 }
        else { ((2 ** 256) - 1) - ((2 ** (bitPos + 1)) - 1) };
      let masked = if (mask == 0) { 0 } else {
        (word / (2 ** (bitPos + 1))) * (2 ** (bitPos + 1))
      };

      if (masked == 0) {
        (wordPos * 256 + 255, false)
      } else {
        let lsb = leastSignificantBit(masked);
        (wordPos * 256 + lsb, true)
      };
    };
  };

  func mostSignificantBit(x : Nat) : Nat {
    assert(x > 0);
    var val = x;
    var msb : Nat = 0;

    if (val >= 2 ** 128) { val := val / (2 ** 128); msb += 128; };
    if (val >= 2 ** 64)  { val := val / (2 ** 64);  msb += 64;  };
    if (val >= 2 ** 32)  { val := val / (2 ** 32);  msb += 32;  };
    if (val >= 2 ** 16)  { val := val / (2 ** 16);  msb += 16;  };
    if (val >= 2 ** 8)   { val := val / (2 ** 8);   msb += 8;   };
    if (val >= 2 ** 4)   { val := val / (2 ** 4);   msb += 4;   };
    if (val >= 2 ** 2)   { val := val / (2 ** 2);   msb += 2;   };
    if (val >= 2)        { msb += 1; };

    msb
  };

  func leastSignificantBit(x : Nat) : Nat {
    assert(x > 0);
    var val = x;
    var lsb : Nat = 0;

    if (val % (2 ** 128) == 0) { val := val / (2 ** 128); lsb += 128; };
    if (val % (2 ** 64) == 0)  { val := val / (2 ** 64);  lsb += 64;  };
    if (val % (2 ** 32) == 0)  { val := val / (2 ** 32);  lsb += 32;  };
    if (val % (2 ** 16) == 0)  { val := val / (2 ** 16);  lsb += 16;  };
    if (val % (2 ** 8) == 0)   { val := val / (2 ** 8);   lsb += 8;   };
    if (val % (2 ** 4) == 0)   { val := val / (2 ** 4);   lsb += 4;   };
    if (val % (2 ** 2) == 0)   { val := val / (2 ** 2);   lsb += 2;   };
    if (val % 2 == 0)          { lsb += 1; };

    lsb
  };

  public func isInitialized(bitmap : Bitmap, tick : Int, tickSpacing : Int) : Bool {
    assert(floorMod(tick, tickSpacing) == 0);
    let compressed = floorDiv(tick, tickSpacing);
    let (wordPos, bitPos) = position(compressed);
    let word = switch (Map.get(bitmap, Int.compare, wordPos)) {
      case (?v) v;
      case null 0;
    };
    (word / (2 ** bitPos)) % 2 == 1
  };
};
