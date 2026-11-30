"""G4 (docs/TESTS.md): no public method takes a caller-supplied ledger block or transaction index.

  python3 test/py/noblockargs.py <exchange.wasm> <run_dir>

Over the module's own candid:service (as test/py/entry_bounds.py reads it):
  - no argument of any method, at any depth (records, variants, options, vectors, tuples), has a field whose name
    refers to a ledger block or transaction;
  - every unnamed nat or nat64 argument is in REVIEWED below, which names what the number is; where the interface
    carries argument names, the name must be the reviewed one;
  - a method, or an unnamed nat argument, outside the list is a finding.
The run prints every method with its argument types and the verdict."""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(__file__))
from entry_bounds import actor, inner
import launchwasm as LW
import ic.candid as K

# field names (compared without case and underscores) that refer to a ledger block or transaction
BANNED = {'block', 'blockindex', 'blockheight', 'height', 'tx', 'txid', 'txindex', 'transaction', 'transferindex',
          'blocknumber', 'blockid', 'ledgerblock', 'index'}
BANNED_PART = ('block', 'transaction')

# (method, argument position) -> (the argument's name in the source, what the number is)
REVIEWED = {
    ('bestRoute', 1): ('amountIn', 'an amount to quote'),
    ('booksPage', 0): ('start', 'a page start'), ('booksPage', 1): ('limit', 'a page size'),
    ('cancelOrder', 0): ('row', 'an exchange row id'),
    ('cancelStanding', 0): ('id', 'a standing order id'),
    ('clearOne', 0): ('pid', 'a pool id'),
    ('collectFees', 0): ('position', 'a position id'),
    ('collectLaunchFees', 0): ('id', 'a launch id'),
    ('execStanding', 0): ('id', 'a standing order id'),
    ('getAverage', 0): ('pool', 'a pool id'),
    ('getCarry', 0): ('id', 'a pool id'),
    ('getLaunch', 0): ('id', 'a launch id'),
    ('getNextRound', 0): ('pid', 'a pool id'),
    ('getPool', 0): ('id', 'a pool id'),
    ('getPosition', 0): ('id', 'a position id'),
    ('getPulls', 0): ('row', 'an exchange row id'),
    ('getRound', 0): ('pid', 'a pool id'),
    ('getRow', 0): ('id', 'an exchange row id'),
    ('getStanding', 0): ('id', 'a standing order id'),
    ('launchQuoteBuy', 0): ('id', 'a launch id'), ('launchQuoteBuy', 1): ('gross', 'an amount to quote'),
    ('launchQuoteOpening', 0): ('id', 'a launch id'), ('launchQuoteOpening', 1): ('gross', 'an amount to quote'),
    ('launchQuoteSell', 0): ('id', 'a launch id'), ('launchQuoteSell', 1): ('n', 'an amount to quote'),
    ('listLaunchesPage', 0): ('start', 'a page start'), ('listLaunchesPage', 1): ('limit', 'a page size'),
    ('listMyStanding', 1): ('start', 'a page start'), ('listMyStanding', 2): ('limit', 'a page size'),
    ('listPoolsPage', 0): ('start', 'a page start'), ('listPoolsPage', 1): ('limit', 'a page size'),
    ('listTokensPage', 0): ('start', 'a page start'), ('listTokensPage', 1): ('limit', 'a page size'),
    ('myClaimsPage', 1): ('start', 'a page start'), ('myClaimsPage', 2): ('limit', 'a page size'),
    ('myPositions', 2): ('take', 'a page size'),
    ('poolActivity', 0): ('pid', 'a pool id'),
    ('poolFor', 2): ('fee', 'a fee tier'),
    ('poolTicks', 0): ('pid', 'a pool id'),
    ('poolTicksPage', 0): ('pid', 'a pool id'), ('poolTicksPage', 1): ('start', 'a page start'), ('poolTicksPage', 2): ('limit', 'a page size'),
    ('quote', 1): ('amountIn', 'an amount to quote'),
    ('removeLiquidity', 0): ('position', 'a position id'),
    ('settleOne', 0): ('lid', 'an exchange payout (leg) id'),
    ('standingCheck', 0): ('pool', 'a pool id'),
    ('standingExec', 0): ('row', 'an exchange row id'),
    ('standingFireLog', 0): ('from', 'a page start'), ('standingFireLog', 1): ('limit', 'a page size'),
    ('standingPoolChecks', 0): ('from', 'a page start'), ('standingPoolChecks', 1): ('limit', 'a page size'),
    ('standingRing', 0): ('pool', 'a pool id'), ('standingRing', 1): ('start', 'a page start'), ('standingRing', 2): ('limit', 'a page size'),
    ('standingRuns', 0): ('from', 'a page start'), ('standingRuns', 1): ('limit', 'a page size'),
    ('standingTrail', 0): ('pool', 'a pool id'), ('standingTrail', 2): ('start', 'a page start'),
    ('takeClaim', 0): ('leg', 'an exchange payout (leg) id'),
    # stateTextPage (SJ), and the opt nat arguments, checked from then on
    ('stateTextPage', 0): ('section', 'a state section number (0 the pools)'),
    ('stateTextPage', 1): ('after', 'an item count to skip, a page cursor'),
    ('stateTextPage', 2): ('take', 'a page size'),
    ('getAverage', 1): ('window', 'a window in seconds'),
    ('myPositions', 1): ('after', 'a position id cursor'),
    ('quote', 3): ('sqrtPriceLimitX96', 'a price limit'),
    ('removeLiquidity', 1): ('liquidity', 'an amount of liquidity'),
}


def norm(n): return re.sub(r'[_\s]', '', str(n)).lower()


def banned(n):
    k = norm(n)
    return k in BANNED or any(p in k for p in BANNED_PART)


def fields(t, out, path):
    """every record field and variant case name reachable in t, with its path"""
    t = inner(t)
    if isinstance(t, (K.OptClass, K.VecClass)): fields(t._type, out, path + ('?' if isinstance(t, K.OptClass) else '[]',))
    elif isinstance(t, K.TupleClass):
        for i, v in enumerate(t._fields.values()): fields(v, out, path + (str(i),))
    elif isinstance(t, (K.RecordClass, K.VariantClass)):
        for k, v in t._fields.items():
            out.append((path + (str(k),), str(k))); fields(v, out, path + (str(k),))


def arg_names(did):
    """method -> [argument name or None], from the interface text where it names its arguments"""
    did = '\n'.join(l for l in did.split('\n') if not l.lstrip().startswith('//'))
    out = {}
    for m in re.finditer(r'(?m)^\s*"?([A-Za-z_][A-Za-z0-9_]*)"?\s*:\s*\(', did):
        i = m.end(); depth = 1; j = i
        while j < len(did) and depth:
            depth += {'(': 1, ')': -1}.get(did[j], 0); j += 1
        body = did[i:j - 1]
        parts, d, cur = [], 0, ''
        for ch in body:
            if ch in '({': d += 1
            if ch in ')}': d -= 1
            if ch == ',' and d == 0: parts.append(cur); cur = ''
            else: cur += ch
        if cur.strip(): parts.append(cur)
        names = []
        for p in parts:
            mm = re.match(r'\s*([A-Za-z_][A-Za-z0-9_]*)\s*:(?!:)', p)
            names.append(mm.group(1) if mm else None)
        out.setdefault(m.group(1), names)
    return out


def main():
    wasm, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    ms = actor(wasm)
    names = arg_names(LW.module_candid(wasm))
    findings, lines = [], []
    for m in sorted(ms):
        args = ms[m].argTypes
        sig = ', '.join(type(inner(a)).__name__.replace('Class', '').lower() for a in args)
        fs = []
        for i, a in enumerate(args): fields(a, fs, (f'arg{i}',))
        bad = [('.'.join(p), n) for p, n in fs if banned(n)]
        for p, n in bad: findings.append(f'{m}: field {n} at {p}')
        verdict = []
        for i, a in enumerate(args):
            x = inner(a)
            # an opt nat is checked as a nat
            if isinstance(x, K.OptClass): x = inner(x._type)
            if not isinstance(x, (K.NatClass, K.FixedNatClass)): continue
            r = REVIEWED.get((m, i))
            got = (names.get(m) or [None] * len(args))[i] if i < len(names.get(m) or []) else None
            if r is None: findings.append(f'{m}: unnamed nat argument {i} ({got or "no name"}) is not in the reviewed list'); verdict.append(f'#{i} NOT REVIEWED')
            elif got is not None and got != r[0]: findings.append(f'{m}: argument {i} is named {got}, reviewed as {r[0]}'); verdict.append(f'#{i} name {got} != {r[0]}')
            else: verdict.append(f'#{i} {r[0]}: {r[1]}')
        lines.append(f'{m}({sig})  ' + ('; '.join(verdict) if verdict else '-') + (f'  BANNED {bad}' if bad else ''))
    stale = sorted(f'{m} #{i}' for (m, i) in REVIEWED if m not in ms)
    print('\n'.join(lines))
    print(f'methods {len(ms)}; reviewed entries {len(REVIEWED)}; reviewed entries naming a method not in the module: {stale}')
    json.dump({'methods': lines, 'findings': findings, 'stale': stale}, open(os.path.join(out, 'noblockargs.json'), 'w'), indent=1)
    print(f'RESULT {"PASS" if not findings else "FAIL"}: {len(ms)} methods; findings {len(findings)}', flush=True)
    for f in findings: print('FINDING', f)


if __name__ == '__main__':
    main()
