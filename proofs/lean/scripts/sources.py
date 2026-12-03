"""AC-5 (sources): the files of this repository that the Lean work transcribes or reads are the ones it was made
from. SOURCES.txt lists each with its sha256 and, for Motoko and TLA+ files, a code hash: the sha256 of its token
sequence with comments and whitespace dropped (and, in Motoko, the `;` separators), so an edit of comments or layout
that leaves every token in place keeps it. Pass for a file: the sha256 matches, or the code hash matches, reported as
"same code".
usage: python3 -I scripts/sources.py         Exit 1 if any file differs."""
import hashlib, os, re, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(ROOT))
TOK = re.compile(r'"(?:\\.|[^"\\])*"|0x[0-9a-fA-F_]+|[0-9][0-9_]*|[A-Za-z_][A-Za-z0-9_]*|\S')


def code_hash(src):   # Motoko: // and /* */ comments
    src = re.sub(r'/\*.*?\*/', ' ', re.sub(r'//[^\n]*', ' ', src), flags=re.S)
    toks = [t for t in TOK.findall(src) if t != ';']
    return hashlib.sha256('\n'.join(toks).encode()).hexdigest()


def tla_hash(src):    # TLA+: (* *) comments (nested), \* line comments, the ---- and ==== module rulers
    out, i, d, n = [], 0, 0, len(src)
    while i < n:
        if src.startswith('(*', i): d += 1; i += 2; continue
        if d and src.startswith('*)', i): d -= 1; i += 2; continue
        if d: i += 1; continue
        if src.startswith('\\*', i):
            j = src.find('\n', i); i = n if j < 0 else j; continue
        out.append(src[i]); i += 1
    t = re.sub(r'^-{4,}.*$|^={4,}\s*$', ' ', ''.join(out), flags=re.M)
    return hashlib.sha256(' '.join(t.split()).encode()).hexdigest()


def main():
    bad = 0
    for line in open(os.path.join(ROOT, 'SOURCES.txt')):
        if not line.strip() or line.startswith('#'): continue
        f = line.split(); path, h, ch = f[0], f[1], (f[2] if len(f) > 2 else None)
        p = os.path.join(REPO, path)
        if not os.path.exists(p): print(f'SOURCE FAIL {path}: missing'); bad += 1; continue
        b = open(p, 'rb').read(); got = hashlib.sha256(b).hexdigest()
        if got == h: print(f'SOURCE OK {path}: sha256 {h[:16]}')
        elif ch and (tla_hash if path.endswith('.tla') else code_hash)(b.decode()) == ch: print(f'SOURCE OK {path}: same code {ch[:16]} (sha256 {got[:16]}, recorded {h[:16]})')
        else: print(f'SOURCE FAIL {path}: sha256 {got[:16]}, recorded {h[:16]}'); bad += 1
    print(f'SOURCES {"OK" if not bad else "FAIL"}: SOURCES.txt against the repository')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
