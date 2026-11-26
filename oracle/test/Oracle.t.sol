// SPDX-License-Identifier: GPL-2.0-or-later
pragma solidity =0.7.6;
pragma abicoder v2;

import '../src/Harness.sol';
import 'v3/TickMath.sol';

interface Vm {
    function readFileBinary(string calldata) external view returns (bytes memory);
    function writeFileBinary(string calldata, bytes calldata) external;
    function envUint(string calldata) external view returns (uint256);
    function envString(string calldata) external view returns (string memory);
}

/// Reads ../.tmp/oracle-io/<fn>/in_<k>.bin, writes out_<k>.bin.
/// Input: N rows of W 32-byte big-endian words (W = arity of fn), packed.
/// Output: N rows of 1 status byte (1 = returned, 0 = reverted) + 4 words (unused words are zero).
contract OracleRun {
    Vm constant vm = Vm(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);
    Harness h;
    uint256 constant G = 3_000_000;

    function setUp() public { h = new Harness(); }

    function word(bytes memory b, uint256 ix) internal pure returns (uint256 w) {
        assembly { w := mload(add(add(b, 32), mul(ix, 32))) }
    }

    function putRow(bytes memory o, uint256 row, bool ok, uint256 a, uint256 b, uint256 c, uint256 d) internal pure {
        uint256 off = row * 129;
        o[off] = ok ? bytes1(0x01) : bytes1(0x00);
        assembly {
            let p := add(add(o, 33), off)
            mstore(p, a) mstore(add(p, 32), b) mstore(add(p, 64), c) mstore(add(p, 96), d)
        }
    }

    function i(uint256 x) internal pure returns (int256) { return int256(x); }
    function u(int256 x) internal pure returns (uint256) { return uint256(x); }

    function one(uint256 fn, bytes memory inp, uint256 r, bytes memory o) internal view {
        if (fn == 0) {
            try h.sqrtAt(int24(i(word(inp, r)))) returns (uint160 v) { putRow(o, r, true, v, 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); }
        } else if (fn == 1) {
            try h.tickAt(uint160(word(inp, r))) returns (int24 v) { putRow(o, r, true, u(v), 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); }
        } else if (fn == 2) {
            try h.mulDiv{gas: G}(word(inp, 3 * r), word(inp, 3 * r + 1), word(inp, 3 * r + 2)) returns (uint256 v) { putRow(o, r, true, v, 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); }
        } else if (fn == 3) {
            try h.mulDivUp{gas: G}(word(inp, 3 * r), word(inp, 3 * r + 1), word(inp, 3 * r + 2)) returns (uint256 v) { putRow(o, r, true, v, 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); }
        } else if (fn == 4 || fn == 5) {
            uint160 a = uint160(word(inp, 4 * r)); uint160 b = uint160(word(inp, 4 * r + 1));
            uint128 l = uint128(word(inp, 4 * r + 2)); bool up = word(inp, 4 * r + 3) != 0;
            if (fn == 4) { try h.amt0{gas: G}(a, b, l, up) returns (uint256 v) { putRow(o, r, true, v, 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); } }
            else { try h.amt1{gas: G}(a, b, l, up) returns (uint256 v) { putRow(o, r, true, v, 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); } }
        } else if (fn == 6 || fn == 7) {
            uint160 a = uint160(word(inp, 3 * r)); uint160 b = uint160(word(inp, 3 * r + 1));
            int128 l = int128(i(word(inp, 3 * r + 2)));
            if (fn == 6) { try h.amt0s{gas: G}(a, b, l) returns (int256 v) { putRow(o, r, true, u(v), 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); } }
            else { try h.amt1s{gas: G}(a, b, l) returns (int256 v) { putRow(o, r, true, u(v), 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); } }
        } else if (fn == 8 || fn == 9) {
            uint160 p = uint160(word(inp, 4 * r)); uint128 l = uint128(word(inp, 4 * r + 1));
            uint256 x = word(inp, 4 * r + 2); bool z = word(inp, 4 * r + 3) != 0;
            if (fn == 8) { try h.nextIn{gas: G}(p, l, x, z) returns (uint160 v) { putRow(o, r, true, v, 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); } }
            else { try h.nextOut{gas: G}(p, l, x, z) returns (uint160 v) { putRow(o, r, true, v, 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); } }
        } else if (fn == 10) {
            try h.step{gas: G}(uint160(word(inp, 5 * r)), uint160(word(inp, 5 * r + 1)), uint128(word(inp, 5 * r + 2)), i(word(inp, 5 * r + 3)), uint24(word(inp, 5 * r + 4)))
                returns (uint160 n, uint256 ai, uint256 ao, uint256 fa) { putRow(o, r, true, n, ai, ao, fa); }
                catch { putRow(o, r, false, 0, 0, 0, 0); }
        } else if (fn == 11) {
            try h.addDelta{gas: G}(uint128(word(inp, 2 * r)), int128(i(word(inp, 2 * r + 1)))) returns (uint128 v) { putRow(o, r, true, v, 0, 0, 0); } catch { putRow(o, r, false, 0, 0, 0, 0); }
        } else {
            revert('unknown fn');
        }
    }

    /// ORACLE_FN = function index, ORACLE_DIR = folder name, ORACLE_CHUNKS = chunk count, ORACLE_ARITY = words per row.
    function test_vectors() public {
        uint256 fn = vm.envUint('ORACLE_FN');
        string memory dir = vm.envString('ORACLE_DIR');
        uint256 chunks = vm.envUint('ORACLE_CHUNKS');
        uint256 arity = vm.envUint('ORACLE_ARITY');
        for (uint256 k = 0; k < chunks; k++) {
            uint256 fmp;
            assembly { fmp := mload(0x40) }
            string memory base = string(abi.encodePacked('../.tmp/oracle-io/', dir, '/'));
            bytes memory inp = vm.readFileBinary(string(abi.encodePacked(base, 'in_', toStr(k), '.bin')));
            uint256 n = inp.length / (32 * arity);
            require(n * 32 * arity == inp.length, 'bad input length');
            bytes memory o = new bytes(n * 129);
            for (uint256 r = 0; r < n; r++) one(fn, inp, r, o);
            vm.writeFileBinary(string(abi.encodePacked(base, 'sol_', toStr(k), '.bin')), o);
            assembly { mstore(0x40, fmp) }
        }
    }

    /// Every tick: 20-byte getSqrtRatioAtTick(t) for t = MIN_TICK..MAX_TICK, then for each t
    /// getTickAtSqrtRatio at ratio(t)-1, ratio(t), ratio(t)+1 as 4 bytes (status, int24 big-endian).
    function test_tick_sweep() public {
        int256 lo = TickMath.MIN_TICK;
        int256 hi = TickMath.MAX_TICK;
        uint256 per = 100000;
        uint256 k = 0;
        for (int256 s = lo; s <= hi; s += int256(per)) {
            uint256 fmp;
            assembly { fmp := mload(0x40) }
            int256 e = s + int256(per) - 1; if (e > hi) e = hi;
            uint256 n = uint256(e - s + 1);
            bytes memory a = new bytes(n * 20);
            bytes memory b = new bytes(n * 12);
            for (uint256 j = 0; j < n; j++) {
                int24 t = int24(s + int256(j));
                uint160 p = TickMath.getSqrtRatioAtTick(t);
                assembly { mstore(add(add(a, 32), mul(j, 20)), shl(96, p)) }
                for (uint256 q = 0; q < 3; q++) {
                    uint256 pq = uint256(p) + q - 1;
                    uint256 off = j * 12 + q * 4;
                    if (pq >= TickMath.MIN_SQRT_RATIO && pq < TickMath.MAX_SQRT_RATIO) {
                        int24 tt = TickMath.getTickAtSqrtRatio(uint160(pq));
                        uint24 bits = uint24(tt);
                        b[off] = 0x01; b[off + 1] = bytes1(uint8(bits >> 16)); b[off + 2] = bytes1(uint8(bits >> 8)); b[off + 3] = bytes1(uint8(bits));
                    }
                }
            }
            vm.writeFileBinary(string(abi.encodePacked('../.tmp/oracle-io/sweep/sol_sqrt_', toStr(k), '.bin')), a);
            vm.writeFileBinary(string(abi.encodePacked('../.tmp/oracle-io/sweep/sol_tick_', toStr(k), '.bin')), b);
            assembly { mstore(0x40, fmp) }
            k++;
        }
    }

    function toStr(uint256 v) internal pure returns (string memory) {
        if (v == 0) return '0';
        bytes memory s = new bytes(78); uint256 n = 0;
        while (v > 0) { s[n++] = bytes1(uint8(48 + v % 10)); v /= 10; }
        bytes memory r = new bytes(n);
        for (uint256 j = 0; j < n; j++) r[j] = s[n - 1 - j];
        return string(r);
    }
}
