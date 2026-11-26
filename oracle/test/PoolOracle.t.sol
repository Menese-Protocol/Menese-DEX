// SPDX-License-Identifier: GPL-2.0-or-later
pragma solidity =0.7.6;
pragma abicoder v2;

import '../v3-core/contracts/UniswapV3Factory.sol';
import '../v3-core/contracts/UniswapV3Pool.sol';
import '../v3-core/contracts/test/TestERC20.sol';

interface Vm2 {
    function readFileBinary(string calldata) external view returns (bytes memory);
    function writeFileBinary(string calldata, bytes calldata) external;
    function envString(string calldata) external view returns (string memory);
    function snapshotState() external returns (uint256);
    function revertToState(uint256) external returns (bool);
}

/// Owns one position (v3 keys positions by owner, lower, upper): one Holder per position id.
contract Holder {
    function burn(UniswapV3Pool p, int24 lo, int24 hi, uint128 a) external returns (uint256, uint256) { return p.burn(lo, hi, a); }
    function collect(UniswapV3Pool p, int24 lo, int24 hi, uint128 a, uint128 b) external returns (uint128, uint128) {
        return p.collect(address(this), lo, hi, a, b);
    }
}

/// Runs an op file against a real UniswapV3Pool (v3-core, unmodified) and writes one row per op:
/// status byte + 22 words: a0, a1, sqrtP, tick, liquidity, fg0, fg1, dao0, dao1,
/// position(liquidity, in0, in1, owed0, owed1), tickA(gross, net, out0, out1), tickB(gross, net, out0, out1),
/// pool token balances (token0, token1).
/// Op rows are 7 words: kind, id, lower, upper, amount, x, y. kind 9 = init(fee=id, sqrtP=x, daoDen=y).
/// kind 4 = quote: the swap of kind 3 run on a saved state, then the state goes back to it (gate 3).
contract PoolOracleRun {
    Vm2 constant vm = Vm2(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);
    UniswapV3Factory f;
    UniswapV3Pool pool;
    TestERC20 t0;
    TestERC20 t1;
    mapping(uint256 => Holder) holders;

    function w(bytes memory b, uint256 i) internal pure returns (uint256 x) { assembly { x := mload(add(add(b, 32), mul(i, 32))) } }

    function holder(uint256 id) internal returns (Holder h) {
        h = holders[id];
        if (address(h) == address(0)) { h = new Holder(); holders[id] = h; }
    }

    function uniswapV3MintCallback(uint256 a0, uint256 a1, bytes calldata) external {
        if (a0 > 0) t0.transfer(msg.sender, a0);
        if (a1 > 0) t1.transfer(msg.sender, a1);
    }

    function uniswapV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        if (a0 > 0) t0.transfer(msg.sender, uint256(a0));
        if (a1 > 0) t1.transfer(msg.sender, uint256(a1));
    }

    function put(bytes memory o, uint256 off, uint256 k, uint256 v) internal pure { assembly { mstore(add(add(o, 33), add(off, mul(k, 32))), v) } }

    function snapshot(bytes memory o, uint256 off, uint256 id, int24 ta, int24 tb) internal view {
        (uint160 sp, int24 tk, , , , , ) = pool.slot0();
        put(o, off, 2, sp); put(o, off, 3, uint256(int256(tk)));
        put(o, off, 4, pool.liquidity());
        put(o, off, 5, pool.feeGrowthGlobal0X128()); put(o, off, 6, pool.feeGrowthGlobal1X128());
        (uint128 p0, uint128 p1) = pool.protocolFees(); put(o, off, 7, p0); put(o, off, 8, p1);
        if (address(holders[id]) != address(0)) {
            (uint128 l, uint256 i0, uint256 i1, uint128 o0, uint128 o1) = pool.positions(keccak256(abi.encodePacked(address(holders[id]), ta, tb)));
            put(o, off, 9, l); put(o, off, 10, i0); put(o, off, 11, i1); put(o, off, 12, o0); put(o, off, 13, o1);
        }
        tickWords(o, off, 14, ta); tickWords(o, off, 18, tb);
        put(o, off, 22, t0.balanceOf(address(pool))); put(o, off, 23, t1.balanceOf(address(pool)));
    }

    function tickWords(bytes memory o, uint256 off, uint256 k, int24 t) internal view {
        (uint128 g, int128 n, uint256 o0, uint256 o1, , , , ) = pool.ticks(t);
        put(o, off, k, g); put(o, off, k + 1, uint256(int256(n))); put(o, off, k + 2, o0); put(o, off, k + 3, o1);
    }

    function test_pool_ops() public {
        string memory dir = vm.envString('POOL_DIR');
        bytes memory ops = vm.readFileBinary(string(abi.encodePacked(dir, '/ops.bin')));
        uint256 n = ops.length / 224;
        bytes memory o = new bytes(n * 769);
        f = new UniswapV3Factory();
        t0 = new TestERC20(type(uint256).max / 2);
        t1 = new TestERC20(type(uint256).max / 2);
        if (address(t1) < address(t0)) (t0, t1) = (t1, t0);
        for (uint256 r = 0; r < n; r++) {
            uint256 kind = w(ops, r * 7);
            uint256 id = w(ops, r * 7 + 1);
            int24 lo = int24(int256(w(ops, r * 7 + 2)));
            int24 hi = int24(int256(w(ops, r * 7 + 3)));
            uint256 amt = w(ops, r * 7 + 4);
            uint256 x = w(ops, r * 7 + 5);
            uint256 y = w(ops, r * 7 + 6);
            uint256 off = r * 769;
            bool ok = true;
            if (kind == 9) {
                pool = UniswapV3Pool(f.createPool(address(t0), address(t1), uint24(id)));
                pool.initialize(uint160(x));
                pool.setFeeProtocol(uint8(y), uint8(y));
            } else if (kind == 0) {
                Holder h = holder(id);
                try pool.mint(address(h), lo, hi, uint128(amt), '') returns (uint256 a0, uint256 a1) { put(o, off, 0, a0); put(o, off, 1, a1); } catch { ok = false; }
            } else if (kind == 1) {
                Holder h = holder(id);
                try h.burn(pool, lo, hi, uint128(amt)) returns (uint256 a0, uint256 a1) { put(o, off, 0, a0); put(o, off, 1, a1); } catch { ok = false; }
            } else if (kind == 2) {
                Holder h = holder(id);
                try h.collect(pool, lo, hi, uint128(x), uint128(y)) returns (uint128 a0, uint128 a1) { put(o, off, 0, a0); put(o, off, 1, a1); } catch { ok = false; }
            } else if (kind == 3) {
                try pool.swap(address(this), id != 0, int256(amt), uint160(x), '') returns (int256 a0, int256 a1) { put(o, off, 0, uint256(a0)); put(o, off, 1, uint256(a1)); } catch { ok = false; }
            } else if (kind == 4) {
                uint256 snap = vm.snapshotState();
                try pool.swap(address(this), id != 0, int256(amt), uint160(x), '') returns (int256 a0, int256 a1) { put(o, off, 0, uint256(a0)); put(o, off, 1, uint256(a1)); } catch { ok = false; }
                require(vm.revertToState(snap), 'revert to state');
            }
            if (ok) o[off] = 0x01;
            snapshot(o, off, id, lo, hi);
        }
        vm.writeFileBinary(string(abi.encodePacked(dir, '/sol.bin')), o);
    }
}
