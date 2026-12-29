"""한글에서 만든 PDF 시험지를 읽어, 서식을 배울 수 있는 한글 문서로 되살린다.

글의 내용보다 서식(글꼴, 크기, 띄어쓰기, 보기 상자, 선택지 자리)을 되살리는 것이 목적이라 그림과 자료 표는 옮기지 않는다.
"""
import copy
import os
import re
from collections import Counter

import engine as E
from engine import CIRCLED, NS, STEM, kid, q

FACES = {  # PDF에 적힌 이름 → 한글의 글꼴 이름
    'hcrbatang': '함초롬바탕', 'hcrdotum': '함초롬돋움', 'haansoftbatang': '한컴바탕', 'haansoftdotum': '한컴돋움', 'batang': '바탕', 'batangche': '바탕체',
    'dotum': '돋움', 'dotumche': '돋움체', 'gulim': '굴림', 'gulimche': '굴림체', 'gungsuh': '궁서', 'malgungothic': '맑은 고딕', 'nanumgothic': '나눔고딕',
    'nanummyeongjo': '나눔명조', 'hyhwpeq': 'HYhwpEQ', 'hancomeqn': 'HancomEQN', 'hymyeongjoextra': 'HY견명조', 'hygothicextra': 'HY견고딕',
    'hysinmyeongjomedium': 'HY신명조', 'hygothicmedium': 'HY중고딕'}
ITEM = re.compile(r'\s*[ㄱ-ㅎ]\s*\.')
MARK = re.compile(rf'\s*(?:\d{{1,3}}\.\s*(?=\D)|[ㄱ-ㅎ]\s*\.|[{CIRCLED}◯○●∙•※▪■□]|\[|<\s*보)')
TITLE = re.compile(r'\s*[<〈\[]\s*보\s*기\s*[>〉\]]\s*')
MAX_PAGES = 60


def face_of(name):
    """(글꼴, 굵게)"""
    if '\\x' in name:  # 한글 이름이 바이트 그대로 적힌 PDF: b'*\xc7\xd1…'
        try:
            name = re.sub(r"^b?['\"]|['\"]$", '', name).encode('latin-1', 'ignore').decode('unicode_escape').encode('latin-1').decode('cp949')
        except (UnicodeDecodeError, UnicodeEncodeError):
            pass
    n = name.split('+')[-1]
    if n.startswith('*'):  # 한글에만 들어 있는 글꼴
        n = n[1:]
        E.HFT.add(n)
    bold = bool(re.search(r'bold', n, re.I))
    n = re.sub(r'[-, ]*(bold|regular|normal)(mt)?$', '', n, flags=re.I).strip()
    return FACES.get(re.sub(r'[^a-z0-9]', '', n.lower()), n), bold


class Ch:
    __slots__ = ('s', 'face', 'bold', 'size', 'x0', 'x1', 'y', 'eq', 'real')

    def __init__(self, c):
        self.s, (self.face, self.bold), self.size = c.get_text(), face_of(c.fontname), c.size
        self.x0, self.x1, self.y = c.x0, c.x1, c.matrix[5]
        self.eq = self.real = self.face in ('HYhwpEQ', 'HancomEQN')


class Line:
    def __init__(self, c, page):
        self.cs, self.y, self.page = [c], c.y, page

    @property
    def main(self):
        n = Counter()
        for c in self.cs:
            if not c.eq and c.s.strip():
                n[c.face, c.bold, c.size] += 1
        return n.most_common(1)[0][0] if n else None

    x0 = property(lambda self: min((c.x0 for c in self.cs if c.s.strip()), default=self.cs[0].x0))
    x1 = property(lambda self: max((c.x1 for c in self.cs if c.s.strip()), default=self.cs[0].x1))

    def toks(self):
        """[글 또는 (수식 크기, 수식 글꼴)]. 넓은 빈자리는 탭으로 적는다."""
        out, prev = [], None
        for c in self.cs:
            if prev is not None and not c.eq and not prev.eq and c.x0 - prev.x1 > 1.6 * c.size:
                out.append('\t')
            elif prev is not None and prev.s == '.' and c.s.strip() and c.x0 - prev.x1 > .25 * c.size and re.fullmatch(r'(?:\d{1,3}|[ㄱ-ㅎ])\.', ''.join(t for t in out if isinstance(t, str))) and len(out) < 5:
                out.append(' ')  # 번호와 발문 사이를 빈칸 글자 없이 띄운 시험지
            if c.eq:
                if prev is None or not prev.eq:
                    out.append((c.size, c.face) if c.real else (0, 'HYhwpEQ'))
                elif c.real and c.size > out[-1][0]:
                    out[-1] = (c.size, c.face)
            else:
                out.append(c.s)
            prev = c
        return out

    @property
    def text(self):
        return ''.join('\ufffc' if isinstance(t, tuple) else t for t in self.toks())


# ---------------------------------------------------------------- PDF 읽기
def _pages(path):
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTChar, LTContainer, LTLine, LTRect
    from pdfminer.pdfdocument import PDFPasswordIncorrect, PDFTextExtractionNotAllowed

    def walk(o):
        if isinstance(o, (LTChar, LTLine, LTRect)):
            yield o
        elif isinstance(o, LTContainer):
            for c in o:
                yield from walk(c)
    out = []
    try:
        for pg in extract_pages(path, laparams=None, maxpages=MAX_PAGES):
            chars, hs, vs = [], [], []
            for o in walk(pg):
                if isinstance(o, LTChar):
                    if o.size > 1 and o.matrix[1] == 0:  # 돌려 놓은 글자는 뺀다
                        chars.append(Ch(o))
                elif isinstance(o, LTLine):
                    if abs(o.x1 - o.x0) < 1:
                        vs.append((o.x0, o.y0, o.y1))
                    elif abs(o.y1 - o.y0) < 1:
                        hs.append((o.y0, o.x0, o.x1))
                elif o.stroke:
                    vs += [(o.x0, o.y0, o.y1), (o.x1, o.y0, o.y1)]
                    hs += [(o.y0, o.x0, o.x1), (o.y1, o.x0, o.x1)]
            out.append((pg.width, chars, hs, vs))
    except (PDFPasswordIncorrect, PDFTextExtractionNotAllowed):
        raise E.DocError('암호가 걸린 PDF는 읽을 수 없습니다.')
    except OSError:
        raise E.DocError('파일을 열 수 없습니다.')
    except Exception as e:
        raise E.DocError(f'PDF를 읽지 못했습니다. 파일이 손상되었을 수 있습니다. ({type(e).__name__})')
    n = sum(len(c) for _, c, _, _ in out)
    if n < 100:
        raise E.DocError('이 PDF에는 글자 정보가 없습니다. 스캔하거나 사진으로 만든 PDF는 쓸 수 없고, 한글에서 PDF로 저장한 파일이어야 합니다.')
    if sum(c.s.startswith('(cid:') for _, cs, _, _ in out for c in cs) > n * .3:
        raise E.DocError('이 PDF는 글자를 읽을 수 없게 저장되어 있습니다. 한글에서 PDF로 다시 저장해 주세요.')
    return out


def find_scale(sizes):
    """인쇄할 때 줄인 비율. 글자 크기가 가장 잘 정수(가끔 0.5pt)로 떨어지는 용지 비율을 고른다."""
    def miss(s):
        off = lambda x: min(abs(x - round(x)), .12 + abs(x * 2 - round(x * 2)) / 2)
        return sum(n * off(v / s) for v, n in sizes.items()) / sum(sizes.values())
    best = min((1, .8165, .7071, 1.2247, 1.4142, .8660), key=lambda s: miss(s) + (0 if s == 1 else .02))
    return best if miss(best) < .1 else 1


def _lines(chars, page, width):
    main = Counter(c.face for c in chars if not c.eq).most_common(1)
    main = main[0][0] if main else ''
    for a, b in list(zip(chars, chars[1:])) + list(zip(chars[::-1], chars[::-1][1:])):  # 수식 속 한글은 다른 글꼴로 붙어 나온다
        if a.eq and not b.eq and b.face != main and re.match('[가-힣ㄱ-ㅎ]', b.s) and abs(a.y - b.y) < 1.5 * b.size and -b.size < max(b.x0 - a.x1, a.x0 - b.x1) < b.size:
            b.eq = True
    frags = []  # 이어서 그려진 글자 토막
    for c in chars:
        l = frags[-1] if frags else None
        p = l.cs[-1] if l else None
        if p and p.x1 < width / 2 and c.x0 > width / 2 - 2 and c.s.isdigit() and c.x0 - p.x1 > c.size:
            p = None  # 옆 단의 문항 번호
        if p and p.eq == c.eq and -c.size < c.x0 - p.x1 < 3 * c.size and (abs(c.y - l.y) < .25 * c.size or c.size < .8 * p.size and abs(c.y - l.y) < .6 * p.size
                                                                       or c.eq and abs(c.y - l.y) < 1.8 * c.size):
            l.cs.append(c)
        else:
            frags.append(Line(c, page))
    frags = [f for f in frags if any(c.s.strip() for c in f.cs)]
    for f in frags:
        f.col = f.x0 > width / 2 - 2
    rows = []  # 같은 단, 같은 높이의 토막을 한 줄로
    for f in sorted((f for f in frags if not f.cs[0].eq), key=lambda f: (f.col, -f.y)):
        r = rows[-1] if rows else None
        if r and r.col == f.col and abs(r.y - f.y) < .3 * f.cs[0].size:
            r.cs += f.cs
        else:
            rows.append(f)
    for f in (f for f in frags if f.cs[0].eq):  # 수식은 빈자리가 맞는 가장 가까운 줄에 넣는다
        lo, hi = min(c.y for c in f.cs), max(c.y for c in f.cs)
        size, fit = max(c.size for c in f.cs), []
        for r in rows:
            d = max(lo - r.y, r.y - hi, 0)
            if r.col == f.col and d < .9 * size and not any(c.s.strip() and not c.eq and min(c.x1, f.x1) - max(c.x0, f.x0) > .4 * c.size for c in r.cs) \
                    and any(-size < max(c.x0 - f.x1, f.x0 - c.x1) < 1.5 * size for c in r.cs):
                fit.append((d + abs((lo + hi) / 2 - r.y) / 10, id(r), r))
        if fit:
            min(fit)[2].cs.extend(f.cs)
    for r in rows:
        r.cs.sort(key=lambda c: c.x0)
        while r.cs and not r.cs[0].s.strip():
            r.cs.pop(0)
    return rows


def _body(page):
    """머리말과 꼬리말을 뺀 본문의 (아래, 위) 높이. 쪽 너비에 가까운 가로선이 경계다."""
    w, chars, hs, _ = page
    wide = [y for y, a, b in hs if b - a > .75 * w]
    ys = [c.y for c in chars]
    mid = (max(ys) + min(ys)) / 2 if ys else 0
    return max([y for y in wide if y < mid], default=-1e9), min([y for y in wide if y > mid], default=1e9)


# ---------------------------------------------------------------- 문단으로 묶기
class Para:
    def __init__(self, l, left):
        self.ls, self.left = [l], left

    text = property(lambda self: ''.join(l.text for l in self.ls))

    def toks(self):
        return [t for l in self.ls for t in l.toks()]

    def style(self):
        n = Counter()
        for l in self.ls:
            for c in l.cs:
                if not c.eq and c.s.strip():
                    n[c.face, c.bold, c.size] += 1
        return n.most_common(1)[0][0] if n else None


def _paras(pages):
    lines = []
    for i, (w, chars, _, _) in enumerate(pages):
        lo, hi = _body(pages[i])
        lines += _lines([c for c in chars if lo < c.y < hi], i, w)
    seen = Counter((re.sub(r'\d+', '#', l.text.strip()), round(l.y)) for l in lines)
    lines = [l for l in lines if len(pages) < 3 or '①' in l.text or seen[re.sub(r'\d+', '#', l.text.strip()), round(l.y)] < max(3, len(pages) * .5)]  # 머리말·꼬리말
    edge = {}
    for col in (False, True):  # 단의 왼쪽 끝은 문항 번호 자리, 오른쪽 끝은 긴 줄의 끝
        L = Counter(round(l.x0) for l in lines if l.col == col and STEM.match(l.text))
        r = sorted(l.x1 for l in lines if l.col == col)
        if L and r:
            edge[col] = L.most_common(1)[0][0], r[int(len(r) * .97)]
    out = []
    for l in lines:
        p = out[-1] if out else None
        left, right = edge.get(l.col, (l.x0, l.x1))
        if p and l.main:
            a, size = p.ls[-1], l.main[2]
            if (a.page, a.col) == (l.page, l.col) and not MARK.match(l.text) and 0 < a.y - l.y < 2.3 * size and a.x1 > right - 5 * size and '\t' not in a.text \
                    and a.main and abs(a.main[2] - size) < .3 and l.x0 < a.x0 + 3 * size and a.x0 < left + 3 * size:
                p.ls.append(l)
                continue
        if l.main:
            out.append(Para(l, left))
    return out, edge


# ---------------------------------------------------------------- 한글 문서로 되살리기
class Maker:
    def __init__(self, pages, title):
        sizes = Counter()
        for _, cs, _, _ in pages:
            for c in cs:
                if not c.eq and c.s.strip():
                    sizes[round(c.size, 2)] += 1
        self.k = find_scale(sizes)
        self.pages, self.doc = pages, E.blank(title)
        self.B, self.memo = E.Builder(self.doc, 'HYhwpEQ'), {}

    def pt(self, v):
        return round(v / self.k * 2) / 2

    def hu(self, v, step=1):
        return round(v / self.k * 100 / step) * step

    def char(self, face, bold, height):
        key = face, bold, height
        if key not in self.memo:
            c = copy.deepcopy(self.doc.heads('charPr')[0])
            c.set('height', str(height))
            ref = kid(c, 'fontRef')
            for ff in self.doc.heads('fontface'):
                ref.set(ff.get('lang').lower(), E.ensure_face(ff, face))
            if bold:
                c.insert(c.index(kid(c, 'offset')) + 1, E.etree.Element(q('hh:bold')))
            self.memo[key] = E.Builder.intern(self.doc.heads('charProperties')[0], 'charPr', c)
        return self.memo[key]

    def para(self, align='JUSTIFY', left=0, hang=0, line=160, tabs=()):
        key = align, left, hang, line, tuple(tabs)
        if key not in self.memo:
            p = copy.deepcopy(self.doc.heads('paraPr')[0])
            kid(p, 'align').set('horizontal', align)
            for x in (kid(p, 'margin'), kid(p, 'lineSpacing')):
                p.remove(x)

            def body(m):
                v = {'intent': -hang, 'left': left}
                return ('<hh:margin>' + ''.join(f'<hc:{n} value="{v.get(n, 0) * m}" unit="HWPUNIT"/>' for n in ('intent', 'left', 'right', 'prev', 'next'))
                        + f'</hh:margin><hh:lineSpacing type="PERCENT" value="{line}" unit="HWPUNIT"/>')
            case = NS['hp10'].replace('paragraph', 'HwpUnitChar')
            p.insert(p.index(kid(p, 'border')), E.frag(f'<hp:switch><hp:case hp:required-namespace="{case}">{body(1)}</hp:case><hp:default>{body(2)}</hp:default></hp:switch>')[0])
            if tabs:
                item = lambda v, u: f'<hh:tabItem pos="{v}" type="LEFT" leader="NONE"{u}/>'
                t = E.frag('<hh:tabPr id="0" autoTabLeft="0" autoTabRight="0">' + ''.join(
                    f'<hp:switch><hp:case hp:required-namespace="{case}">{item(v, " unit=" + chr(34) + "HWPUNIT" + chr(34))}</hp:case><hp:default>{item(v * 2, "")}</hp:default></hp:switch>'
                    for v in tabs) + '</hh:tabPr>')[0]
                p.set('tabPrIDRef', E.Builder.intern(self.doc.heads('tabProperties')[0], 'tabPr', t))
            self.memo[key] = E.Builder.intern(self.doc.heads('paraProperties')[0], 'paraPr', p)
        return self.memo[key]

    def border(self, *on):
        key = ('border',) + on
        if key not in self.memo:
            b = E.frag(E.border_fill(0, 'NONE'))[0]
            for s in on:
                kid(b, s + 'Border').set('type', 'SOLID')
            self.memo[key] = E.Builder.intern(self.doc.heads('borderFills')[0], 'borderFill', b)
        return self.memo[key]

    def xml(self, toks, para, char):
        o, buf = '', ''
        toks = list(toks)
        while toks and isinstance(toks[-1], str) and not toks[-1].strip():
            toks.pop()

        def flush():
            nonlocal o, buf
            for i, s in enumerate(buf.split('\t')):
                o += ('<hp:t><hp:tab width="4000" leader="0" type="1"/></hp:t>' if i else '') + (f'<hp:t>{E.escape(s)}</hp:t>' if s else '')
            buf = ''
        for t in toks:
            if isinstance(t, tuple):
                flush()
                e = E.frag(E.eq_xml('x', round(self.pt(t[0]) * 100) or 1000, t[1]))[0]
                if self.pt(t[0]) * 100 < .8 * self.height(char):  # 첨자만 수식인 곳. 수식 크기의 근거가 되지 않는다
                    del e.attrib['baseUnit']
                e.remove(kid(e, 'outMargin'))  # PDF에서는 여백을 알 수 없으므로 근거로 세지 않게 뺀다
                E.etree.cleanup_namespaces(e)
                o += E.etree.tostring(e, encoding='unicode')
            else:
                buf += re.sub(r'[\x00-\x08\x0b-\x1f\ue000-\uf8ff]', '', t)
        flush()
        return self.B.wrap(o or '<hp:t/>', (para, '0', char))

    def height(self, char):
        return int(self.doc.char_prs()[char].get('height'))

    def of(self, p):
        f, b, s = p.style()
        return self.char(f, b, round(self.pt(s) * 100))


def _spacing(paras, k):
    """이어진 줄 사이의 간격(글자 크기에 대한 %)"""
    n = Counter()
    for p in paras:
        for a, b in zip(p.ls, p.ls[1:]):
            if not any(c.eq for c in a.cs + b.cs):
                n[round((a.y - b.y) / b.main[2] * 20) * 5] += 1
    return n.most_common(1)[0][0] if n else 160


def _frame(page, x, y):
    """(x, y)를 둘러싼 가장 작은 상자 (왼쪽, 오른쪽, 아래, 위, 위쪽 선의 빈틈)"""
    _, _, hs, vs = page
    best = None
    for l in vs:
        for r in vs:
            if l[0] < x < r[0] and l[1] - 2 < y < l[2] + 2 and abs(l[1] - r[1]) < 2 and abs(l[2] - r[2]) < 2 and (not best or r[0] - l[0] < best[1] - best[0]):
                best = l[0], r[0], l[1], l[2]
    if not best:
        return None
    a, b, lo, hi = best
    top = sorted((max(s, a), min(e, b)) for t, s, e in hs if abs(t - hi) < 2 and e > a + 1 and s < b - 1)
    gap, at = None, a
    for s, e in top + [(b, b)]:
        if s - at > 5:
            gap = at, s
        at = max(at, e)
    return best + (gap,) if top else None


def _hang(m, paras):
    """둘째 줄부터 들어가는 너비. 가장 흔한 값"""
    n = Counter(max(0, m.hu(l.x0 - p.ls[0].x0, 50)) for p in paras for l in p.ls[1:2] if l.cs[0].size > .8 * p.style()[2])
    return n.most_common(1)[0][0] if n else 0


def _box(m, title, items, frame):
    """보기 상자를 표로 만든다. 제목이 위쪽 선에 걸쳐 있으면 그 모양까지 만든다."""
    a, b, lo, hi, gap = frame
    w, first = m.hu(b - a, 10), items[0]
    size = first.style()[2]
    pad = max(0, m.hu(first.ls[0].x0 - a, 10))
    hang = m.item_hang
    ys = [p.ls[0].y for p in items]
    step = [round((u - v) / size * 20) * 5 for p, u, v in zip(items, ys, ys[1:]) if len(p.ls) == 1 and not any(c.eq for c in p.ls[0].cs)]
    line = Counter(step).most_common(1)[0][0] if step else 160
    para = m.para(hang=hang, line=min(300, max(100, line)))
    body = ''.join(m.xml(p.toks(), para, m.of(p)) for p in items)
    over = title and gap and gap[0] - 2 < title.ls[0].x0 and title.ls[0].x1 < gap[1] + 2
    head = m.xml(list(title.text.strip()), m.para('CENTER', line=100), m.of(title)) if title else ''
    dot = m.xml([], m.para(line=100), m.char('함초롬바탕', False, 100))

    def cell(inner, x, y, cs, rs, cw, ch, bf, mg=(0, 0, 0, 0)):
        g = f'left="{mg[0]}" right="{mg[1]}" top="{mg[2]}" bottom="{mg[3]}"'
        return (f'<hp:tc name="" header="0" hasMargin="1" protect="0" editable="0" dirty="0" borderFillIDRef="{bf}"><hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" '
                f'vertAlign="CENTER" linkListIDRef="0" linkListNextIDRef="0" textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0">{inner}</hp:subList>'
                f'<hp:cellAddr colAddr="{x}" rowAddr="{y}"/><hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/><hp:cellSz width="{cw}" height="{ch}"/><hp:cellMargin {g}/></hp:tc>')
    t = round(m.pt(title.style()[2]) * 100) if title else 0
    clamp = lambda v: min(2500, max(0, round(v / 10) * 10))
    top = m.hu(hi - first.ls[0].y) - .85 * m.hu(size) - (t // 2 if over else t * line / 100 if title else 0)  # 글자 위쪽 85%, 아래쪽 15%
    mg = (pad, min(pad, 283), clamp(top), clamp(m.hu(items[-1].ls[-1].y - lo) - .15 * m.hu(size)))
    if over:
        g0, g1 = m.hu(gap[0] - a, 10), m.hu(gap[1] - gap[0], 10)
        more = max(0, round(sum(1 if E.HAN.match(c) else .65 for c in title.text.strip()) * t * 1.1) - g1)  # 글꼴이 달라도 제목이 한 줄에 들어가게
        g0, g1 = max(300, g0 - more // 2), g1 + more
        h, rest = t // 2, 1000  # 높이는 한글이 내용에 맞게 늘린다
        none = m.border()
        rows = [cell(dot, 0, 0, 1, 1, g0, h, none) + cell(head, 1, 0, 1, 2, g1, 2 * h, none) + cell(dot, 2, 0, 1, 1, w - g0 - g1, h, none),
                cell(dot, 0, 1, 1, 1, g0, h, m.border('left', 'top')) + cell(dot, 2, 1, 1, 1, w - g0 - g1, h, m.border('right', 'top')),
                cell(body, 0, 2, 3, 1, w, rest, m.border('left', 'right', 'bottom'), mg)]
        cols, height = 3, 2 * h + rest
    else:
        rows, cols, height = [cell(head + body, 0, 0, 1, 1, w, 1000, m.border('left', 'right', 'top', 'bottom'), mg)], 1, 1000
    return (f'<hp:tbl id="{E.rid()}" zOrder="0" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" pageBreak="CELL" '
            f'repeatHeader="0" rowCnt="{len(rows)}" colCnt="{cols}" cellSpacing="0" borderFillIDRef="{m.border()}" noAdjust="0"><hp:sz width="{w}" widthRelTo="ABSOLUTE" '
            f'height="{height}" heightRelTo="ABSOLUTE" protect="0"/>{E.POS}<hp:outMargin left="0" right="0" top="141" bottom="141"/><hp:inMargin left="0" right="0" top="0" bottom="0"/>'
            + ''.join(f'<hp:tr>{r}</hp:tr>' for r in rows) + '</hp:tbl>')


def _choices(m, ps, left):
    """선택지 줄들 → 문단들. 같은 줄의 다음 선택지는 탭으로 자리를 맞춘다."""
    marks = [[c.x0 for c in l.cs if c.s in CIRCLED] for p in ps for l in p.ls]
    first = marks[0]
    off = max(0, m.hu(first[0] - left, 100))
    if max(map(len, marks)) == 1:
        para = m.para(left=off, hang=m.choice_hang, line=m.line)
        return ''.join(m.xml(_circle_gap(p.toks()), para, m.of(p)) for p in ps)
    row = next(l for p in ps for l in p.ls if len([c for c in l.cs if c.s in CIRCLED]) == len(first))
    cs = [c for c in row.cs if c.s.strip()]
    after = [b.x0 for a, b in zip(cs, cs[1:]) if a.s in CIRCLED and b.s not in CIRCLED]  # 번호 다음 글의 자리
    wide = len(after) == len(first) and min(b - a for a, b in zip(first, after)) > 1.9 * ps[0].style()[2]
    stops = sorted(first[1:] + (after if wide else []))
    para = m.para(left=off, line=m.line, tabs=[m.hu(x - left, 100) for x in stops])
    out = ''
    for p in ps:
        for l in p.ls:
            t = []
            for x in l.toks():
                if x == '\t':
                    x = ' '
                if isinstance(x, str) and x in CIRCLED:
                    while t and isinstance(t[-1], str) and not t[-1].strip():
                        t.pop()
                    t += ['\t'] if t else []
                t.append(x)
            out += m.xml(_circle_gap(t, '\t' if wide else ' '), para, m.of(p))
    return out


def _circle_gap(toks, gap=' '):
    """번호와 글 사이의 띄어쓰기를 하나로 맞춘다."""
    out, after = [], False
    for t in toks:
        if after and isinstance(t, str) and not t.strip():
            continue
        if after:
            out.append(gap)
        out.append(t)
        after = isinstance(t, str) and t in CIRCLED
    return out


def read(path):
    """PDF 시험지 → 한글 문서(E.Doc)"""
    pages = _pages(path)
    name = os.path.splitext(os.path.basename(path))[0]
    paras, edge = _paras(pages)
    start = next((i for i, p in enumerate(paras) if STEM.match(p.text) and re.match(r'\s*1\.', p.text)), None)
    if start is None:
        start = next((i for i, p in enumerate(paras) if STEM.match(p.text)), 0)
    paras = paras[start:]
    m = Maker(pages, name)
    m.line = min(300, max(100, _spacing(paras, m.k)))
    groups = {'stem': [], 'item': [], 'choice': [], 'text': []}
    for p in paras:
        groups['stem' if STEM.match(p.text) else 'item' if ITEM.match(p.text) else 'choice' if p.text.lstrip()[:1] in tuple(CIRCLED) else 'text'].append(p)
    m.stem_hang, m.item_hang, m.choice_hang, m.text_hang = (_hang(m, groups[k]) for k in ('stem', 'item', 'choice', 'text'))
    out, i = [], 0
    last = int(STEM.match(paras[0].text)[1]) - 1 if paras and STEM.match(paras[0].text) else 0
    while i < len(paras):
        p, t = paras[i], paras[i].text
        if (n := STEM.match(t)) and not last < int(n[1]) <= last + 5:
            n = None  # 자료 속의 '1.' 같은 글은 문항 번호가 아니다
        if n:
            last = int(n[1])
        ttl = p if TITLE.fullmatch(t) else None
        j = i + bool(ttl)
        if j < len(paras) and ITEM.match(paras[j].text):
            items, k = [], j
            f = _frame(pages[paras[j].ls[0].page], paras[j].ls[0].x0, paras[j].ls[0].y)
            while k < len(paras) and '①' not in (s := paras[k].text) and not STEM.match(s) and k - j < 12:
                l = paras[k].ls[0]
                if f and not (l.page == paras[j].ls[0].page and f[0] < l.x0 < f[1] and f[2] - 2 < l.y < f[3] + 2) or not f and not ITEM.match(s):
                    break
                if ITEM.match(s):
                    items.append(paras[k])
                elif items:
                    items[-1].ls += paras[k].ls
                k += 1
            if f and len(items) > 1:
                out.append(m.B.wrap(_box(m, ttl, items, f) + '<hp:t/>', (m.para(line=m.line), '0', m.of(items[0]))))
            else:
                out += [m.xml(x.toks(), m.para(line=m.line), m.of(x)) for x in ([ttl] if ttl else []) + items]
            i = max(k, i + 1)
            continue
        if t.lstrip().startswith('①'):
            k, s = i, ''
            while k < len(paras) and '⑤' not in s and k - i < 12:
                s += paras[k].text
                k += 1
            if '⑤' in s:
                ps = []
                for x in paras[i:k]:
                    if ps and not re.match(rf'\s*[{CIRCLED}]', x.text):
                        ps[-1].ls += x.ls
                    else:
                        ps.append(x)
                out.append(_choices(m, ps, p.left))
                i = k
                continue
        left = p.left
        hang = m.stem_hang if n else m.text_hang if len(p.ls) == 1 else _hang(m, [p])
        toks = p.toks()
        if not n and STEM.match(t):
            toks = ['\u200b'] + toks  # 문항으로 세지 않게 한다
        out.append(m.xml(toks, m.para(left=max(0, m.hu(p.ls[0].x0 - left, 100)), hang=hang, line=m.line), m.of(p)))
        i += 1
    first, empty = m.doc.top_paras()[:2]
    empty.getparent().remove(empty)
    first.getparent().extend(E.frag(''.join(out)))
    m.doc.name, m.doc.dirty = name + '.hwpx', True
    m.doc.pdf_scale = m.k
    return m.doc
