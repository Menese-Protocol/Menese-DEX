// SPDX-License-Identifier: GPL-2.0-or-later
pragma solidity =0.7.6;
pragma abicoder v2;

import '../v3-core/contracts/UniswapV3Factory.sol';
import '../v3-core/contracts/UniswapV3Pool.sol';
import '../v3-core/contracts/test/TestERC20.sol';

/// Owns one position (v3 keys positions by owner, lower, upper): one Holder per position id.
contract StepHolder {
    function burn(UniswapV3Pool p, int24 lo, int24 hi, uint128 a) external returns (uint256, uint256) { return p.burn(lo, hi, a); }
    function collect(UniswapV3Pool p, int24 lo, int24 hi, uint128 a, uint128 b) external returns (uint128, uint128) {
        return p.collect(address(this), lo, hi, a, b);
    }
}

/// Runs ops against a real UniswapV3Pool (v3-core, unmodified) on a node that keeps its state between transactions,
/// a chunk per transaction, and emits one Row log per op: the row PoolOracle.t.sol writes (status byte + 24 words:
/// a0, a1, sqrtP, tick, liquidity, fg0, fg1, dao0, dao1, position(liquidity, in0, in1, owed0, owed1),
/// tickA(gross, net, out0, out1), tickB(gross, net, out0, out1), pool token balances), then the crossed ticks:
/// a count word and, for every initialized tick t with min(tick before, tick after) <= t <= max(...), the words
/// t, liquidityGross, liquidityNet, feeGrowthOutside0, feeGrowthOutside1.
/// Op rows are 7 words: kind, id, lower, upper, amount, x, y. kind 9 = init(fee=id, sqrtP=x, daoDen=y).
/// kind 4 = quote: the swap of kind 3 run in a self-call that reverts with its amounts (v3-periphery's Quoter
/// pattern), so the pool is left as it was.
contract PoolOracleStep {
    event Row(uint256 indexed i, bytes row);

    UniswapV3Factory f;
    UniswapV3Pool public pool;
    TestERC20 t0;
    TestERC20 t1;
    mapping(uint256 => StepHolder) holders;

    constructor() {
        f = new UniswapV3Factory();
        t0 = new TestERC20(type(uint256).max / 2);
        t1 = new TestERC20(type(uint256).max / 2);
        if (address(t1) < address(t0)) (t0, t1) = (t1, t0);
    }

    function holder(uint256 id) internal returns (StepHolder h) {
        h = holders[id];
        if (address(h) == address(0)) { h = new StepHolder(); holders[id] = h; }
    }

    function uniswapV3MintCallback(uint256 a0, uint256 a1, bytes calldata) external {
        if (a0 > 0) t0.transfer(msg.sender, a0);
        if (a1 > 0) t1.transfer(msg.sender, a1);
    }

    function uniswapV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        if (a0 > 0) t0.transfer(msg.sender, uint256(a0));
        if (a1 > 0) t1.transfer(msg.sender, uint256(a1));
    }

    /// the quote: swap, then revert with (amount0, amount1); only this contract calls it
    function quoteSwap(bool z, int256 amt, uint160 lim) external {
        require(msg.sender == address(this), 'self only');
        (int256 a0, int256 a1) = pool.swap(address(this), z, amt, lim, '');
        assembly { let p := mload(0x40) mstore(p, a0) mstore(add(p, 32), a1) revert(p, 64) }
    }

    function w(bytes calldata b, uint256 i) internal pure returns (uint256 x) {
        bytes memory word = b[i * 32:i * 32 + 32];
        assembly { x := mload(add(word, 32)) }
    }

    function put(bytes memory o, uint256 k, uint256 v) internal pure { assembly { mstore(add(add(o, 33), mul(k, 32)), v) } }

    function snapshot(bytes memory o, uint256 id, int24 ta, int24 tb) internal view {
        (uint160 sp, int24 tk, , , , , ) = pool.slot0();
        put(o, 2, sp); put(o, 3, uint256(int256(tk)));
        put(o, 4, pool.liquidity());
        put(o, 5, pool.feeGrowthGlobal0X128()); put(o, 6, pool.feeGrowthGlobal1X128());
        (uint128 p0, uint128 p1) = pool.protocolFees(); put(o, 7, p0); put(o, 8, p1);
        if (address(holders[id]) != address(0)) {
            (uint128 l, uint256 i0, uint256 i1, uint128 o0, uint128 o1) = pool.positions(keccak256(abi.encodePacked(address(holders[id]), ta, tb)));
            put(o, 9, l); put(o, 10, i0); put(o, 11, i1); put(o, 12, o0); put(o, 13, o1);
        }
        tickWords(o, 14, ta); tickWords(o, 18, tb);
        put(o, 22, t0.balanceOf(address(pool))); put(o, 23, t1.balanceOf(address(pool)));
    }

    function tickWords(bytes memory o, uint256 k, int24 t) internal view {
        (uint128 g, int128 n, uint256 o0, uint256 o1, , , , ) = pool.ticks(t);
        put(o, k, g); put(o, k + 1, uint256(int256(n))); put(o, k + 2, o0); put(o, k + 3, o1);
    }

    /// every initialized tick in [lo, hi], from the pool's own bitmap, as 5 words each after a count word
    function writeTick(bytes memory out, uint256 at, int24 t) internal view {
        (uint128 g, int128 nt, uint256 o0, uint256 o1, , , , ) = pool.ticks(t);
        uint256 tw = uint256(int256(t)); uint256 gw = uint256(g); uint256 nw = uint256(int256(nt));
        assembly {
            let q := add(out, at)
            mstore(q, tw) mstore(add(q, 32), gw) mstore(add(q, 64), nw) mstore(add(q, 96), o0) mstore(add(q, 128), o1)
        }
    }

    function crossed(int24 a, int24 b) internal view returns (bytes memory out) {
        int24 lo = a < b ? a : b;
        int24 hi = a < b ? b : a;
        int24 sp = pool.tickSpacing();
        int24 clo = lo / sp; if (lo < 0 && lo % sp != 0) clo--;
        int24 chi = hi / sp; if (hi < 0 && hi % sp != 0) chi--;
        // two passes over the bitmap: count, then one allocation and in-place writes, so the gas is linear in the
        // number of crossed ticks (growing the buffer once per tick made memory, and its gas, quadratic)
        uint256 n = 0;
        for (int16 wp = int16(clo >> 8); wp <= int16(chi >> 8); wp++) {
            uint256 word = pool.tickBitmap(wp);
            if (word != 0) {
                for (uint256 bit = 0; bit < 256; bit++) {
                    if (word & (1 << bit) == 0) continue;
                    int24 t = (int24(wp) * 256 + int24(int256(bit))) * sp;
                    if (t < lo || t > hi) continue;
                    n++;
                }
            }
            if (wp == type(int16).max) break;
        }
        out = new bytes(32 + n * 160);
        assembly { mstore(add(out, 32), n) }
        uint256 at = 64;
        for (int16 wp = int16(clo >> 8); wp <= int16(chi >> 8); wp++) {
            uint256 word = pool.tickBitmap(wp);
            if (word != 0) {
                for (uint256 bit = 0; bit < 256; bit++) {
                    if (word & (1 << bit) == 0) continue;
                    int24 t = (int24(wp) * 256 + int24(int256(bit))) * sp;
                    if (t < lo || t > hi) continue;
                    writeTick(out, at, t);
                    at += 160;
                }
            }
            if (wp == type(int16).max) break;
        }
    }

    function stepChunk(bytes calldata ops, uint256 base) external {
        uint256 n = ops.length / 224;
        for (uint256 r = 0; r < n; r++) {
            uint256 kind = w(ops, r * 7);
            uint256 id = w(ops, r * 7 + 1);
            int24 lo = int24(int256(w(ops, r * 7 + 2)));
            int24 hi = int24(int256(w(ops, r * 7 + 3)));
            uint256 amt = w(ops, r * 7 + 4);
            uint256 x = w(ops, r * 7 + 5);
            uint256 y = w(ops, r * 7 + 6);
            bytes memory o = new bytes(769);
            bool ok = true;
            bool had = address(pool) != address(0);
            int24 pre = 0;
            if (had) (, pre, , , , , ) = pool.slot0();
            if (kind == 9) {
                pool = UniswapV3Pool(f.createPool(address(t0), address(t1), uint24(id)));
                pool.initialize(uint160(x));
                pool.setFeeProtocol(uint8(y), uint8(y));
            } else if (kind == 0) {
                StepHolder h = holder(id);
                try pool.mint(address(h), lo, hi, uint128(amt), '') returns (uint256 a0, uint256 a1) { put(o, 0, a0); put(o, 1, a1); } catch { ok = false; }
            } else if (kind == 1) {
                StepHolder h = holder(id);
                try h.burn(pool, lo, hi, uint128(amt)) returns (uint256 a0, uint256 a1) { put(o, 0, a0); put(o, 1, a1); } catch { ok = false; }
            } else if (kind == 2) {
                StepHolder h = holder(id);
                try h.collect(pool, lo, hi, uint128(x), uint128(y)) returns (uint128 a0, uint128 a1) { put(o, 0, a0); put(o, 1, a1); } catch { ok = false; }
            } else if (kind == 3) {
                try pool.swap(address(this), id != 0, int256(amt), uint160(x), '') returns (int256 a0, int256 a1) { put(o, 0, uint256(a0)); put(o, 1, uint256(a1)); } catch { ok = false; }
            } else if (kind == 4) {
                try this.quoteSwap(id != 0, int256(amt), uint160(x)) { ok = false; } catch (bytes memory why) {
                    if (why.length == 64) {
                        (int256 a0, int256 a1) = abi.decode(why, (int256, int256));
                        put(o, 0, uint256(a0)); put(o, 1, uint256(a1));
                    } else ok = false;
                }
            }
            if (ok) o[0] = 0x01;
            snapshot(o, id, lo, hi);
            bytes memory tail = new bytes(32);
            if (had && kind != 9) {
                (, int24 post, , , , , ) = pool.slot0();
                tail = crossed(pre, post);
            }
            emit Row(base + r, abi.encodePacked(o, tail));
        }
    }
}
