"""AC-3: TLA+ <-> Lean agreement, transition for transition.

usage: python3 -I agree/agree.py <config.cfg> <tlc.dot> <lean.txt>

<tlc.dot>  TLC's state graph: java -cp tla2tools.jar tlc2.TLC -deadlock -dump dot,actionlabels <dot> -config <cfg>
           proofs/tla/Journal.tla
<lean.txt> the Lean model's graph: lake env lean --run Main/Agree.lean <the config's constants>
Both graphs are read into canonical JSON states. Pass: the same set of states, the same initial states, and the same
set of transitions (from, to, TLA+ action name). Prints one AGREE line; exit 0 on pass, 1 otherwise.
"""
import json, re, sys


# ---- TLA+ values as TLC prints them ----
class Parser:
    def __init__(self, s):
        self.s, self.i = s, 0

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in ' \t\n':
            self.i += 1

    def peek(self, t):
        self.ws()
        return self.s.startswith(t, self.i)

    def eat(self, t):
        self.ws()
        if not self.s.startswith(t, self.i):
            raise ValueError(f'expected {t!r} at {self.i}: {self.s[self.i:self.i + 40]!r}')
        self.i += len(t)

    def value(self):
        self.ws()
        c = self.s[self.i]
        if c == '"':
            j = self.s.index('"', self.i + 1)
            v = self.s[self.i + 1:j]; self.i = j + 1
            return v
        if self.peek('<<'):
            self.eat('<<'); items = []
            while not self.peek('>>'):
                items.append(self.value())
                if self.peek(','): self.eat(',')
            self.eat('>>')
            return {} if not items else items      # TLC prints an empty function as <<>>
        if c == '{':
            self.eat('{'); items = []
            while not self.peek('}'):
                items.append(self.value())
                if self.peek(','): self.eat(',')
            self.eat('}')
            return ('set', items)
        if c == '[':
            self.eat('['); rec = {}
            while not self.peek(']'):
                m = re.compile(r'\s*([A-Za-z_][A-Za-z0-9_]*)\s*\|->').match(self.s, self.i)
                self.i = m.end(); rec[m.group(1)] = self.value()
                if self.peek(','): self.eat(',')
            self.eat(']')
            return rec
        if c == '(':
            self.eat('('); f = {}
            while True:
                k = self.value(); self.eat(':>'); f[k] = self.value()
                if self.peek('@@'): self.eat('@@'); continue
                break
            self.eat(')')
            return f
        m = re.compile(r'-?\d+').match(self.s, self.i)
        if m:
            self.i = m.end(); return int(m.group(0))
        m = re.compile(r'[A-Za-z_][A-Za-z0-9_]*').match(self.s, self.i)
        self.i = m.end(); w = m.group(0)
        return {'TRUE': True, 'FALSE': False}.get(w, w)


def canon_tla(label):
    st = {}
    for line in label.split('\n'):
        line = line.strip()
        if not line: continue
        m = re.match(r'/\\ (\w+) = (.*)$', line)
        st[m.group(1)] = Parser(m.group(2)).value()
    out = {}
    for k, v in st.items():
        if k == 'blocks':
            out[k] = sorted([[b['memo'], b['created'], b['n']] for b in v[1]], key=lambda x: x[2])
        elif k == 'late':
            out[k] = {i: sorted(s[1]) for i, s in v.items()}
        else:
            out[k] = v
    return json.dumps(out, sort_keys=True, separators=(',', ':'))


def canon_lean(js):
    return json.dumps(json.loads(js), sort_keys=True, separators=(',', ':'))


def read_dot(path):
    nodes, edges, inits = {}, set(), set()
    node_re = re.compile(r'^(-?\d+) \[label="(.*)"(,style = filled)?\];?$')
    edge_re = re.compile(r'^(-?\d+) -> (-?\d+) \[label="([^"]*)"')
    for line in open(path):
        line = line.rstrip('\n')
        m = edge_re.match(line)
        if m:
            # TLC names the disjunct `\E c \in late[i] : LateExec(i, c)` of Step after Step itself
            lab = 'LateExec' if m.group(3) == 'Step' else m.group(3)
            edges.add((m.group(1), m.group(2), lab)); continue
        m = node_re.match(line)
        if m:
            label = m.group(2).replace('\\n', '\n').replace('\\"', '"').replace('\\\\', '\\')
            nodes[m.group(1)] = canon_tla(label)
            if m.group(3): inits.add(m.group(1))
    return ({nodes[a] for a in nodes}, {(nodes[a], nodes[b], l) for a, b, l in edges}, {nodes[a] for a in inits})


def read_lean(path):
    nodes, edges, inits = {}, set(), set()
    for line in open(path):
        if line.startswith('I '):
            inits.add(line.split()[1])
        elif line.startswith('N '):
            _, i, js = line.rstrip('\n').split(' ', 2)
            nodes[i] = canon_lean(js)
        elif line.startswith('E '):
            _, a, b, l = line.split()
            edges.add((a, b, l))
    return set(nodes.values()), {(nodes[a], nodes[b], l) for a, b, l in edges}, {nodes[a] for a in inits}


def main():
    cfg, dot, lean = sys.argv[1:4]
    tn, te, ti = read_dot(dot)
    ln, le, li = read_lean(lean)
    # every transition, steps that leave the state unchanged (e.g. a block read that answers nothing) included
    le_ns, te_ns = le, te
    from collections import Counter
    acts = Counter(l for _, _, l in le_ns)
    cov = {}
    for line in open(lean):
        if line.startswith('C '):
            _, c, d = line.rstrip('\n').split(' ', 2); cov[d] = int(c)
    ok = tn == ln and te_ns == le_ns and ti == li
    name = cfg.split('/')[-1]
    print(f'AGREE {name}: TLC states {len(tn)} = Lean {len(ln)}, transitions TLC {len(te_ns)} = Lean {len(le_ns)}, '
          f'{len(tn ^ ln)} states differ, {len(te_ns ^ le_ns)} transitions differ, initial states TLC {len(ti)} = Lean {len(li)} (equal: {ti == li})'
          f' -> {"PASS" if ok else "FAIL"}')
    print('  actions on the Lean side:', dict(sorted(acts.items())))
    print('  COVERAGE', json.dumps(dict(sorted(cov.items()))))
    if not ok:
        for x in list(tn - ln)[:2]: print('  only TLC state:', x)
        for x in list(ln - tn)[:2]: print('  only Lean state:', x)
        for x in list(te_ns - le_ns)[:2]: print('  only TLC transition:', x[2], x[0][:200], '->', x[1][:200])
        for x in list(le_ns - te_ns)[:2]: print('  only Lean transition:', x[2], x[0][:200], '->', x[1][:200])
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
