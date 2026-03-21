// TickBitmap.mo — Efficient lookup of initialized ticks
// Port of Uniswap V3 TickBitmap.sol to Motoko
//
// Each "word" covers 256 ticks. A bit is set if that tick has liquidity
// referencing it (i.e., at least one position starts or ends there).
// The swap loop uses this to skip over empty ticks efficiently.

import Map "mo:core/Map";
import Int "mo:core/Int";
import Nat "mo:core/Nat";

module {

  /// A bitmap stored as a map of word positions to 256-bit Nat values.
  /// Key = wordPosition (tick / tickSpacing / 256)
  /// Value = 256-bit bitmap where bit N means tick (wordPos * 256 + N) is initialized
  public type Bitmap = Map.Map<Int, Nat>;

  // ========================================
  // POSITION HELPERS
  // ========================================

  /// Get the word position and bit position for a given compressed tick.
  /// compressedTick = tick / tickSpacing (must be pre-divided)
  func position(compressedTick : Int) : (Int, Nat) {
    // wordPos = compressedTick >> 8 (divide by 256, floor toward negative)
    let wordPos : Int = if (compressedTick >= 0) {
      compressedTick / 256
    } else {
      (compressedTick - 255) / 256
    };
    // bitPos = compressedTick % 256 (always non-negative)
    let bitPos : Nat = Int.abs(compressedTick - wordPos * 256);
    (wordPos, bitPos)
  };

  // ========================================
  // FLIP TICK
  // ========================================

  /// Toggle the initialized state of a tick in the bitmap.
  /// Called when a position is created or removed that references this tick.
  /// tick must be divisible by tickSpacing.
  public func flipTick(bitmap : Bitmap, tick : Int, tickSpacing : Int) {
    assert(tick % tickSpacing == 0);
    let compressed = tick / tickSpacing;
    let (wordPos, bitPos) = position(compressed);

    // XOR the bit at bitPos
    let mask : Nat = 2 ** bitPos; // 1 << bitPos
    let current = switch (Map.get(bitmap, Int.compare, wordPos)) {
      case (?v) v;
      case null 0;
    };
    let updated = if ((current / mask) % 2 == 1) {
      // Bit is set → clear it
      current - mask
    } else {
      // Bit is clear → set it
      current + mask
    };

    if (updated == 0) {
      ignore Map.delete(bitmap, Int.compare, wordPos);
    } else {
      Map.add(bitmap, Int.compare, wordPos, updated);
    };
  };

  // ========================================
  // NEXT INITIALIZED TICK
  // ========================================

  /// Find the next initialized tick within the same word or adjacent words.
  /// compressedTick = tick / tickSpacing
  /// lte = true: search to the LEFT (lower ticks, for zeroForOne swaps)
  /// lte = false: search to the RIGHT (higher ticks, for oneForZero swaps)
  ///
  /// Returns (?nextCompressedTick, initialized)
  /// If no initialized tick found in this word, returns the boundary tick.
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
      // Search to the LEFT (lower bits, including current bit)
      // Mask: all bits at position <= bitPos
      let mask : Nat = (2 ** (bitPos + 1)) - 1;
      let masked = word % (mask + 1); // word & mask (keep only bits 0..bitPos)

      if (masked == 0) {
        // No initialized tick in this word to the left
        // Return one BELOW the leftmost of this word (enters previous word on next search)
        (wordPos * 256 - 1, false)
      } else {
        // Find the most significant bit (highest set bit in masked)
        let msb = mostSignificantBit(masked);
        (wordPos * 256 + msb, true)
      };
    } else {
      // Search to the RIGHT (higher bits, excluding current bit)
      // Mask: all bits at position > bitPos
      let mask : Nat = if (bitPos >= 255) { 0 }
        else { ((2 ** 256) - 1) - ((2 ** (bitPos + 1)) - 1) };
      let masked = if (mask == 0) { 0 } else {
        // word & mask: keep only bits (bitPos+1)..255
        (word / (2 ** (bitPos + 1))) * (2 ** (bitPos + 1))
      };

      if (masked == 0) {
        // No initialized tick in this word to the right
        // Return the rightmost tick of this word (boundary)
        (wordPos * 256 + 255, false)
      } else {
        // Find the least significant bit
        let lsb = leastSignificantBit(masked);
        (wordPos * 256 + lsb, true)
      };
    };
  };

  // ========================================
  // BIT SCANNING
  // ========================================

  /// Find the position of the most significant set bit (0-indexed from right).
  /// Returns 0 for input 1, returns 7 for input 128, etc.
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

  /// Find the position of the least significant set bit (0-indexed from right).
  func leastSignificantBit(x : Nat) : Nat {
    assert(x > 0);
    var val = x;
    var lsb : Nat = 0;

    // Count trailing zeros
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

  // ========================================
  // QUERY HELPERS
  // ========================================

  /// Check if a specific tick is initialized in the bitmap.
  public func isInitialized(bitmap : Bitmap, tick : Int, tickSpacing : Int) : Bool {
    assert(tick % tickSpacing == 0);
    let compressed = tick / tickSpacing;
    let (wordPos, bitPos) = position(compressed);
    let word = switch (Map.get(bitmap, Int.compare, wordPos)) {
      case (?v) v;
      case null 0;
    };
    (word / (2 ** bitPos)) % 2 == 1
  };
};
