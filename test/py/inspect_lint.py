"""The inspect lint: every update method of the module's candid is named in an explicit arm of
src/Exchange.mo's inspect, and the last arm refuses (`case _ false`). A method added without an arm fails the lint, and
inspect refuses it at ingress until it has one.
  python3 test/py/inspect_lint.py <wasm> [<Exchange.mo>]"""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import candid_names as EM
import launchwasm as LW

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))


def entries(body):
    """the depth-0 entries of a candid service body"""
    out, depth, cur = [], 0, ''
    for ch in body:
        if ch in '({': depth += 1
        elif ch in ')}': depth -= 1
        if ch == ';' and depth == 0:
            out.append(cur.strip()); cur = ''
        else:
            cur += ch
    if cur.strip(): out.append(cur.strip())
    return out


def update_methods(wasm):
    body = EM.service_body(LW.module_candid(wasm))
    names = set(EM.top_names(body))
    upd = []
    for e in entries(body):
        m = re.match(r'"?([A-Za-z_][A-Za-z0-9_]*)"?\s*:', e)
        if not m or m.group(1) not in names: continue
        if not re.search(r'\)\s*(query|composite_query)\s*$', e): upd.append(m.group(1))
    return sorted(upd), sorted(names)


def inspect_arms(src):
    i = src.index('system func inspect(')
    j = src.index('switch msg {', i)
    k = src.index('\n  };\n', j)
    arms = src[j:k]
    named = set(re.findall(r'#([A-Za-z_][A-Za-z0-9_]*) _', arms))
    d = re.findall(r'\n\s*case _ (.*?);?\s*\n', arms + '\n')
    return named, (d[-1].strip().rstrip(';').strip() if d else None)


def lint(wasm, src_path=None):
    src = open(src_path or os.path.join(ROOT, 'src', 'Exchange.mo')).read()
    upd, names = update_methods(wasm)
    named, default = inspect_arms(src)
    findings = []
    missing = [m for m in upd if m not in named]
    if missing: findings.append(f'update methods with no inspect arm of their own: {missing}')
    if default not in ('false', '{ false }'): findings.append(f'the last inspect arm is not `case _ false`: {default!r}')
    return {'methods': len(names), 'update methods': len(upd), 'named in inspect': len(named), 'default arm': default,
            'missing': missing, 'findings': findings, 'pass': not findings}


if __name__ == '__main__':
    r = lint(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    print(r)
    print(f"RESULT {'PASS' if r['pass'] else 'FAIL'}: inspect lint, {r['update methods']} update methods")
