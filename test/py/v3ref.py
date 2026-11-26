"""Second, independent implementation of the Uniswap v3-core math (gate 2, proof 2).

Written line by line from the v3-core Solidity (oracle/V3_CORE_COMMIT), emulating EVM words:
every uint256 operation is reduced mod 2^256 where Solidity 0.7 does not check it, casts truncate,
and FullMath.mulDiv runs its actual 512-bit algorithm (prod0/prod1, Newton inverse) rather than
an exact big-integer division. Raises Revert where Solidity reverts.
"""

M = 1 << 256
MAX256 = M - 1
MIN_TICK, MAX_TICK = -887272, 887272
MIN_SQRT_RATIO = 4295128739
MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342
Q96 = 1 << 96


class Revert(Exception):
    pass


def req(c):
    if not c:
        raise Revert()


def u160(x): return x & ((1 << 160) - 1)
def u128(x): return x & ((1 << 128) - 1)
def u24(x): return x & ((1 << 24) - 1)
def i24(x): x &= (1 << 24) - 1; return x - (1 << 24) if x >> 23 else x
def i256(x): x &= MAX256; return x - M if x >> 255 else x
def i128(x): x &= (1 << 128) - 1; return x - (1 << 128) if x >> 127 else x


def mulDiv(a, b, d):
    mm = (a * b) % MAX256 if MAX256 else 0           # mulmod(a, b, not(0))
    prod0 = (a * b) % M
    prod1 = (mm - prod0 - (1 if mm < prod0 else 0)) % M
    if prod1 == 0:
        req(d > 0)
        return prod0 // d
    req(d > prod1)
    remainder = (a * b) % d
    prod1 = (prod1 - (1 if remainder > prod0 else 0)) % M
    prod0 = (prod0 - remainder) % M
    twos = ((-d) % M) & d
    d = d // twos
    prod0 = prod0 // twos
    twos = (((0 - twos) % M) // twos + 1) % M
    prod0 |= (prod1 * twos) % M
    inv = ((3 * d) % M) ^ 2
    for _ in range(6):
        inv = (inv * ((2 - d * inv) % M)) % M
    return (prod0 * inv) % M


def mulDivRoundingUp(a, b, d):
    r = mulDiv(a, b, d)
    if (a * b) % d > 0:          # d > 0 here, mulDiv reverted otherwise
        req(r < MAX256)
        r += 1
    return r


def divRoundingUp(x, y):        # UnsafeMath: EVM div/mod by 0 give 0
    if y == 0:
        return 0
    return x // y + (1 if x % y > 0 else 0)


def safe_add(x, y):
    z = (x + y) % M
    req(z >= x)
    return z


def toUint160(y):
    req(y == u160(y))
    return y


def toInt256(y):
    req(y < (1 << 255))
    return y


MAGS = [0xfffcb933bd6fad37aa2d162d1a594001, 0xfff97272373d413259a46990580e213a, 0xfff2e50f5f656932ef12357cf3c7fdcc,
        0xffe5caca7e10e4e61c3624eaa0941cd0, 0xffcb9843d60f6159c9db58835c926644, 0xff973b41fa98c081472e6896dfb254c0,
        0xff2ea16466c96a3843ec78b326b52861, 0xfe5dee046a99a2a811c461f1969c3053, 0xfcbe86c7900a88aedcffc83b479aa3a4,
        0xf987a7253ac413176f2b074cf7815e54, 0xf3392b0822b70005940c7a398e4b70f3, 0xe7159475a2c29b7443b29c7fa6e889d9,
        0xd097f3bdfd2022b8845ad8f792aa5825, 0xa9f746462d870fdf8a65dc1f90e061e5, 0x70d869a156d2a1b890bb3df62baf32f7,
        0x31be135f97d08fd981231505542fcfa6, 0x9aa508b5b7a84e1c677de54f3e99bc9, 0x5d6af8dedb81196699c329225ee604,
        0x2216e584f5fa1ea926041bedfe98, 0x48a170391f7dc42444e8fa2]


def getSqrtRatioAtTick(tick):
    absTick = -tick if tick < 0 else tick
    req(absTick <= MAX_TICK)
    ratio = MAGS[0] if absTick & 1 else 1 << 128
    for i in range(1, 20):
        if absTick & (1 << i):
            ratio = ((ratio * MAGS[i]) % M) >> 128
    if tick > 0:
        ratio = MAX256 // ratio
    return u160((ratio >> 32) + (0 if ratio % (1 << 32) == 0 else 1))


def getTickAtSqrtRatio(p):
    req(MIN_SQRT_RATIO <= p < MAX_SQRT_RATIO)
    ratio = (p << 32) % M
    r = ratio
    msb = 0
    for sh, lim in ((7, (1 << 128) - 1), (6, (1 << 64) - 1), (5, (1 << 32) - 1), (4, 0xFFFF), (3, 0xFF), (2, 0xF), (1, 0x3)):
        f = (1 if r > lim else 0) << sh
        msb |= f
        r >>= f
    msb |= 1 if r > 1 else 0
    r = ratio >> (msb - 127) if msb >= 128 else (ratio << (127 - msb)) % M
    log_2 = i256((msb - 128) << 64)
    for bit in range(63, 49, -1):
        r = ((r * r) % M) >> 127
        f = r >> 128
        log_2 = i256((log_2 & MAX256) | (f << bit))
        if bit != 50:
            r >>= f
    log_sqrt10001 = i256(log_2 * 255738958999603826347141)
    tickLow = i24(i256(log_sqrt10001 - 3402992956809132418596140100660247210) >> 128)
    tickHi = i24(i256(log_sqrt10001 + 291339464771989622907027621153398088495) >> 128)
    if tickLow == tickHi:
        return tickLow
    return tickHi if getSqrtRatioAtTick(tickHi) <= p else tickLow


def amt0RoundingUp(sqrtP, L, amount, add):
    if amount == 0:
        return sqrtP
    n1 = (L << 96) % M
    if add:
        product = (amount * sqrtP) % M
        if product // amount == sqrtP:
            den = (n1 + product) % M
            if den >= n1:
                return u160(mulDivRoundingUp(n1, sqrtP, den))
        return u160(divRoundingUp(n1, safe_add(n1 // sqrtP, amount)))
    product = (amount * sqrtP) % M
    req(product // amount == sqrtP and n1 > product)
    return toUint160(mulDivRoundingUp(n1, sqrtP, n1 - product))


def amt1RoundingDown(sqrtP, L, amount, add):
    if add:
        if amount <= (1 << 160) - 1:
            req(L != 0)                      # Solidity checked division by zero
            q = ((amount << 96) % M) // L
        else:
            q = mulDiv(amount, Q96, L)
        return toUint160(safe_add(sqrtP, q))
    q = divRoundingUp((amount << 96) % M, L) if amount <= (1 << 160) - 1 else mulDivRoundingUp(amount, Q96, L)
    req(sqrtP > q)
    return u160(sqrtP - q)


def getNextSqrtPriceFromInput(p, L, x, z):
    req(p > 0); req(L > 0)
    return amt0RoundingUp(p, L, x, True) if z else amt1RoundingDown(p, L, x, True)


def getNextSqrtPriceFromOutput(p, L, x, z):
    req(p > 0); req(L > 0)
    return amt1RoundingDown(p, L, x, False) if z else amt0RoundingUp(p, L, x, False)


def getAmount0Delta(a, b, L, up):
    if a > b:
        a, b = b, a
    n1 = (L << 96) % M
    n2 = (b - a) % M
    req(a > 0)
    return divRoundingUp(mulDivRoundingUp(n1, n2, b), a) if up else mulDiv(n1, n2, b) // a


def getAmount1Delta(a, b, L, up):
    if a > b:
        a, b = b, a
    return mulDivRoundingUp(L, b - a, Q96) if up else mulDiv(L, b - a, Q96)


def getAmount0DeltaSigned(a, b, L):
    if L < 0:
        return -toInt256(getAmount0Delta(a, b, u128(i128(-L)), False))
    return toInt256(getAmount0Delta(a, b, u128(L), True))


def getAmount1DeltaSigned(a, b, L):
    if L < 0:
        return -toInt256(getAmount1Delta(a, b, u128(i128(-L)), False))
    return toInt256(getAmount1Delta(a, b, u128(L), True))


def computeSwapStep(cur, target, L, rem, fee):
    zeroForOne = cur >= target
    exactIn = rem >= 0
    comp = u24(1000000 - fee)
    amountIn = amountOut = 0
    if exactIn:
        lessFee = mulDiv(rem % M, comp, 1000000)
        amountIn = getAmount0Delta(target, cur, L, True) if zeroForOne else getAmount1Delta(cur, target, L, True)
        nxt = target if lessFee >= amountIn else getNextSqrtPriceFromInput(cur, L, lessFee, zeroForOne)
    else:
        want = (-rem) % M
        amountOut = getAmount1Delta(target, cur, L, False) if zeroForOne else getAmount0Delta(cur, target, L, False)
        nxt = target if want >= amountOut else getNextSqrtPriceFromOutput(cur, L, want, zeroForOne)
    mx = target == nxt
    if zeroForOne:
        amountIn = amountIn if (mx and exactIn) else getAmount0Delta(nxt, cur, L, True)
        amountOut = amountOut if (mx and not exactIn) else getAmount1Delta(nxt, cur, L, False)
    else:
        amountIn = amountIn if (mx and exactIn) else getAmount1Delta(cur, nxt, L, True)
        amountOut = amountOut if (mx and not exactIn) else getAmount0Delta(cur, nxt, L, False)
    if not exactIn and amountOut > (-rem) % M:
        amountOut = (-rem) % M
    if exactIn and nxt != target:
        fa = (rem - amountIn) % M
    else:
        fa = mulDivRoundingUp(amountIn, fee, comp)
    return nxt, amountIn, amountOut, fa


def addDelta(x, y):
    if y < 0:
        z = u128(x - u128(i128(-y)))
        req(z < x)
    else:
        z = u128(x + u128(y))
        req(z >= x)
    return z


# fn index -> (name, arity, callable on decoded words) ; words are uint256 two's complement
def _s(w): return i256(w)

FNS = [
    ("getSqrtRatioAtTick", 1, lambda w: (getSqrtRatioAtTick(_s(w[0])),)),
    ("getTickAtSqrtRatio", 1, lambda w: (getTickAtSqrtRatio(w[0]),)),
    ("mulDiv", 3, lambda w: (mulDiv(*w),)),
    ("mulDivRoundingUp", 3, lambda w: (mulDivRoundingUp(*w),)),
    ("getAmount0Delta", 4, lambda w: (getAmount0Delta(w[0], w[1], w[2], w[3] != 0),)),
    ("getAmount1Delta", 4, lambda w: (getAmount1Delta(w[0], w[1], w[2], w[3] != 0),)),
    ("getAmount0DeltaSigned", 3, lambda w: (getAmount0DeltaSigned(w[0], w[1], _s(w[2])),)),
    ("getAmount1DeltaSigned", 3, lambda w: (getAmount1DeltaSigned(w[0], w[1], _s(w[2])),)),
    ("getNextSqrtPriceFromInput", 4, lambda w: (getNextSqrtPriceFromInput(w[0], w[1], w[2], w[3] != 0),)),
    ("getNextSqrtPriceFromOutput", 4, lambda w: (getNextSqrtPriceFromOutput(w[0], w[1], w[2], w[3] != 0),)),
    ("computeSwapStep", 5, lambda w: computeSwapStep(w[0], w[1], w[2], _s(w[3]), w[4])),
    ("addDelta", 2, lambda w: (addDelta(w[0], _s(w[1])),)),
]


def run_rows(fn, data):
    """Same row format as the oracle: returns bytes of N*(1+4*32)."""
    name, arity, f = FNS[fn]
    out = bytearray()
    step = 32 * arity
    for off in range(0, len(data), step):
        w = [int.from_bytes(data[off + 32 * k: off + 32 * k + 32], 'big') for k in range(arity)]
        try:
            res = f(w)
            out.append(1)
            vals = list(res) + [0] * (4 - len(res))
            for v in vals:
                out += (v % M).to_bytes(32, 'big')
        except Revert:
            out += bytes(129)
    return bytes(out)
