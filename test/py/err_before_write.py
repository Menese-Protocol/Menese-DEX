"""Static check of the error rule: in every update method, every `#err` reply comes before the
method's first money or journal write on its path. A `#err` reply then means nothing moved and nothing is owed.

Money and journal writes: newRow, newPull, addLeg, writeLeg, addTo, subFrom, creditShare, collectPoolDao, movePoolDao,
own, disown, paid, paidLeg, refundRow, the pool writers P.burn/P.collect/P.mint/P.applyPlan, the Map/Set writers on the
money maps (escrow, owed, daoBook, shareBook, shareTotal, positions, legs, openLegs, poolShare, ownerLocks), and an
assignment to a `.state`, `.stage`, `.reserve0/1` or `.dao0/1` field. Other state (meters, upload pieces, a launch's
opening list) is not money and is not counted.
The scan is in text order, not per path: an `#err` on a branch that no write precedes is listed in ALLOWED with the
reason, and each entry must still match the source (a stale entry is a finding).
  python3 test/py/err_before_write.py [src/Exchange.mo] [--json out]"""
import json, re, sys

WRITE_RE = re.compile(r'(?<![A-Za-z0-9_.])(?:newRow|newPull|addLeg|writeLeg|addTo|subFrom|creditShare|collectPoolDao|movePoolDao|own|disown|paid|paidLeg|refundRow)\s*\(|\bP\.(?:burn|collect|mint|applyPlan)\s*\('
                      r'|\b(?:Map|Set)\.(?:add|remove|take|delete)\s*(?:<[^>]*>)?\(\s*(?:escrow|owed|daoBook|shareBook|shareTotal|positions|legs|openLegs|poolShare|ownerLocks)\b'
                      r'|\.(?:state|stage|reserve0|reserve1|dao0|dao1)\s*:=')
# (method, a piece of the #err line, why it is not a finding)
ALLOWED = [
    ('cancelOrder', 'return #err("not waiting in a round")', 'the write (refundRow) is on the #inOpening arm, which returns before'),
    ('cancelOrder', 'return #err("not a swap")', 'the write (refundRow) is on the #inOpening arm, which returns before'),
    ('takeClaim', 'return #err("merged into claim', 'another arm of the state switch than the #claim arm that writes'),
    ('takeClaim', 'return #err("returned to the DAO book")', 'another arm of the state switch than the #claim arm that writes'),
    ('placeStanding', 'case (?e) #err(e)', 'notPaid: #err only when the row is refused with no legs and a pull proven failed, or the row moved nothing'),
]
LOCAL = re.compile(r'\b(?:let|var)\s+(?:\?)?\(?\s*([A-Za-z_][A-Za-z0-9_]*)')
FUNC_PARAM = re.compile(r'func\s*[A-Za-z_0-9]*\s*(?:<[^>]*>)?\(([^)]*)\)')


def block_end(s, i):
    d = 0
    for j in range(i, len(s)):
        if s[j] == '{': d += 1
        elif s[j] == '}':
            d -= 1
            if d == 0: return j
    return len(s)


def strip_comments_strings(t):
    t = re.sub(r'//[^\n]*', '', t)
    return re.sub(r'"(?:[^"\\]|\\.)*"', '""', t)


def methods(src):
    for m in re.finditer(r'\n  public shared (?!query)[^\n]*?func ([A-Za-z_0-9]+)\(', src):
        name = m.group(1)
        # the body: the first '{' at depth 0 after the signature's return type
        i = m.end(); d = 1
        while d:
            if src[i] == '(': d += 1
            elif src[i] == ')': d -= 1
            i += 1
        k = src.index(':', i) if src[i:].lstrip().startswith(':') else i
        # skip the return type (a record or variant in braces, or a plain type) to the body's brace
        j = k
        depth = 0
        while True:
            c = src[j]
            if c in '([<': depth += 1
            elif c in ')]>': depth -= 1
            elif c == '{' and depth == 0:
                e = block_end(src, j)
                after = src[e + 1:e + 40].lstrip()
                if after.startswith('{'):
                    j = e + 1 + (len(src[e + 1:]) - len(src[e + 1:].lstrip()))   # that brace was the type; the body follows
                    continue
                yield name, m.start(), src[j:e + 1]
                break
            j += 1


def check(src):
    findings = []
    used = set()
    lines_of = lambda off: src.count('\n', 0, off) + 1
    for name, at, body in methods(src):
        b = strip_comments_strings(body)
        locals_ = set(LOCAL.findall(b))
        for ps in FUNC_PARAM.findall(b):
            for p in ps.split(','):
                if ':' in p: locals_.add(p.split(':')[0].strip())
        first = None
        mm = WRITE_RE.search(b)
        if mm: first = mm.start()
        if first is None: continue
        for mm in re.finditer(r'#err\s*\(', b[first:]):
            off = first + mm.start()
            # the line of the original body for the report
            line_txt = body.split('\n')[b[:off].count('\n')].strip()
            if any(name == m_ and piece in line_txt.replace('RC.coded(', '') for m_, piece, _ in ALLOWED):
                used.add((name, line_txt)); continue
            findings.append({'method': name, 'line': lines_of(src.index(body, at)) + b[:off].count('\n'), 'text': line_txt[:160],
                             'after': b[first:first + 60].split('\n')[0]})
    for m_, piece, why in ALLOWED:
        if not any(m_ == n and piece in t.replace('RC.coded(', '') for n, t in used):
            findings.append({'method': m_, 'line': 0, 'text': f'stale ALLOWED entry: {piece}', 'after': why})
    return findings


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    path = args[0] if args else 'src/Exchange.mo'
    src = open(path).read()
    f = check(src)
    for x in f: print(f"{x['method']} line {x['line']}: {x['text']}   (first write: {x['after']})")
    print(f'RESULT {"PASS" if not f else "FAIL"}: {len(f)} #err after a state write in {len(set(x["method"] for x in f))} methods')
    if '--json' in sys.argv: json.dump(f, open(sys.argv[sys.argv.index('--json') + 1], 'w'), indent=1)
