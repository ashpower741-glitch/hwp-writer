"""문제 원고(텍스트) → 서식을 입힌 한글 문단. 한글 프로그램 없이 하는 일은 모두 여기에 있다."""
import copy
import os
import re
from collections import Counter

from lxml import etree

import engine as E
import learn as L
from engine import CIRCLED, attr, escape, flow, frag, kid, kids, ln, q

MM = 283.465
OBJ_LINE = re.compile(r'⟪(\d+)⟫')
LATEX = re.compile(r'\\[A-Za-z]+')
Err = E.DocError


# ---------------------------------------------------------------- 원고 읽기
def broken(s):
    """{A_1}^{2} 꼴이 있는가. 한글은 이런 식의 뒷부분을 첨자로 끌고 들어간다. _{k_1}^{n} 은 괜찮다."""
    st = []
    for i, c in enumerate(s):
        if c == '{':
            st.append(i)
        elif c == '}' and st:
            a = st.pop()
            if re.match(r'\s*[\^_]', s[i + 1:]) and re.search(r'_\s*(?:\w+|\{[^{}]*\})\s*\}*\s*$', s[a + 1:i]) and s[:a].rstrip()[-1:] not in ('_', '^'):
                return True
    return False


class Source:
    """lines: [(글, 나누기)], objs: 표·그림·상자. 원고의 표·그림·상자는 ⟪번호⟫ 문단으로 바꿔 두었다가 마지막에 넣는다."""
    def __init__(self, text, folder):
        self.lines, self.objs, self.count = [], [], 0
        rows, i, brk = text.replace('\r', '').lstrip('\ufeff').split('\n'), 0, ''
        while i < len(rows):
            s = rows[i].strip()
            i += 1
            if not s:
                continue
            if s in ('===단===', '===쪽==='):
                brk = 'columnBreak' if '단' in s else 'pageBreak'
                continue
            if s.startswith('|'):
                t = [s]
                while i < len(rows) and rows[i].strip().startswith('|'):
                    t.append(rows[i].strip())
                    i += 1
                s = self.obj(('table', self.table(t)))
            elif m := re.fullmatch(r'!\[(.*?)\]\((.+)\)', s):
                p = m[2] if os.path.isabs(m[2]) else os.path.join(folder, m[2])
                if not os.path.isfile(p):
                    raise Err(f'그림 파일이 없습니다: {p}')
                w = re.search(r'[\d.]+', m[1])
                s = self.obj(('image', p, float(w[0]) if w else 60))
            elif s == ':::상자':
                t = []
                while i < len(rows) and rows[i].strip() != ':::':
                    t.append(rows[i].strip())
                    i += 1
                if i == len(rows):
                    raise Err(':::상자 를 닫는 ::: 줄이 없습니다.')
                i += 1
                s = self.obj(('frame', [x for x in t if x]))
            elif re.match(r'\d{1,3}\.\s', s):
                self.count += 1
            self.lines.append((s, brk))
            brk = ''
        if not self.count:
            raise Err('원고에 "1. "처럼 번호로 시작하는 문항이 없습니다.')
        self.lint(text)

    def obj(self, o):
        self.objs.append(o)
        return f'⟪{len(self.objs) - 1}⟫'

    @staticmethod
    def table(t):
        rows = [[c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', r.strip()[1:].removesuffix('|'))] for r in t]
        al = ['CENTER'] * len(rows[0])
        for k, r in enumerate(rows):
            if all(re.fullmatch(r':?-+:?', c) for c in r):
                al = ['LEFT' if c[0] == ':' and c[-1] != ':' else 'RIGHT' if c[-1] == ':' and c[0] != ':' else 'CENTER' for c in r]
                rows.pop(k)
                break
        if len({len(r) for r in rows}) != 1:
            raise Err('표의 줄마다 칸 수가 다릅니다: ' + t[0])
        return rows, al

    @staticmethod
    def lint(text):
        eqs = re.findall(r'(?<!\\)\$([^$\n]+)\$', text)
        for s in eqs:
            if m := LATEX.search(s):
                raise Err(f'수식 "{s}"에 LaTeX 명령 {m[0]} 이(가) 있습니다. 한글 수식 문법으로 써 주세요 (references/equations.md).')
            if broken(s):
                raise Err(f'수식 "{s}": 아래첨자로 끝난 묶음 {{…}} 바로 뒤에 첨자를 붙이면 한글이 식을 망가뜨립니다. '
                          '묶지 말고 마지막 글자에 붙여 쓰세요. 예: {Cr_2 O_7}^{2-} → Cr_2 O_7^{2-}')
            if re.match(r'\s*(?:rm\s*)?[_^]', s):
                raise Err(f'수식 "{s}": 첨자로 시작하면 한글이 아무것도 그리지 않습니다. 앞에 {{}} 를 붙이세요. 예: {{}}_n C _r')
            if '<=>' in s:
                raise Err(f'수식 "{s}": 가역 반응 화살표는 <=> 가 아니라 lrharpoons 입니다.')
            if s.count('{') != s.count('}'):
                raise Err(f'수식 "{s}"의 중괄호 짝이 맞지 않습니다.')
        for r in text.split('\n'):
            if len(re.findall(r'(?<!\\)\$', r)) % 2:
                raise Err(f'$ 짝이 맞지 않습니다: {r.strip()[:60]}')


def inline(s):
    """'가 __밑줄__ **굵게** $식$' → [('t',글,꾸밈) | ('eq',식,꾸밈)]"""
    out, deco = [], frozenset()
    for k, v in E.split_eq(s):
        if k != 't':
            out.append((k, v, deco))
            continue
        for x in re.split(r'((?<!_)__(?!_)|(?<!\*)\*\*(?!\*))', v):
            if x in ('__', '**'):
                deco = deco ^ {x}
            elif x:
                out.append(('t', x, deco))
    if deco:
        raise Err(f'__밑줄__ 또는 **굵게** 표시의 짝이 맞지 않습니다: {s[:60]}')
    return out


class Decor:
    """꾸밈(밑줄·굵게)이 들어간 글자 모양을 만든다."""
    def __init__(self, doc):
        self.doc, self.memo = doc, {}

    def char(self, base, deco):
        if not deco:
            return base
        if (base, deco) not in self.memo:
            c = copy.deepcopy(self.doc.char_prs()[base])
            if '__' in deco:
                u = kid(c, 'underline')
                if u is None:
                    u = frag('<hh:underline type="BOTTOM" shape="SOLID" color="#000000"/>')[0]
                    last = [x for x in c if ln(x) in ('fontRef', 'ratio', 'spacing', 'relSz', 'offset', 'italic', 'bold')][-1]
                    c.insert(c.index(last) + 1, u)
                u.set('type', 'BOTTOM')
            if '**' in deco and kid(c, 'bold') is None:
                c.insert(c.index(kid(c, 'offset')) + 1, etree.Element(q('hh:bold')))
            self.memo[base, deco] = E.Builder.intern(self.doc.heads('charProperties')[0], 'charPr', c)
        return self.memo[base, deco]

    def runs(self, s, base):
        h, o = int(self.doc.char_prs()[base].get('height')), ''
        for k, v, d in inline(s):
            o += f'<hp:run charPrIDRef="{self.char(base, d)}">' + (E.eq_xml(v, h, 'HYhwpEQ') if k == 'eq' else f'<hp:t>{escape(v)}</hp:t>') + '</hp:run>'
        return o or f'<hp:run charPrIDRef="{base}"><hp:t/></hp:run>'

    def para(self, s, para, style, base):
        return f'<hp:p id="0" paraPrIDRef="{para}" styleIDRef="{style}" pageBreak="0" columnBreak="0" merged="0">{self.runs(s, base)}</hp:p>'


def draft(src):
    """원고 → 서식 없는 문서"""
    d = E.blank('')
    first, empty = d.top_paras()[:2]
    empty.getparent().remove(empty)
    D, new = Decor(d), []
    for s, b in src.lines:
        p = frag(D.para(s, '0', '0', '0'))[0]
        if b:
            p.set(b, '1')
        new.append(p)
    first.set('paraPrIDRef', '0')
    first.remove(kids(first, 'run')[-1])
    for r in kids(new[0], 'run'):
        first.append(r)
    kids(first, 'run')[0].set('charPrIDRef', '0')
    first.getparent().extend(new[1:])
    d.dirty = True
    return d


# ---------------------------------------------------------------- 모양
def edit_para(doc, pid, **kw):
    """문단 모양 pid를 조금 바꾼 모양의 번호. align, flat(들여쓰기·탭·번호 없음), keep(다음 문단과 함께)"""
    e = copy.deepcopy(next(x for x in doc.heads('paraPr') if x.get('id') == pid))
    if kw.get('align'):
        kid(e, 'align').set('horizontal', kw['align'])
    if kw.get('flat'):
        h = kid(e, 'heading')
        if h is not None:
            h.set('type', 'NONE')
            h.set('idRef', '0')
            h.set('level', '0')
        for x in e.iter(q('hc:intent'), q('hc:left')):
            x.set('value', '0')
    if kw.get('hang'):  # 둘째 줄부터 들여쓰기. 예전 단위(default 쪽)는 값이 두 배다
        for x in e.iter(q('hc:intent')):
            new = ln(x.getparent().getparent()) == 'case'
            x.set('value', str(-kw['hang'] * (1 if new else 2)))
    if kw.get('keep'):
        b = kid(e, 'breakSetting')
        b.set('keepWithNext', '1')
        b.set('keepLines', '1')
    return E.Builder.intern(doc.heads('paraProperties')[0], 'paraPr', e)


def set_width(tbl, w):
    old = int(kid(tbl, 'sz').get('width'))
    if old == w or old <= 0:
        return
    for z in [kid(tbl, 'sz')] + list(tbl.iter(q('hp:cellSz'))):
        z.set('width', str(round(int(z.get('width')) * w / old)))


_FB = []


def fallback():
    """예시에서 보기 상자나 선택지 모양을 배우지 못했을 때 쓰는 기본 모양"""
    if not _FB:
        d = E.blank('')
        ask = '이에 대한 설명으로 옳은 것만을 <보기>에서 있는 대로 고른 것은?'
        E.add_question(d, '가', ask, ['가', '나', '다'], E.PRESETS[0])
        E.add_question(d, '가', '', [], ['가나다라마바사아자차카타'] * 5)
        d.dirty = True
        _FB.append(L.learn(d, 'fb'))
    return _FB[0]


def num_look(doc, stems):
    """문항 번호만 다르게 꾸민 시험지인지 본다: {'height','bold','face'} 또는 None"""
    cps, n = doc.char_prs(), Counter()
    faces = {f.get('id'): f.get('face') for f in kids(next(iter(doc.heads('fontface'))), 'font')}
    look = lambda c: (int(c.get('height')), kid(c, 'bold') is not None, faces.get(attr(kid(c, 'fontRef'), 'hangul'), ''))
    for p, _ in stems:
        t = next((i for i in flow(p) if i.k == 't' and i.n.data.strip()), None)
        m = L.main_char(p, cps)
        if t is not None and m in cps and t.run.get('charPrIDRef') in cps:
            a, b = look(cps[t.run.get('charPrIDRef')]), look(cps[m])
            n[None if a == b else a] += 1
    v = n.most_common(1)[0] if n else (None, 0)
    return dict(zip(('height', 'bold', 'face'), v[0])) if v[0] and v[1] > .6 * sum(n.values()) else None


def mark_number(doc, p, look):
    """발문 앞의 '12.'만 따로 꾸민다."""
    it = next((i for i in flow(p) if i.k == 't' and i.n.data.strip()), None)
    m = it is not None and it.n.k == 'text' and re.match(r'\s*\d+\.', it.n.data)
    if not m:
        return
    c = copy.deepcopy(doc.char_prs()[it.run.get('charPrIDRef')])
    c.set('height', str(look['height']))
    if look['bold'] and kid(c, 'bold') is None:
        c.insert(c.index(kid(c, 'offset')) + 1, etree.Element(q('hh:bold')))
    if look.get('face'):
        for ff in doc.heads('fontface'):
            kid(c, 'fontRef').set(ff.get('lang').lower(), E.ensure_face(ff, look['face']))
    cid = E.Builder.intern(doc.heads('charProperties')[0], 'charPr', c)
    r = etree.Element(q('hp:run'), charPrIDRef=cid)
    etree.SubElement(r, q('hp:t')).text = m[0]
    it.n.data = it.n.data[m.end():]
    if it.n.e.getprevious() is not None:  # 앞에 쪽 설정이 있는 줄이면 그 뒤에 넣는다
        r2 = etree.Element(q('hp:run'), dict(it.run.attrib))
        t = it.n.e
        rest = [t] + list(t.itersiblings())
        r2.extend(rest)
        it.run.addnext(r)
        r.addnext(r2)
    else:
        it.run.addprevious(r)


def style_doc(d, prof, width):
    """배운 서식을 입힌다. L.convert와 같지만, 배우지 못한 모양은 기본 모양으로 채운다."""
    R = {**prof['rules']}
    E.apply_rules(d, {**R, 'fonts': {}, 'sizes': {}})
    fb, warn = fallback(), []
    fimp = L.Importer(d, etree.fromstring(fb['head'], E.PARSER))
    imp = L.Importer(d, etree.fromstring(prof['head'], E.PARSER)) if prof['head'] else fimp
    roles = prof['roles'] or fb['roles']
    main = roles.get('stem') or next(iter(roles.values()))
    text_role = roles.get('ask') or main
    for _, parts in L.questions(d):
        for n, pt in enumerate(parts):
            try:
                new, used = None, imp
                if pt.kind == 'bogi':
                    items, x = L.bogi_items(pt), prof['box']
                    if not x:
                        used, x = fimp, fb['box']
                    new = L.put_box(used, x, items)
                    if used is fimp:
                        for t in new:
                            for tb in t.iter(q('hp:tbl')):
                                set_width(tb, width)
                elif pt.kind == 'choices':
                    v = L.choice_items(pt)
                    fits = max(map(L.size, v)) <= 9
                    x = (prof['short'] if fits else prof['long'])
                    if x and fits and max(map(L.size, v)) > 4.5 and len(x) == 1:  # 다섯 개를 한 줄에 두는 모양에는 길다
                        x = prof.get('short2') or []
                    if not x:
                        used, x = fimp, fb['short' if fits else 'long']
                    new = L.put_choices(used, x, v)
                if new:
                    if used is not imp or imp is fimp:  # 기본 모양의 글자는 예시 본문의 글꼴로
                        base = imp.get('charPr', text_role[1])
                        for t in new:
                            for r in t.iter(q('hp:run')):
                                r.set('charPrIDRef', imp.blend(base, r.get('charPrIDRef'), True))
                    swap(pt.tops, new)
                elif pt.kind in ('stem', 'ask', 'body'):
                    L.restyle(imp, pt.tops[0], roles.get(pt.kind) or (text_role if pt.kind == 'body' else main))
            except L.Keep:
                warn.append(f'모양을 그대로 둔 곳: {L.all_text(pt.tops[0])[:40]}')
    return warn


def swap(old, new):
    host, i = old[0].getparent(), old[0].getparent().index(old[0])
    first = old[0]
    if next(first.iter(q('hp:secPr')), None) is not None:
        raise L.Keep
    for b in ('pageBreak', 'columnBreak'):
        new[0].set(b, first.get(b, '0'))
    for t in old:
        host.remove(t)
    host[i:i] = new


def transfer(d, base):
    """문서 d의 바깥 문단들을 base의 서식 번호로 바꿔 돌려준다. 쪽 설정은 옮기지 않는다."""
    imp, out = L.Importer(base, d.head), []
    for p in d.top_paras():
        t = imp.tree(L.to_xml(p))
        for r in kids(t, 'run'):
            for x in list(r):
                if ln(x) in ('secPr', 'ctrl'):
                    r.remove(x)
            if not len(r):
                t.remove(r)
        out.append(t)
    return out


# ---------------------------------------------------------------- 자동 번호를 쓰는 양식
def num_format(doc, pid):
    """문단 모양의 자동 번호: None | (수준, 형식)"""
    pr = next((x for x in doc.heads('paraPr') if x.get('id') == pid), None)
    h = kid(pr, 'heading')
    if h is None or h.get('type') not in ('OUTLINE', 'NUMBER'):
        return None
    ref = h.get('idRef')
    if h.get('type') == 'OUTLINE':
        ref = attr(next(doc.secs[0][1].iter(q('hp:secPr')), None), 'outlineShapeIDRef')
    lv = int(h.get('level', 0))
    nb = next((x for x in doc.heads('numbering') if x.get('id') == ref), None)
    ph = next((x for x in kids(nb, 'paraHead') if x.get('level') == str(lv + 1)), None)
    return lv, attr(ph, 'numFormat', 'DIGIT')


def auto_roles(doc, given=None):
    """양식 문서에서 문항·선택지·본문·상자의 본보기 문단을 찾는다. 자동 번호가 없으면 None."""
    tops, r = doc.top_paras(), {}
    for i, p in enumerate(tops):
        f = num_format(doc, p.get('paraPrIDRef'))
        t = E.text(p).strip()
        if f and f[1] == 'CIRCLED_DIGIT':
            r.setdefault('choice', i)
        elif f and f[1] == 'DIGIT' and 'stem' not in r:
            r['stem'] = i
        elif not f and L.is_plain(p) and t:
            r.setdefault('body', i)
        if any(ln(x.n) == 'tbl' and x.n.get('rowCnt') == x.n.get('colCnt') == '1' for x in flow(p) if x.k == 'x'):
            r.setdefault('box', i)
    r.update(given or {})
    for k, v in r.items():
        if not 0 <= v < len(tops):
            raise Err(f'본보기 {k}={v}: 그런 문단이 없습니다.')
    if 'stem' not in r or not (given or num_format(doc, tops[r['stem']].get('paraPrIDRef'))):
        return None
    return {k: tops[v] for k, v in r.items()}


def base_char(doc, p):
    return L.main_char(p, doc.char_prs()) or next((r.get('charPrIDRef') for r in p.iter(q('hp:run'))), '0')


def by_form(base, tops, roles):
    """양식의 본보기 문단을 본떠 문항을 짠다."""
    imp = L.Importer(base, base.head)
    look = {k: (p.get('paraPrIDRef'), p.get('styleIDRef'), base_char(base, p)) for k, p in roles.items()}
    if 'body' not in look:
        s = look['stem']
        look['body'] = edit_para(base, s[0], flat=True), attr(next(iter(base.heads('style')), None), 'id', '0'), s[2]
    auto = {k: bool(num_format(base, v[0])) for k, v in look.items()}

    def make(c, role, align=None, hang=0):
        pid, sid, ch = look[role]
        if hang:
            pid = edit_para(base, pid, flat=True, hang=hang)
        if align:
            pid = edit_para(base, pid, align=align, flat=True)
        p = frag(f'<hp:p id="0" paraPrIDRef="{pid}" styleIDRef="{sid}" pageBreak="0" columnBreak="0" merged="0"/>')[0]
        for x in c or [('t', '', None)]:
            r = etree.SubElement(p, q('hp:run'), charPrIDRef=imp.blend(ch, x[2], True) if x[2] else ch)
            if x[0] == 't':
                etree.SubElement(r, q('hp:t')).text = x[1]
            else:
                r.append(copy.deepcopy(x[1]))
        return p
    out, heads = [], [i for i, p in enumerate(tops) if E.STEM.match(E.text(p))]
    for a, b in zip(heads, heads[1:] + [len(tops)]):
        for pt in L.split_parts(tops[a:b]):
            c = [] if pt.kind == 'blank' else L.content(pt.tops[:1])
            if pt.kind == 'stem':
                new = [make(L.trim(L.drop(c, E.STEM.match(E.text(pt.tops[0])).end())) if auto['stem'] else c, 'stem')]
            elif pt.kind == 'choices':
                v = L.choice_items(pt)
                if 'choice' in look:
                    new = [make(x if auto['choice'] else [('t', CIRCLED[i] + ' ', None)] + x, 'choice') for i, x in enumerate(v)]
                else:
                    new = [make([('t', CIRCLED[i] + ' ', None)] + x, 'body') for i, x in enumerate(v)]
            elif pt.kind == 'bogi':
                ps = [make([('t', '<보기>', None)], 'body', 'CENTER')] + [
                    make([('t', 'ㄱㄴㄷㄹㅁㅂㅅ'[i] + '. ', None)] + x, 'body', hang=1500) for i, x in enumerate(L.bogi_items(pt))]
                new = [make_box(base, ps, roles.get('box'), look['body'])]
            else:
                new = [make(c, 'body')]
            for k in ('pageBreak', 'columnBreak'):
                new[0].set(k, pt.tops[0].get(k, '0'))
            out += new
    return out


def make_box(base, ps, sample, look, width=None):
    """문단 ps를 네모 칸에 넣은 문단. sample은 양식에 있던 네모 칸 문단이다."""
    if sample is not None:
        top = copy.deepcopy(sample)
        for x in list(top.iter(q('hp:linesegarray'))):
            x.getparent().remove(x)
        for r in kids(top, 'run'):
            for x in list(r):
                if ln(x) in ('secPr', 'ctrl'):
                    r.remove(x)
        for t in top.iter(q('hp:tbl')):
            t.set('id', str(E.rid()))
            t.set('pageBreak', 'NONE')  # 상자가 단 사이에서 쪼개지지 않게
            kid(t, 'pos').set('treatAsChar', '1')
        sub = next(top.iter(q('hp:subList')))
        for x in kids(sub, 'p'):
            sub.remove(x)
        sub.extend(ps)
        return top
    pid = edit_para(base, look[0], flat=True)
    w = width or E.col_width(base.secs[-1][1])
    xml = E.table_xml('', w, E.Builder(base, '').box_fill()).replace('height="6000"', 'height="1500"')
    top = frag(f'<hp:p id="0" paraPrIDRef="{pid}" styleIDRef="{look[1]}" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="{look[2]}">{xml}<hp:t/></hp:run></hp:p>')[0]
    next(top.iter(q('hp:subList'))).extend(ps)
    return top


# ---------------------------------------------------------------- 표·그림·상자 넣기
def put_objects(doc, tops, src, rules, width, box=None):
    D, warn = Decor(doc), []
    trules = E.text_rules({**rules, 'num': 'keep'})
    fill = E.Builder(doc, '').box_fill() if src.objs else None
    for p in tops:
        m = OBJ_LINE.fullmatch(E.text(p).strip())
        if not m:
            continue
        o, ch = src.objs[int(m[1])], base_char(doc, p)
        pid = edit_para(doc, p.get('paraPrIDRef'), flat=True, align='CENTER')
        left = edit_para(doc, p.get('paraPrIDRef'), flat=True, align='JUSTIFY')
        sid = p.get('styleIDRef')
        if o[0] == 'frame':
            n = make_box(doc, frag(''.join(D.para(s, left, sid, ch) for s in o[1])), box, (left, sid, ch), width)
            inner = [e for r in kids(n, 'run') for e in r]
        elif o[0] == 'table':
            inner = frag(table(doc, D, *o[1], round(width * .97), ch, (pid, sid), fill, warn))
        else:
            inner = frag(picture(doc, o[1], o[2], width, warn))
        for e in inner:
            for x in e.iter(q('hp:p')):
                E.fix_text(x, trules)
                E.fix_eq_space(x, rules)
        runs = kids(p, 'run')
        host = next(r for r in runs if kids(r, 't'))
        for r in runs:
            for t in kids(r, 't'):
                r.remove(t)
        host.extend(inner)
        if not kids(host, 't'):
            etree.SubElement(host, q('hp:t'))
        p.set('paraPrIDRef', pid)
    return warn


def share(need, width):
    """칸 너비 나누기. 넘치면 넓은 칸부터 줄인다."""
    w = list(need)
    if sum(w) < width * .8:
        w = [n * width * .8 / sum(w) for n in w]
    while sum(w) > width + 1:
        top = max(w)
        nxt = max([x for x in w if x < top - 1] or [0])
        k = [i for i, x in enumerate(w) if x > top - 1]
        cut = min((sum(w) - width) / len(k), top - nxt)
        for i in k:
            w[i] -= cut
    return [round(x) for x in w]


def table(doc, D, rows, al, width, ch, st, fill, warn, full=False):
    R, C = len(rows), len(rows[0])
    unit = lambda s: sum(2 if E.HAN.match(c) else 1.1 for c in s) * h / 2 * 1.08
    size = lambda s: max(sum(E.eqn.measure(v[1], h)[0] if v[0] == 'eq' else unit(v[1]) for v in inline(x)) for x in re.split(r'<br ?/?>', s))
    h = int(doc.char_prs()[ch].get('height'))
    need = [max([1000] + [size(r[c]) for r in rows if r[c] not in ('<', '^') and not (c + 1 < C and r[c + 1] == '<')]) + 900 for c in range(C)]
    ws = share(need, width)
    if full:
        ws = [w * width // sum(ws) for w in ws]
    if sum(need) > width:
        warn.append(f'표({rows[0][0][:12]} …)가 단보다 넓어 칸 안에서 줄이 바뀝니다. 수식이 잘리지 않았는지 보세요.')
    m, body = 'left="283" right="283" top="141" bottom="141"', ''
    for i, r in enumerate(rows):
        body += '<hp:tr>'
        for c, s in enumerate(r):
            if s in ('<', '^'):
                continue
            cs = 1
            while c + cs < C and r[c + cs] == '<':
                cs += 1
            rs = 1
            while i + rs < R and rows[i + rs][c] == '^':
                rs += 1
            pid = edit_para(doc, st[0], align=al[c])
            ps = ''.join(D.para(x.strip(), pid, st[1], ch) for x in re.split(r'<br ?/?>', s))
            body += (f'<hp:tc name="" header="0" hasMargin="0" protect="0" editable="0" dirty="0" borderFillIDRef="{fill}"><hp:subList id="" textDirection="HORIZONTAL" '
                     f'lineWrap="BREAK" vertAlign="CENTER" linkListIDRef="0" linkListNextIDRef="0" textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0">{ps}</hp:subList>'
                     f'<hp:cellAddr colAddr="{c}" rowAddr="{i}"/><hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/><hp:cellSz width="{sum(ws[c:c + cs])}" height="{round(h * 1.9) * rs}"/>'
                     f'<hp:cellMargin {m}/></hp:tc>')
        body += '</hp:tr>'
    return (f'<hp:tbl id="{E.rid()}" zOrder="0" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" pageBreak="CELL" '
            f'repeatHeader="1" rowCnt="{R}" colCnt="{C}" cellSpacing="0" borderFillIDRef="{fill}" noAdjust="0"><hp:sz width="{sum(ws)}" widthRelTo="ABSOLUTE" height="{round(h * 1.9) * R}" '
            f'heightRelTo="ABSOLUTE" protect="0"/>{E.POS}<hp:outMargin left="0" right="0" top="283" bottom="283"/><hp:inMargin {m}/>{body}</hp:tbl>')


def picture(doc, path, mm, width, warn):
    import io
    import zipfile

    from PIL import Image
    im = Image.open(path)
    ext = {'PNG': 'png', 'JPEG': 'jpg', 'BMP': 'bmp', 'GIF': 'gif'}.get(im.format)
    with open(path, 'rb') as f:
        raw = f.read()
    if not ext:
        b = io.BytesIO()
        im.convert('RGB').save(b, 'PNG')
        raw, ext = b.getvalue(), 'png'
    used = {i.filename for i, _ in doc.files}
    n = 1
    while any(f.startswith(f'BinData/image{n}.') for f in used):
        n += 1
    iid, name = f'image{n}', f'BinData/image{n}.{ext}'
    for k, (i, data) in enumerate(doc.files):
        if i.filename == 'Contents/content.hpf':
            t = etree.fromstring(data, E.PARSER)
            man = next(t.iter(q('opf:manifest')))
            etree.SubElement(man, q('opf:item'), {'id': iid, 'href': name, 'media-type': f"image/{'jpg' if ext == 'jpg' else ext}", 'isEmbeded': '1'})
            doc.files[k] = i, E.DECL + etree.tostring(t)
    info = zipfile.ZipInfo(name)
    info.compress_type = zipfile.ZIP_DEFLATED
    doc.files.append((info, raw))
    w = min(width, round(mm * MM))
    if w < round(mm * MM):
        warn.append(f'그림 {os.path.basename(path)}: 단 너비에 맞춰 {w / MM:.0f}mm로 줄였습니다.')
    h = round(w * im.height / im.width)
    pw, ph = im.width * 75, im.height * 75
    unit = lambda k: f'<hc:{k} e1="1" e2="0" e3="0" e4="0" e5="1" e6="0"/>'
    pts = ''.join(f'<hc:pt{i} x="{x}" y="{y}"/>' for i, (x, y) in enumerate(((0, 0), (w, 0), (w, h), (0, h))))
    return (f'<hp:pic id="{E.rid()}" zOrder="0" numberingType="PICTURE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" href="" groupLevel="0" '
            f'instid="{E.rid()}" reverse="0"><hp:offset x="0" y="0"/><hp:orgSz width="{w}" height="{h}"/><hp:curSz width="{w}" height="{h}"/><hp:flip horizontal="0" vertical="0"/>'
            f'<hp:rotationInfo angle="0" centerX="{w // 2}" centerY="{h // 2}" rotateimage="1"/><hp:renderingInfo>{unit("transMatrix")}{unit("scaMatrix")}{unit("rotMatrix")}</hp:renderingInfo>'
            f'<hp:imgRect>{pts}</hp:imgRect><hp:imgClip left="0" right="{pw}" top="0" bottom="{ph}"/><hp:inMargin left="0" right="0" top="0" bottom="0"/>'
            f'<hp:imgDim dimwidth="{pw}" dimheight="{ph}"/><hc:img binaryItemIDRef="{iid}" bright="0" contrast="0" effect="REAL_PIC" alpha="0"/><hp:effects/>'
            f'<hp:sz width="{w}" widthRelTo="ABSOLUTE" height="{h}" heightRelTo="ABSOLUTE" protect="0"/>{E.POS}<hp:outMargin left="0" right="0" top="0" bottom="0"/></hp:pic>')


# ---------------------------------------------------------------- 넣을 자리
def base_stems(base, roles):
    """[(문단, 번호)]. 자동 번호 양식이면 세어서 번호를 붙인다."""
    if not roles:
        return E.stems(base)
    pid = roles['stem'].get('paraPrIDRef')
    f = num_format(base, pid)
    if not f:
        return E.stems(base)
    return [(p, i + 1) for i, p in enumerate(x for x in base.top_paras() if num_format(base, x.get('paraPrIDRef')) == f and (E.text(x).strip() or not L.is_plain(x)))]


def group(tops, is_stem):
    """새 문단들을 문항별로 묶는다."""
    out = []
    for p in tops:
        if is_stem(p) or not out:
            out.append([])
        out[-1].append(p)
    return out


def keep_together(doc, qs):
    memo = {}
    for g in qs:
        for p in g[:-1]:
            i = p.get('paraPrIDRef')
            memo[i] = memo.get(i) or edit_para(doc, i, keep=True)
            p.set('paraPrIDRef', memo[i])


def spacer(doc, like, n):
    pid = edit_para(doc, like.get('paraPrIDRef'), flat=True)
    sid = attr(next(iter(doc.heads('style')), None), 'id', '0')
    c = base_char(doc, like)
    return [frag(f'<hp:p id="0" paraPrIDRef="{pid}" styleIDRef="{sid}" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="{c}"><hp:t/></hp:run></hp:p>')[0] for _ in range(n)]


def gap_of(base, stems):
    """문항 사이에 흔히 두는 빈 줄 수"""
    tops, n = base.top_paras(), Counter()
    for p, _ in stems[1:]:
        i, k = tops.index(p) - 1, 0
        while i >= 0 and L.is_plain(tops[i]) and not E.text(tops[i]).strip():
            i, k = i - 1, k + 1
        n[k] += 1
    return n.most_common(1)[0][0] if n else None


def place(base, qs, stems, after=None, replace=None, clear=False, gap=None):
    """문항들을 base에 넣는다. 돌려주는 값: 넣은 첫 문항의 차례(1부터)"""
    tops, nums = base.top_paras(), [n for _, n in stems]
    g = gap if gap is not None else gap_of(base, stems)
    g = 2 if g is None else g
    flat = []
    for i, x in enumerate(qs):
        flat += (spacer(base, x[-1], g) if i else []) + x
    if clear:
        first, sec = tops[0], tops[0].getparent()
        hold = [r for r in kids(first, 'run') if any(ln(x) in ('secPr', 'ctrl') for x in r)]
        for r in hold:
            for x in list(r):
                if ln(x) not in ('secPr', 'ctrl'):
                    r.remove(x)
        for p in tops:
            p.getparent().remove(p)
        for k, r in enumerate(hold):
            flat[0].insert(k, r)
        for k, p in enumerate(flat):
            sec.insert(k, p)
        for n, s in base.secs[1:]:
            if not kids(s, 'p'):
                raise Err('구역이 여러 개인 양식은 비우고 쓸 수 없습니다. --clear 없이 넣어 주세요.')
        return 1
    want = replace if replace is not None else after
    if want is not None and want not in nums:
        raise Err(f'넣을 파일에 {want}번 문항이 없습니다. 있는 번호: {nums}')
    if not stems:
        base.secs[-1][1].extend(spacer(base, flat[0], g) + flat)
        return 1
    k = nums.index(want) if want is not None else len(nums) - 1
    head = stems[k][0]
    sec, end = head.getparent(), head
    heads = {p for p, _ in stems}
    while (n := end.getnext()) is not None and ln(n) == 'p' and n not in heads and not re.match(r'\s*\[\d+\s*[~∼～-]\s*\d+\]', E.text(n)):
        end = n
    if replace is None:
        while end is not head and L.is_plain(end) and not E.text(end).strip():
            end = end.getprevious()
        i = sec.index(end) + 1
        sec[i:i] = spacer(base, flat[0], g) + flat
        return k + 2
    old = []
    p = head
    while True:
        old.append(p)
        if p is end:
            break
        p = p.getnext()
    while len(old) > 1 and L.is_plain(old[-1]) and not E.text(old[-1]).strip():
        old.pop()
    for r in [r for r in kids(head, 'run') if any(ln(x) in ('secPr', 'ctrl') for x in r)][::-1]:
        for x in list(r):
            if ln(x) not in ('secPr', 'ctrl'):
                r.remove(x)
        flat[0].insert(0, r)
    for b in ('pageBreak', 'columnBreak'):
        if head.get(b) == '1':
            flat[0].set(b, '1')
    i = sec.index(head)
    for p in old:
        sec.remove(p)
    sec[i:i] = flat
    return k + 1


def set_number(p, n):
    slots = [it.n for it in flow(p) if it.k == 't']
    m = re.search(r'\d+', ''.join(s.data for s in slots))
    if m:
        E.splice(slots, m.start(), m.end(), str(n))


def replace_text(doc, old, new, scope=None):
    n = 0
    for p in scope or doc.paras():
        segs, cur = [], []
        for it in flow(p):
            if it.k == 't':
                cur.append(it.n)
            else:
                segs.append(cur)
                cur = []
        for slots in segs + [cur]:
            t = ''.join(s.data for s in slots)
            for m in reversed(list(re.finditer(re.escape(old), t))):
                E.splice(slots, m.start(), m.end(), new)
                n += 1
    return n


def set_page(doc, pg):
    sec = doc.secs[0][1]
    g, c = next(sec.iter(q('hp:pagePr'))), next(sec.iter(q('hp:colPr')))
    g.set('width', str(pg['width']))
    g.set('height', str(pg['height']))
    for k, v in pg['margin'].items():
        kid(g, 'margin').set(k, str(v))
    c.set('colCount', str(pg['cols']))
    c.set('sameGap', str(pg['gap']))
    if pg.get('line') and pg['cols'] > 1:
        c.append(frag('<hp:colLine type="SOLID" width="0.12 mm" color="#000000"/>')[0])


# ---------------------------------------------------------------- 전체
def build(src, prof=None, base=None, roles=None, after=None, replace=None, clear=False, number=None, gap=None, keep=True, sets=()):
    """(문서, 새 문단들, 알림)"""
    notes = []
    for a, b in sets:
        if base is None:
            raise Err('--set 은 --into 와 함께 써 주세요.')
        n = replace_text(base, a, b)
        notes.append(f'"{a}" → "{b}": {n}곳' + ('  ← 찾지 못했습니다' if not n else ''))
    form = auto_roles(base, roles) if base is not None else None
    look = prof
    if base is not None:
        own = L.learn(base, 'base')
        own['num'] = num_look(base, E.stems(base))
        for k in ('unit', 'rel', 'eqBefore', 'eqAfter', 'comma', 'num', 'bogi'):  # 근거가 두세 곳뿐이면 배우지 않는다
            if sum(own['seen'].get(k, {}).values()) < 3:
                own['rules'][k] = 'keep'
        if own['roles'] or form or not prof:
            look = {**own, 'rules': prof['rules'] if prof else own['rules']}
    if look is None:
        look = L.default_profile()
        notes.append('서식을 정하지 않아 기본 모양으로 만듭니다.')
    R = dict(look['rules'])
    font = R['eqFont'] or 'HYhwpEQ'
    d = draft(src)
    if base is None and prof and prof.get('page'):
        set_page(d, prof['page'])
    width = E.col_width((base or d).secs[-1][1])
    if form:
        E.apply_rules(d, {**R, 'fonts': {}, 'sizes': {}, 'num': 'keep'})
        tops = by_form(base, transfer(d, base), form)
        is_stem = lambda p: p.get('paraPrIDRef') == form['stem'].get('paraPrIDRef')
        notes.append('양식의 본보기: ' + ', '.join(f'{k}="{L.all_text(p).strip()[:14]}"' for k, p in form.items()))
    else:
        notes += style_doc(d, look, width)
        tops = d.top_paras() if base is None else transfer(d, base)
        is_stem = lambda p: bool(E.STEM.match(E.text(p)))
    out = base if base is not None else d
    box = form.get('box') if form else None
    box = copy.deepcopy(box) if box is not None else None
    qs = group(tops, is_stem)
    if len(qs) != src.count:
        raise Err(f'원고는 {src.count}문항인데 {len(qs)}문항으로 나뉘었습니다. 문항 번호를 확인해 주세요.')
    if base is not None:
        stems = base_stems(base, form)
        order = place(base, qs, stems, after, replace, clear, gap)
        if not form:
            now, start = E.stems(base), number or (stems[0][1] if stems else 1)
            if stems or number:
                for i, (p, n) in enumerate(now):
                    if n != start + i:
                        set_number(p, start + i)
        elif number and number != 1:
            notes.append('자동 번호 양식이라 --number 는 쓰지 않았습니다. 번호는 한글이 매깁니다.')
        notes.append(f'{order}번째 자리부터 {len(qs)}문항을 넣었습니다.')
    else:
        g = 2 if gap is None else gap
        for x in qs[1:]:
            i = x[0].getparent().index(x[0])
            x[0].getparent()[i:i] = spacer(d, x[0], g)
        if number:
            for i, x in enumerate(qs):
                set_number(x[0], number + i)
    if not form and look.get('num'):
        for x in qs:
            mark_number(out, x[0], look['num'])
    notes += put_objects(out, tops, src, R, width, box)
    if keep:
        keep_together(out, qs)
    cps = out.char_prs()
    eqs = [e for p in tops for e in p.iter(q('hp:equation'))]
    for e in eqs:
        e.set('font', font)
        own = R['eqSize'] if str(R['eqSize']).isdigit() else attr(cps.get(e.getparent().get('charPrIDRef')), 'height', '1000')
        e.set('baseUnit', own)
        E.set_script(e, E.script(e))
        if (mm := E._num(R['eqMargin'])) is not None and mm >= 0:
            for k in ('left', 'right'):
                kid(e, 'outMargin').set(k, str(round(mm * MM)))
    out.dirty = True
    return out, tops, eqs, notes
