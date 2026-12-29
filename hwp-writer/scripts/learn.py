"""예시 시험지에서 표기 규칙과 모양을 배우고, 새 문제에 입힌다. AI를 쓰지 않는다."""
import copy
import re
from collections import Counter

from lxml import etree

import engine as E
from engine import CIRCLED, JOSA, attr, flow, kid, kids, ln, q

SURE = .75  # 이보다 한쪽으로 쏠리지 않으면 '섞여 있음'으로 보고 건드리지 않는다
ITEM = re.compile(r'\s*([ㄱ-ㅎ])\.\s*')
TITLE = re.compile(r'\s*[<〈\[]?\s*보\s*기\s*[>〉\]]?\s*')
LABELS = {  # 규칙: (이름, [(값, 보이는 말)])
    'eqFont': ('수식 글꼴', None), 'eqSize': ('수식 크기', None), 'eqMargin': ('수식 좌우 여백(mm)', None),
    'eqBefore': ('수식 앞', [('one', '한 칸'), ('none', '붙여쓰기')]), 'eqAfter': ('수식 뒤', [('one', '한 칸'), ('none', '붙여쓰기')]),
    'rel': ('등호·부등호 앞뒤', [('none', 'X>Y'), ('one', 'X > Y')]), 'unit': ('숫자와 단위', [('one', '18 g'), ('none', '18g')]),
    'comma': ('쉼표 뒤', [('one', 'ㄱ, ㄴ'), ('none', 'ㄱ,ㄴ')]), 'num': ('번호 뒤 (1. ㄱ.)', [('one', '한 칸'), ('none', '붙여쓰기')]),
    'bogi': ('문장 속 보기 표기', [('<보기>', '<보기>'), ('< 보기 >', '< 보기 >')])}


def all_text(top):
    """문단과 그 안의 표까지 이은 글"""
    return '\n'.join(E.text(p) for p in top.iter(q('hp:p')))


def is_plain(p):
    return not any(i.k == 'x' and ln(i.n) not in ('tab', 'lineBreak', 'nbSpace', 'fwSpace') for i in flow(p))


# ---------------------------------------------------------------- 표기 규칙 배우기
def _count(doc):
    C = {k: Counter() for k in LABELS}
    cps = doc.char_prs()
    for p in doc.paras():
        f = flow(p)
        for i, it in enumerate(f):
            if ln(it.n) == 'equation' if it.k != 't' else False:
                e = it.n
                C['eqFont'][e.get('font') or ''] += 1
                u, h = e.get('baseUnit'), attr(cps.get(it.run.get('charPrIDRef')), 'height')
                if u:
                    C['eqSize']['match' if u == h else u] += 1
                if kid(e, 'outMargin') is not None:
                    C['eqMargin'][f"{int(attr(kid(e, 'outMargin'), 'left', 0)) / 283.465:.1f}"] += 1
            if it.k != 'eq':
                continue
            for key, d in (('eqBefore', -1), ('eqAfter', 1)):
                s, j = '', i + d
                while 0 <= j < len(f) and f[j].k == 't':
                    s = f[j].n.data + s if d < 0 else s + f[j].n.data
                    j += d
                core = s.rstrip() if d < 0 else s.lstrip()
                if core and E.HAN.match(core[-1] if d < 0 else core[0]) and not (d > 0 and JOSA.match(core)):
                    C[key]['one' if len(core) < len(s) else 'none'] += 1
        for t in ''.join(i.n.data if i.k == 't' else '\0' for i in f).split('\0'):
            if TITLE.fullmatch(t):
                continue
            for m in re.finditer(r'<( *)보 *기( *)>', t):
                C['bogi']['< 보기 >' if m[1] else '<보기>'] += 1
            t2 = E.BOGI.sub('\0', t)
            for m in re.finditer(r'(?<=[A-Za-z0-9)\]])( *)[=<>≤≥]( *)(?=[A-Za-z0-9(\[])', t2):
                if not re.search(r' [+÷×−-] \(?[A-Za-z0-9.]+\)?$', t2[:m.start()]):
                    C['rel']['one' if m[1] and m[2] else 'none' if not m[1] and not m[2] else 'half'] += 1
            for m in re.finditer(r'(?<=\d)( *)(?:mL|mol|kJ|pm|nm|cm|kg|mg|g|L|atm)(?![A-Za-z])', t2):
                C['unit']['one' if m[1] else 'none'] += 1
            for m in re.finditer(r'(?<=[^\s,]),( *)(?=[^\s\d,])', t2):
                C['comma']['one' if m[1] else 'none'] += 1
            if m := re.match(r'(?:\d{1,3}|[ㄱ-ㅎ])\.( *)(?=[^\s\d])', t2):
                C['num']['one' if m[1] else 'none'] += 1
    return C


_TAILS = sorted('은 는 이 가 을 를 의 에 와 과 로 으로 도 만 에서 에서는 에서의 에는 에게 보다 까지 부터 이다 이고 이며 이면 인 일'.split(), key=len, reverse=True)


def _stem_word(w):
    for j in _TAILS:
        r = w[:-len(j)]
        if w.endswith(j) and (len(r) >= 2 or r == '수'):
            return r
    return w


def _vocab(doc):
    """예시가 '전자 배치'로 쓰면 '전자배치'를, '주기율표'로 쓰면 '주기율 표'를 고치는 목록"""
    pair, word = Counter(), Counter()
    for p in doc.paras():
        for chunk in re.findall(r'[가-힣]+(?: [가-힣]+)*', E.text(p)):
            ws = chunk.split(' ')
            for w in ws:
                word[_stem_word(w)] += 1
            for a, b in zip(ws, ws[1:]):
                b = _stem_word(b)
                if len(a) >= 2 and (len(b) >= 2 or b == '수'):
                    pair[a, b] += 1
    out = {}
    for (a, b), n in pair.items():
        k = word.get(a + b, 0)
        if n >= 2 and n >= 2 * k:
            out[a + b] = f'{a} {b}'
        elif k >= 2 and k >= 2 * n and len(b) >= 2:
            out[f'{a} {b}'] = a + b
    return out


# ---------------------------------------------------------------- 문항 나누기
class Part:
    def __init__(self, kind, tops):
        self.kind, self.tops = kind, tops  # stem, ask, body, bogi, choices, blank, other


def split_parts(tops):
    """한 문항의 바깥 문단들을 역할별로 나눈다."""
    out, i = [], 0
    while i < len(tops):
        p, t = tops[i], all_text(tops[i])
        if '①' in t:
            j = i
            while '⑤' not in '\n'.join(map(all_text, tops[i:j + 1])) and j + 1 < len(tops) and j - i < 9:
                j += 1
            grp = tops[i:j + 1]
            if '⑤' in '\n'.join(map(all_text, grp)):
                out.append(Part('choices', grp))
                i = j + 1
                continue
        if not is_plain(p) and re.search(r'(^|\n)\s*ㄱ\.', t) and re.search(r'(^|\n)\s*ㄴ\.', t):
            out.append(Part('bogi', [p]))
            i += 1
            continue
        own = E.text(p)
        if is_plain(p) and (re.match(r'\s*ㄱ\.', own) or TITLE.fullmatch(own) and '보' in own and i + 1 < len(tops) and re.match(r'\s*ㄱ\.', E.text(tops[i + 1]))):
            j = i + 1
            while j < len(tops) and is_plain(tops[j]) and (s := E.text(tops[j])).strip() and '①' not in s and not s.rstrip().endswith('?'):
                j += 1
            out.append(Part('bogi', tops[i:j]))
            i = j
            continue
        kind = ('other' if not is_plain(p) else 'blank' if not own.strip() else 'stem' if E.STEM.match(own) or not out else
                'ask' if '?' in own else 'body')
        out.append(Part(kind, [p]))
        i += 1
    return out


def questions(doc):
    """[(번호 또는 None, [Part])]. 번호가 없으면 문서 전체를 한 문항으로 본다."""
    tops = doc.top_paras()
    st = [(tops.index(p), n) for p, n in E.stems(doc)]
    if not st:
        k = next((i for i, p in enumerate(tops) if all_text(p).strip()), None)
        return [] if k is None else [(None, split_parts(tops[k:]))]
    ends = [i for i, _ in st[1:]] + [len(tops)]
    out = []
    for (a, n), b in zip(st, ends):
        while b - a > 1 and re.match(r'\s*\[\d+\s*[~∼～-]\s*\d+\]', E.text(tops[b - 1])):
            b -= 1
        out.append((n, split_parts(tops[a:b])))
    return out


# ---------------------------------------------------------------- 내용물 꺼내기: [('t', 글, 글자모양) | ('eq', 요소)]
class Keep(Exception):
    """그림 등이 섞여 다시 짤 수 없음"""


def content(ps):
    out = []
    for k, p in enumerate(ps):
        if k:
            out.append(('t', ' ', None))
        for it in flow(p):
            if it.k == 't':
                if it.n.data:
                    out.append(('t', it.n.data, it.run.get('charPrIDRef')))
            elif ln(it.n) == 'equation':
                out.append(('eq', copy.deepcopy(it.n), None))
            elif ln(it.n) in ('tab', 'lineBreak', 'nbSpace', 'fwSpace'):
                out.append(('t', ' ', None))
            elif ln(it.n) != 'tbl':
                raise Keep
    return out


def trim(c):
    c = [x for x in c if x[0] == 'eq' or x[1]]
    while c and c[0][0] == 't' and not c[0][1].lstrip():
        c.pop(0)
    while c and c[-1][0] == 't' and not c[-1][1].rstrip():
        c.pop()
    if c and c[0][0] == 't':
        c[0] = ('t', c[0][1].lstrip(), c[0][2])
    if c and c[-1][0] == 't':
        c[-1] = ('t', c[-1][1].rstrip(), c[-1][2])
    return c


def drop(c, n):
    c = list(c)
    while n and c and c[0][0] == 't':
        k = min(n, len(c[0][1]))
        c[0] = ('t', c[0][1][k:], c[0][2])
        n -= k
        if not c[0][1]:
            c.pop(0)
    return c


def bogi_items(part):
    ps = [p for t in part.tops for p in t.iter(q('hp:p'))]
    out = []
    for p in ps:
        s = E.text(p)
        if not is_plain(p):
            if any(i.k == 'x' and ln(i.n) not in ('tbl', 'tab', 'lineBreak') for i in flow(p)):
                raise Keep
            continue
        if m := ITEM.match(s):
            out.append(trim(drop(content([p]), m.end())))
        elif s.strip() and not TITLE.fullmatch(s):
            if not out:
                raise Keep  # 보기 앞에 다른 글이 있으면 손대지 않는다
            out[-1] += [('t', ' ', None)] + trim(content([p]))
    return out


def choice_items(part):
    c = content([p for t in part.tops for p in t.iter(q('hp:p'))])
    vals, cur = [], None
    for x in c:
        if x[0] == 'eq':
            if cur is None:
                raise Keep
            cur.append(x)
            continue
        for s in re.split(f'([{CIRCLED}])', x[1]):
            if s and s in CIRCLED:
                if CIRCLED.index(s) != len(vals):
                    raise Keep
                cur = []
                vals.append(cur)
            elif cur is not None:
                cur.append(('t', s, x[2]))
            elif s.strip():
                raise Keep
    vals = [trim(v) for v in vals]
    if len(vals) != 5:
        raise Keep
    return vals


def size(c):
    return sum(len(x[1]) if x[0] == 't' else max(1, E.eqn.layout(E.script(x[1])).w / 700) for x in c)


# ---------------------------------------------------------------- 모양 배우기
def main_char(p, cps):
    n = Counter()
    for it in flow(p):
        if it.k == 't' and it.n.data.strip():
            cp = cps.get(it.run.get('charPrIDRef'))
            if cp is not None and kid(cp, 'supscript') is None and kid(cp, 'subscript') is None:
                n[it.run.get('charPrIDRef')] += len(it.n.data.strip()) / (3 if E.underlined(cp) else 1)
    return n.most_common(1)[0][0] if n else None


def _clean(e):
    e = copy.deepcopy(e)
    for x in list(e.iter(q('hp:linesegarray'))):
        x.getparent().remove(x)
    return e


def _shape(doc, qs):
    cps, roles, box, short, long = doc.char_prs(), {}, Counter(), Counter(), Counter()
    keep = {}

    def vote(counter, tops, bonus=0):
        x = [_clean(t) for t in tops]
        key = tuple(re.sub(r'\s+|[가-힣ㄱ-ㅎ①-⑤A-Za-z0-9,.]', '', all_text(t)) + '/'.join(f"{p.get('paraPrIDRef')}" for p in t.iter(q('hp:p')) if E.text(p).strip()) for t in x)
        counter[key] += 1 + bonus
        keep.setdefault((id(counter), key), x)
    for _, parts in qs:
        for pt in parts:
            if pt.kind in ('stem', 'ask', 'body'):
                c = main_char(pt.tops[0], cps)
                if c:
                    roles.setdefault(pt.kind, Counter())[pt.tops[0].get('paraPrIDRef'), c] += 1
            try:
                if pt.kind == 'bogi' and len(pt.tops) == 1 and not is_plain(pt.tops[0]) and len(bogi_items(pt)) >= 2:
                    vote(box, pt.tops)
                elif pt.kind == 'choices':
                    v = choice_items(pt)
                    sep = len(pt.tops) == 5 and all(is_plain(t) for t in pt.tops)
                    vote(long if sep else short, pt.tops, .5 if all(x and x[0][0] == 't' for x in v) else 0)
            except Keep:
                pass
    best = lambda c: keep[id(c), c.most_common(1)[0][0]] if c else []
    pick = best(short)
    rest = Counter({k: v for k, v in short.items() if (len(k) == 1) != (len(pick) == 1)})  # 한 줄형과 두 줄형을 다 배운다
    other = keep[id(short), rest.most_common(1)[0][0]] if rest else []
    return {k: c.most_common(1)[0][0] for k, c in roles.items()}, best(box), pick, best(long), other


def _prune(doc, roles, elems):
    """쓰인 정의만 남긴 작은 머리부"""
    ids = {'charPr': {c for _, c in roles.values()}, 'paraPr': {p for p, _ in roles.values()}, 'borderFill': set(), 'tabPr': set()}
    for t in elems:
        for e in t.iter():
            for k in ('charPr', 'paraPr', 'borderFill'):
                if e.get(k + 'IDRef'):
                    ids[k].add(e.get(k + 'IDRef'))
    for k in ('charPr', 'paraPr'):
        for x in doc.heads(k):
            if x.get('id') in ids[k]:
                for e in x.iter():
                    if e.get('borderFillIDRef'):
                        ids['borderFill'].add(e.get('borderFillIDRef'))
                    if e.get('tabPrIDRef'):
                        ids['tabPr'].add(e.get('tabPrIDRef'))
    h = etree.Element(q('hh:head'), nsmap={k: E.NS[k] for k in ('hh', 'hp', 'hc')})
    for ff in doc.heads('fontface'):
        f = etree.SubElement(h, q('hh:fontface'), lang=ff.get('lang'))
        for x in kids(ff, 'font'):
            etree.SubElement(f, q('hh:font'), id=x.get('id'), face=x.get('face'))
    for k, s in ids.items():
        h.extend(copy.deepcopy(x) for x in doc.heads(k) if x.get('id') in s)
    etree.cleanup_namespaces(h)
    return h


def to_xml(e):
    e = copy.deepcopy(e)
    e.tail = None
    etree.cleanup_namespaces(e)
    return etree.tostring(e, encoding='unicode')


def open_example(path):
    """예시 파일을 연다. PDF도 받는다."""
    if path.lower().endswith('.pdf'):
        import pdfread
        return pdfread.read(path)
    return E.Doc.open(path)


def learn(doc, name):
    """예시 문서 → 서식(규칙 + 모양 + 근거). JSON으로 저장할 수 있다."""
    C, R, seen = _count(doc), copy.deepcopy(E.DEFAULT_RULES), {}
    R.update(terms='', multi=False)
    for k, c in C.items():
        total = sum(c.values())
        seen[k] = dict(c.most_common(4))
        v, n = c.most_common(1)[0] if c else (None, 0)
        off = '' if k in ('eqFont', 'eqMargin') else 'keep'
        R[k] = v if n and n / total >= SURE and v != 'half' else off
    R['vocab'] = _vocab(doc)
    qs = questions(doc) if E.stems(doc) else []
    roles, box, short, long, other = _shape(doc, qs)
    return {'name': name, 'version': 1, 'rules': R, 'seen': seen, 'count': len(qs), 'roles': {k: list(v) for k, v in roles.items()},
            'head': to_xml(_prune(doc, roles, box + short + long + other)) if roles else '', 'box': [to_xml(x) for x in box],
            'short': [to_xml(x) for x in short], 'long': [to_xml(x) for x in long], 'short2': [to_xml(x) for x in other]}


def default_profile():
    R = copy.deepcopy(E.DEFAULT_RULES)
    R.update(vocab={}, num='one', comma='one', bogi='<보기>')
    return {'name': '기본 서식', 'version': 1, 'rules': R, 'seen': {}, 'count': 0, 'roles': {}, 'head': '', 'box': [], 'short': [], 'long': []}


def validate(o):
    """밖에서 온 서식 파일을 검사한다. 모르는 항목은 버리고, 틀린 값은 '그대로 두기'로 바꾼다."""
    d = default_profile()
    if not isinstance(o, dict) or not isinstance(o.get('rules'), dict) or not isinstance(o.get('name'), str) or not o['name'].strip():
        raise E.DocError('서식 파일이 아닙니다.')
    d['name'], r = o['name'].strip()[:60], o['rules']
    for k, (_, opts) in LABELS.items():
        v = r.get(k)
        off = '' if k in ('eqFont', 'eqMargin') else 'keep'
        ok = isinstance(v, str) and (k == 'eqFont' and len(v) < 60 or k == 'eqMargin' and (not v or (E._num(v) or -1) >= 0 or E._num(v) == 0)
                                     or k == 'eqSize' and (v in ('match', 'keep') or v.isdigit() and 100 <= int(v) <= 10000)
                                     or opts and v in [x for x, _ in opts])
        d['rules'][k] = v if ok else off
    d['rules']['multi'] = r.get('multi') is True
    d['rules']['terms'] = r['terms'] if isinstance(r.get('terms'), str) else ''
    d['rules']['vocab'] = {a: b for a, b in r.get('vocab', {}).items() if isinstance(b, str) and a.strip()} if isinstance(r.get('vocab'), dict) else {}
    d['seen'] = {k: v for k, v in o.get('seen', {}).items() if k in LABELS and isinstance(v, dict)} if isinstance(o.get('seen'), dict) else {}
    d['count'] = o['count'] if isinstance(o.get('count'), int) else 0
    try:  # 모양은 전부 읽힐 때만 쓴다
        if o.get('head'):
            h = etree.fromstring(o['head'], E.PARSER)
            ids = {k: {x.get('id') for x in h.iter(q('hh:' + k))} for k in ('charPr', 'paraPr')}
            for k in ('box', 'short', 'long'):
                for x in o[k]:
                    for p in etree.fromstring(x, E.PARSER).iter(q('hp:p')):
                        if p.get('paraPrIDRef') not in ids['paraPr']:
                            raise ValueError
            for p, c in o['roles'].values():
                if p not in ids['paraPr'] or c not in ids['charPr']:
                    raise ValueError
            for k in ('roles', 'head', 'box', 'short', 'long'):
                d[k] = o[k]
    except (etree.XMLSyntaxError, ValueError, KeyError, TypeError, AttributeError):
        raise E.DocError('서식 파일의 모양 정보가 손상되었습니다.')
    return d


# ---------------------------------------------------------------- 입히기
class Importer:
    """예시의 글자·문단 모양을 다른 문서로 옮긴다."""
    def __init__(self, doc, head):
        self.doc, self.memo = doc, {}
        self.src = {k: {x.get('id'): x for x in head.iter(q('hh:' + k))} for k in ('charPr', 'paraPr', 'borderFill', 'tabPr')}
        self.faces = {f.get('lang'): {x.get('id'): x.get('face') for x in f} for f in head.iter(q('hh:fontface'))}
        self.style = attr(next(iter(doc.heads('style')), None), 'id', '0')

    def get(self, kind, i):
        if (kind, i) not in self.memo:
            self.memo[kind, i] = self.make(kind, i)
        return self.memo[kind, i]

    def add(self, kind, e):
        parent = {'charPr': 'charProperties', 'paraPr': 'paraProperties', 'borderFill': 'borderFills', 'tabPr': 'tabProperties'}[kind]
        return E.Builder.intern(self.doc.heads(parent)[0], kind, e)

    def make(self, kind, i):
        e = self.src[kind].get(i)
        if e is None:
            return self.doc.heads(kind)[0].get('id')
        e = copy.deepcopy(e)
        for x in e.iter():
            if x.get('borderFillIDRef'):
                x.set('borderFillIDRef', self.get('borderFill', x.get('borderFillIDRef')))
            if x.get('tabPrIDRef'):
                x.set('tabPrIDRef', self.get('tabPr', x.get('tabPrIDRef')))
        if kind == 'charPr':
            ref = kid(e, 'fontRef')
            for ff in self.doc.heads('fontface'):
                lang = ff.get('lang')
                face = self.faces.get(lang, {}).get(attr(ref, lang.lower()))
                if face:
                    ref.set(lang.lower(), E.ensure_face(ff, face))
        elif kind == 'paraPr':
            h = kid(e, 'heading')
            if h is not None:
                h.set('type', 'NONE')
                h.set('idRef', '0')
        return self.add(kind, e)

    def tree(self, xml):
        t = etree.fromstring(xml, E.PARSER)
        for e in t.iter():
            for k in ('charPr', 'paraPr', 'borderFill'):
                if e.get(k + 'IDRef'):
                    e.set(k + 'IDRef', self.get(k, e.get(k + 'IDRef')))
            if e.get('styleIDRef'):
                e.set('styleIDRef', self.style)
            if ln(e) in ('tbl', 'equation'):
                e.set('id', str(E.rid()))
        return t

    def blend(self, base, old, bold=False):
        """바탕 글자 모양(base)에 원래 글자(old)의 밑줄·첨자·기울임(·굵게)만 남긴 모양"""
        if (base, old, bold) in self.memo:
            return self.memo[base, old, bold]
        cps = self.doc.char_prs()
        b, o, out = cps.get(base), cps.get(old), base
        if b is not None and o is not None:
            n = copy.deepcopy(b)
            at = lambda *names: max((n.index(x) for x in kids(n, *names)), default=-1) + 1
            for name in ('italic', 'bold'):
                if kid(o, name) is not None and kid(n, name) is None and (name == 'italic' or bold):
                    n.insert(at('fontRef', 'ratio', 'spacing', 'relSz', 'offset', 'italic'), copy.deepcopy(kid(o, name)))
            if E.underlined(o) and not E.underlined(n):
                if kid(n, 'underline') is not None:
                    n.replace(kid(n, 'underline'), copy.deepcopy(kid(o, 'underline')))
                else:
                    n.insert(at('fontRef', 'ratio', 'spacing', 'relSz', 'offset', 'italic', 'bold'), copy.deepcopy(kid(o, 'underline')))
            for name in ('supscript', 'subscript'):
                if kid(o, name) is not None and kid(n, name) is None:
                    n.append(copy.deepcopy(kid(o, name)))
            out = self.add('charPr', n)
        self.memo[base, old, bold] = out
        return out

    def fill(self, slot, run, a, b, c):
        """slot 글의 [a,b)를 내용물 c로 바꾼다."""
        s, base = slot.data, run.get('charPrIDRef')
        pieces = [(x[0], x[1], self.blend(base, x[2], True) if x[0] == 't' and x[2] else base) for x in c]
        if all(k == 't' and cid == base for k, _, cid in pieces):
            slot.data = s[:a] + ''.join(v for _, v, _ in pieces) + s[b:]
            return
        t = slot.e if slot.k == 'text' else slot.e.getparent()
        rest = list(t) if slot.k == 'text' else list(slot.e.itersiblings())
        t2, r2 = etree.Element(q('hp:t')), etree.Element(q('hp:run'), dict(run.attrib))
        after = list(t.itersiblings())
        t2.extend(rest)
        slot.data, t2.text = s[:a], s[b:]
        r2.append(t2)
        r2.extend(after)
        runs = []
        for k, v, cid in pieces:
            r = etree.Element(q('hp:run'), charPrIDRef=cid)
            if k == 't':
                etree.SubElement(r, q('hp:t')).text = v
            else:
                r.append(copy.deepcopy(v))
            runs.append(r)
        i = run.getparent().index(run)
        run.getparent()[i + 1:i + 1] = runs + [r2]


def _slots(tops):
    """[(Slot, run)] 과 수식 [(순서, 요소)]"""
    out = []
    for t in tops:
        for p in t.iter(q('hp:p')):
            for it in flow(p):
                if it.k == 't':
                    out.append(('t', it.n, it.run))
                elif ln(it.n) == 'equation':
                    out.append(('eq', it.n, it.run))
    return out


def put_choices(imp, xmls, vals):
    tops = [imp.tree(x) for x in xmls]
    seq = _slots(tops)
    marks = [(i, m.start()) for i, (k, s, _) in enumerate(seq) if k == 't' for m in re.finditer(f'[{CIRCLED}]', s.data)]
    for n in range(4, -1, -1):
        i, pos = marks[n]
        e_i, e_pos = marks[n + 1] if n < 4 else (len(seq), 0)
        spans = []
        for j in range(i, min(e_i + 1, len(seq))):
            k, s, run = seq[j]
            if k == 'eq':
                if j < e_i:
                    s.getparent().remove(s)
                continue
            a = pos + 1 if j == i else 0
            b = e_pos if j == e_i else len(s.data)
            spans.append((s, run, a, b))
        text = [(s, r, a + len(s.data[a:b]) - len(s.data[a:b].lstrip()), a + len(s.data[a:b].rstrip())) for s, r, a, b in spans if s.data[a:b].strip()]
        for s, _, a, b in reversed(text[1:]):
            s.data = s.data[:a] + s.data[b:]
        if text:
            s, r, a, b = text[0]
        else:
            s, r, _, b = spans[0]
            a = b
        imp.fill(s, r, a, b, vals[n])
    return tops


def put_box(imp, xmls, items):
    top = imp.tree(xmls[0])
    ps = [p for p in top.iter(q('hp:p')) if is_plain(p) and E.text(p).strip() and not TITLE.fullmatch(E.text(p))]
    first = next(p for p in ps if ITEM.match(E.text(p)))
    n = sum(bool(ITEM.match(E.text(p))) for p in ps)
    host, pat = first.getparent(), copy.deepcopy(first)
    made = []
    for k, c in enumerate(items):
        p = copy.deepcopy(pat)
        seq = [(s, r) for kind, s, r in _slots([p]) if kind == 't']
        for e in list(p.iter(q('hp:equation'))):
            e.getparent().remove(e)
        full = ''.join(s.data for s, _ in seq)
        m, letter = ITEM.match(full), 'ㄱㄴㄷㄹㅁㅂㅅㅇ'[k] if k < 8 else '·'
        a, done = 0, False
        for s, r in seq:  # 앞쪽 'ㄱ. '는 남기고 나머지를 비운다
            d = s.data
            cut = min(len(d), max(0, m.end() - a))
            s.data = d[:cut].replace('ㄱ', letter)
            a += len(d)
            if a >= m.end() and not done:
                done, at = True, (s, r, cut)
        imp.fill(at[0], at[1], at[2], at[2], c)
        made.append(p)
    i = host.index(first)
    for p in ps:
        if p.getparent() is host:
            host.remove(p)
    host[i:i] = made
    # 항목 수가 달라지면 상자 높이의 최솟값도 맞춘다. 한글이 내용에 맞게 다시 늘린다.
    tc = host.getparent()
    if ln(tc) == 'tc' and len(items) < n:
        z = kid(tc, 'cellSz')
        z.set('height', str(int(int(z.get('height')) * len(items) / n)))
    return [top]


def restyle(imp, p, role):
    para, c = role
    base, cps = imp.get('charPr', c), imp.doc.char_prs()
    p.set('paraPrIDRef', imp.get('paraPr', para))
    runs = [r for r in kids(p, 'run') if any(ln(x) in ('t', 'equation') for x in r)]
    bold = [kid(cps.get(r.get('charPrIDRef')), 'bold') is not None for r in runs if ''.join(r.itertext()).strip()]
    for r in runs:
        r.set('charPrIDRef', imp.blend(base, r.get('charPrIDRef'), not all(bold)))


def convert(src, profile, skip=(), number=None):
    """새 문제(src)를 서식에 맞춘 새 문서로 만든다. (문서, 글 변경 목록, 한 일 목록)"""
    d, R, notes = src.clone(), profile['rules'], []
    d.images = src.images
    changes, props = E.apply_rules(d, {**R, 'fonts': {}, 'sizes': {}}, skip)
    notes += [f'{k}: {n}개' for k, n in props.items()]
    did = Counter()
    if profile['head']:
        imp, roles = Importer(d, etree.fromstring(profile['head'], E.PARSER)), profile['roles']
        any_role = roles.get('stem') or next(iter(roles.values()), None)
        for _, parts in questions(d):
            for pt in parts:
                try:
                    new = None
                    if pt.kind == 'bogi' and profile['box']:
                        items = bogi_items(pt)
                        new = items and put_box(imp, profile['box'], items)
                        did['보기 상자를 예시 모양으로 바꿈'] += bool(new)
                    elif pt.kind == 'choices':
                        vals = choice_items(pt)
                        fits = max(map(size, vals)) <= 9
                        x = (profile['short'] or profile['long']) if fits else (profile['long'] or profile['short'])
                        new = x and put_choices(imp, x, vals)
                        did['선택지를 예시 모양으로 바꿈'] += bool(new)
                    if new:
                        if any(next(t.iter(q('hp:secPr')), None) is not None for t in pt.tops):
                            raise Keep
                        host = pt.tops[0].getparent()
                        i = host.index(pt.tops[0])
                        for t in pt.tops:
                            host.remove(t)
                        host[i:i] = new
                    elif pt.kind in ('stem', 'ask', 'body') and any_role:
                        role = roles.get(pt.kind) or roles.get('ask' if pt.kind == 'body' else 'stem') or any_role
                        restyle(imp, pt.tops[0], role)
                        did['발문·본문의 글꼴과 문단 모양을 맞춤'] += 1
                except Keep:
                    did['그림이 섞여 있어 모양을 그대로 둔 보기·선택지'] += 1
        E.fix_equations(d, R)
    notes += [k if n == 1 else f'{k} ({n}곳)' for k, n in did.items() if n]
    if number is not None:
        for i, (p, _) in enumerate(E.stems(d)):
            slots = [it.n for it in flow(p) if it.k == 't']
            m = re.search(r'\d+', ''.join(s.data for s in slots))
            E.splice(slots, m.start(), m.end(), str(number + i))
    d.dirty = True
    return d, changes, notes


def from_text(s, font='HYhwpEQ'):
    """적은 글을 문서로 만든다. 수식은 $...$."""
    lines = [x.rstrip() for x in s.replace('\r', '').strip('\n').split('\n')]
    d = E.blank('')
    B, st = E.Builder(d, font), ('0', '0', '0')
    first, empty = d.top_paras()[:2]
    empty.getparent().remove(empty)
    new = E.frag(''.join(B.para(x, st) for x in lines))
    first.set('paraPrIDRef', '0')
    old = kids(first, 'run')[-1]
    first.replace(old, kids(new[0], 'run')[0])
    kids(first, 'run')[0].set('charPrIDRef', '0')
    first.getparent().extend(new[1:])
    d.name, d.dirty = '새 문제.hwpx', True
    return d


# ---------------------------------------------------------------- 한글 클립보드
def clipboard_has_hangul():
    import win32clipboard as cb
    return bool(cb.IsClipboardFormatAvailable(cb.RegisterClipboardFormat('Hwp Native')))


def _with_hangul(fn):
    import os
    import shutil
    import tempfile

    import pythoncom
    pythoncom.CoInitialize()
    tmp, h, stop = tempfile.mkdtemp(prefix='munje_'), None, lambda: None
    try:
        try:
            h, stop = E.start_hangul()
        except pythoncom.com_error:
            raise E.DocError('한글을 띄우지 못했습니다. 이 PC에 한컴오피스 한글이 설치되어 있어야 합니다.')
        return fn(h, os.path.join(tmp, 'x.hwpx'))
    except pythoncom.com_error as e:
        raise E.DocError(f'한글과 통신이 끊겼습니다. 한글이 안내창을 띄운 채 멈췄거나 파일이 너무 클 수 있습니다. 그 파일을 한글에서 직접 열어 안내창이 뜨는지 보고 다시 해 주세요.\n({e.strerror})')
    finally:
        if h is not None:
            try:
                h.Clear(1)
                h.Quit()
            except Exception:
                pass
            h = None
        stop()
        shutil.rmtree(tmp, ignore_errors=True)
        pythoncom.CoUninitialize()


def paste_in():
    """한글에서 복사한 내용을 문서로 받는다."""
    def fn(h, p):
        if not h.HAction.Run('Paste') or not h.SaveAs(p, 'HWPX', ''):
            raise E.DocError('한글에서 복사한 내용을 읽지 못했습니다. 다시 복사해 주세요.')
        with open(p, 'rb') as f:
            return E.Doc.from_bytes(f.read(), '붙여넣은 문제.hwpx')
    return _with_hangul(fn)


def copy_out(doc):
    """문서 전체를 한글 형식으로 클립보드에 넣는다."""
    data = doc.to_bytes()

    def fn(h, p):
        with open(p, 'wb') as f:
            f.write(data)
        if not h.Open(p, 'HWPX', 'forceopen:true'):
            raise E.DocError('한글이 결과를 열지 못했습니다.')
        h.HAction.Run('SelectAll')
        if not h.HAction.Run('Copy'):
            raise E.DocError('클립보드에 복사하지 못했습니다. 다시 눌러 주세요.')
    _with_hangul(fn)
