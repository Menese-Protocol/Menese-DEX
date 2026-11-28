"""The method names of a candid service, for test/py/gov_doors.py, which holds a build to test/expected_methods.txt."""
import re


def top_names(body):
    """the method names of a candid service body: names at depth 0, not the fields of records and variants nested in
    a method's type"""
    out, depth, i, n = set(), 0, 0, len(body)
    start = True
    while i < n:
        c = body[i]
        if c in '({': depth += 1
        elif c in ')}':
            depth -= 1
            if depth < 0: break          # the brace that closes the service block
        elif c == ';' and depth == 0: start = True
        elif depth == 0 and start and not c.isspace():
            m = re.match(r'"?([A-Za-z_][A-Za-z0-9_]*)"?\s*:', body[i:])
            if m: out.add(m.group(1)); i += m.end(); start = False; continue
            start = False
        i += 1
    return out

def service_body(svc):
    """the text after the opening brace of a candid service's method block: `service : {`, `service : (init) -> {`,
    or `service : (init) -> T` with `type T = service {` (as didc writes dao/exchange.did)"""
    svc = re.sub(r'//[^\n]*', '', svc)     # comments (didc writes the /// docs) are not part of the type
    k = svc.rindex('service :') if 'service :' in svc else svc.index('service')
    head = svc[k + len('service'):]
    j = 0; depth = 0
    while j < len(head):           # past the init arguments, if any, to what follows `->`, or to the block itself
        c = head[j]
        if depth == 0 and c == '{': break
        if depth == 0 and head.startswith('->', j): j += 2; break
        if c in '({': depth += 1
        elif c in ')}': depth -= 1
        j += 1
    rest = head[j:].lstrip()
    if rest.startswith('{'): return rest[1:]
    name = re.match(r'([A-Za-z_][A-Za-z0-9_]*)', rest).group(1)
    m = re.search(r'type\s+' + name + r'\s*=\s*service\s*\{', svc)
    return svc[m.end():]


def names(svc):
    return top_names(service_body(svc))
