"""한글 수식 문법의 자주 쓰는 부분을 해석해 크기와 그리기 명령을 만든다.
글자 폭·높이는 한글 2020이 계산한 값(글자 크기 1000 기준, HYhwpEQ)이다."""
import re

HAN = re.compile('[가-힣ㄱ-ㅎ]')
_L = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'
W_IT = dict(zip(_L, map(int, '525 450 450 525 525 600 525 600 375 450 525 300 900 600 525 525 450 450 525 375 600 525 750 600 525 525 825 750 750 825 750 675 825 825 375 525 825 675 975 825 825 750 825 750 600 750 825 825 1050 825 825 675'.split())))
W_RM = dict(zip(_L, map(int, '525 600 525 600 600 375 600 600 300 300 600 300 900 600 600 600 600 450 525 375 600 600 825 600 600 450 825 675 675 750 675 675 750 825 375 450 825 675 975 825 750 675 750 675 675 825 825 750 975 675 675 675'.split())))
W_OP = {'=': 1245, '<': 1320, '>': 1320, ',': 370, '.': 300, ':': 720, '/': 525, '(': 445, ')': 445, '≤': 1470, '≥': 1470,
        '≠': 1330, '→': 1050, '°': 825, '⋅': 1050}
GREEK = dict(zip('alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau phi chi psi omega'.split(),
                 'αβγδεζηθικλμνξπρστφχψω'))
SYM = {'times': '×', 'div': '÷', 'cdot': '⋅', 'pm': '±', 'mp': '∓', 'leq': '≤', 'le': '≤', 'geq': '≥', 'ge': '≥', 'neq': '≠', 'ne': '≠',
       'approx': '≈', 'sim': '∼', 'inf': '∞', 'infty': '∞', 'rarrow': '→', 'larrow': '←', 'lrarrow': '↔', 'uparrow': '↑', 'downarrow': '↓',
       'deg': '°', 'centigrade': '℃', 'angstrom': 'Å', 'sum': '∑', 'int': '∫', 'cdots': '⋯', 'ldots': '…', 'therefore': '∴',
       'because': '∵', 'prop': '∝', 'partial': '∂', **GREEK}
ALIAS = {'->': '→', '<->': '↔', '<=': '≤', '>=': '≥', '!=': '≠', '+-': '±', '-': '−'}
TOKEN = re.compile(r'"[^"]*"|->|<->|<=|>=|!=|\+-|[A-Za-z]+|\d+(?:\.\d+)?|[가-힣ㄱ-ㅎ]+|\S')


class Box:
    """w: 폭, a: 기준선 위, d: 기준선 아래, ops: ('g',x,y,배율,글자,기울임) 또는 ('l',x1,y1,x2,y2)"""
    def __init__(self, w=0, a=838, d=137, ops=()):
        self.w, self.a, self.d, self.ops = w, a, d, list(ops)

    @property
    def h(self):
        return self.a + self.d

    def at(self, x, y, s=1.0):
        return [('g', x + o[1] * s, y + o[2] * s, o[3] * s, o[4], o[5]) if o[0] == 'g' else
                ('l', x + o[1] * s, y + o[2] * s, x + o[3] * s, y + o[4] * s) for o in self.ops]


def _chars(s, width, italic):
    x, ops = 0, []
    for c in s:
        ops.append(('g', x, 0, 1.0, c, italic))
        x += width(c)
    return Box(x, ops=ops)


def _hjoin(items):
    if not items:
        return Box()
    x, ops = 0, []
    for b in items:
        ops += b.at(x, 0)
        x += b.w
    return Box(x, max(b.a for b in items), max(b.d for b in items), ops)


class _Parser:
    def __init__(self, src):
        self.t, self.i, self.up = TOKEN.findall(src), 0, False

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else ''

    def ident(self, s, up):
        tab = W_RM if up else W_IT
        return _chars(s, lambda c: tab.get(c, 600), not up)

    def op(self, c):
        return _chars(c, lambda k: W_OP.get(k, 1105), False)

    def atom(self):
        t = self.peek()
        if not t:
            return Box()
        self.i += 1
        low = t.lower()
        if t == '{':
            up = self.up
            r = self.row()
            self.up = up
            return r
        if t[0] == '"':
            return _chars(t.strip('"'), lambda c: 1050 if HAN.match(c) else 550, False)
        if low == 'sqrt':
            x = self.scripts(self.atom())
            top = -(x.a + 100)
            return Box(x.w + 1220, x.a + 148, x.d, x.at(900, 0) + [('l', 200, -350, 350, -400), ('l', 350, -400, 550, x.d - 20),
                                                                    ('l', 550, x.d - 20, 800, top), ('l', 800, top, x.w + 1000, top)])
        if low in ('bar', 'overline', 'vec', 'hat', 'dot') and self.peek():
            x = self.atom()
            mark = {'vec': '→', 'hat': '^', 'dot': '˙'}.get(low)
            extra = [('g', x.w / 2 - 250, -x.a + 100, .7, mark, False)] if mark else [('l', 0, -x.a - 40, x.w, -x.a - 40)]
            return Box(x.w, x.a + 150, x.d, x.ops + extra)
        if t == '~':
            return Box(500)
        if t == '`':
            return Box(125)
        if t[0].isdigit():
            return _chars(t, lambda c: 300 if c == '.' else 525, False)
        if HAN.match(t):
            return _chars(t, lambda c: 1050, False)
        if t[0].isascii() and t[0].isalpha():
            if t in SYM:
                return self.ident(SYM[t], self.up) if t in GREEK else self.op(SYM[t])
            if low in SYM and t.isupper() and len(t) > 1:
                return _chars(SYM[low].upper(), lambda c: 850, False) if low in GREEK else self.op(SYM[low])
            return self.ident(t, self.up)
        return self.op(ALIAS.get(t, t))

    def scripts(self, b):
        s = p = None
        while self.peek().lower() in ('_', '^', 'sub', 'sup'):
            sub = self.peek().lower() in ('_', 'sub')
            self.i += 1
            a = self.atom()
            if sub:
                s = a
            else:
                p = a
        if not s and not p:
            return b
        asc = max(b.a, b.a + p.h * .7 - 494) if p else b.a
        dsc = max(b.d, b.d + s.h * .7 - 480) if s else b.d
        ops = list(b.ops)
        if s:
            ops += s.at(b.w, dsc - s.d * .7, .7)
        if p:
            ops += p.at(b.w, -asc + p.a * .7, .7)
        return Box(b.w + max(s.w if s else 0, p.w if p else 0) * .71, asc, dsc, ops)

    def row(self):
        out = []
        while self.i < len(self.t):
            t = self.peek()
            low = t.lower()
            if t == '}':
                self.i += 1
                break
            if low in ('rm', 'it', 'bold', 'left', 'right'):
                self.i += 1
                if low in ('rm', 'it'):
                    self.up = low == 'rm'
            elif low == 'over':
                self.i += 1
                n = out.pop() if out else Box()
                d = self.scripts(self.atom())
                w = max(n.w, d.w) + 500
                out.append(Box(w, n.h + 510, d.h - 210, n.at((w - n.w) / 2, -510 - n.d) + d.at((w - d.w) / 2, -210 + d.a)
                               + [('l', 120, -360, w - 120, -360)]))
            elif t in '_^':
                out.append(self.scripts(out.pop() if out else Box()))
            else:
                out.append(self.scripts(self.atom()))
        return _hjoin(out)


def layout(src):
    p, out = _Parser(src), []
    while p.i < len(p.t):
        out.append(p.row())
    return _hjoin(out)


def measure(src, unit):
    """(폭, 높이, 기준선 %)"""
    b = layout(src)
    k = unit / 1000
    return max(100, round(b.w * k)), round(b.h * k), round(b.a / b.h * 100)
