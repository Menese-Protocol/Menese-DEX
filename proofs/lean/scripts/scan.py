"""Scan Lean sources for forbidden tokens outside comments and strings: sorry, admit, axiom, native_decide,
implemented_by, extern, unsafe. usage: python3 -I scripts/scan.py <dir>...  Exit 1 on any hit."""
import os, re, sys
BAD = ['sorry', 'admit', 'axiom', 'native_decide', 'implemented_by', 'extern', 'unsafe']


def strip(src):
    out, i, depth, n = [], 0, 0, len(src)
    while i < n:
        if src.startswith('/-', i): depth += 1; i += 2; continue
        if depth and src.startswith('-/', i): depth -= 1; i += 2; continue
        if depth: i += 1; continue
        if src.startswith('--', i):
            j = src.find('\n', i); i = n if j < 0 else j; continue
        if src[i] == '"':
            j = i + 1
            while j < n and src[j] != '"': j += 2 if src[j] == '\\' else 1
            out.append('""'); i = j + 1; continue
        out.append(src[i]); i += 1
    return ''.join(out)


hits = []
files = 0
for d in sys.argv[1:]:
    for root, _, fs in os.walk(d):
        for f in fs:
            if not f.endswith('.lean'): continue
            p = os.path.join(root, f); files += 1
            code = strip(open(p).read())
            for b in BAD:
                for m in re.finditer(r'(?<![\w.])' + b + r'(?![\w])', code):
                    hits.append((p, b))
if hits:
    for p, b in hits: print(f'SCAN FAIL {p}: {b}')
    sys.exit(1)
print(f'SCAN OK: {files} files, none of {", ".join(BAD)}')
