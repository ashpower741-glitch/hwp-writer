"""HWPX 문서를 읽고 고치는 엔진. 화면과 무관하다."""
import copy
import io
import os
import random
import re
import shutil
import tempfile
import zipfile
from xml.sax.saxutils import escape

from lxml import etree

import eqn

NS = {'ha': 'http://www.hancom.co.kr/hwpml/2011/app', 'hp': 'http://www.hancom.co.kr/hwpml/2011/paragraph',
      'hp10': 'http://www.hancom.co.kr/hwpml/2016/paragraph', 'hs': 'http://www.hancom.co.kr/hwpml/2011/section',
      'hc': 'http://www.hancom.co.kr/hwpml/2011/core', 'hh': 'http://www.hancom.co.kr/hwpml/2011/head',
      'hpf': 'http://www.hancom.co.kr/schema/2011/hpf', 'opf': 'http://www.idpf.org/2007/opf/',
      'dc': 'http://purl.org/dc/elements/1.1/', 'config': 'urn:oasis:names:tc:opendocument:xmlns:config:1.0'}
NSD = ' '.join(f'xmlns:{k}="{v}"' for k, v in NS.items())
DECL = b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
CIRCLED = '①②③④⑤'
STEM = re.compile(r'^\s*(\d{1,3})\.(?:\s+(?=\S)|(?=[^\s\d]))')  # '1. 25℃에서'도 문항이다
OBJ = '\ufffc'


class DocError(Exception):
    pass


def q(name):
    p, n = name.split(':')
    return f'{{{NS[p]}}}{n}'


def ln(e):
    return e.tag.rsplit('}', 1)[-1] if isinstance(e.tag, str) else ''


def kids(e, *names):
    return [c for c in e if ln(c) in names] if e is not None else []


def kid(e, name):
    return next((c for c in e if ln(c) == name), None) if e is not None else None


def frag(xml):
    r = etree.fromstring(f'<r {NSD}>{xml}</r>', PARSER)
    out = list(r)
    for e in out:
        r.remove(e)
    return out


def attr(e, k, d=None):
    return e.get(k, d) if e is not None else d


# ---------------------------------------------------------------- 한글(.hwp) 변환
def start_hangul(limit=180):
    """보이지 않는 한글을 새로 띄운다. (한글, 끝낼 때 부를 함수)
    안내창은 확인, 저장할지 묻는 창은 아니요로 저절로 넘긴다. limit초 넘게 멈추면 여기서 띄운 한글만 닫는다."""
    import threading

    import win32api
    import win32com.client
    import win32process
    h = win32com.client.DispatchEx('HWPFrame.HwpObject')
    timer = None
    try:
        h.SetMessageBoxMode(0x222411)
        pid = win32process.GetWindowThreadProcessId(h.XHwpWindows.Item(0).WindowHandle)[1]

        def kill():
            try:
                p = win32api.OpenProcess(1, False, pid)
                win32api.TerminateProcess(p, 1)
                win32api.CloseHandle(p)
            except Exception:
                pass
        timer = threading.Timer(limit, kill)
        timer.daemon = True
        timer.start()
    except Exception:
        pass
    return h, timer.cancel if timer else lambda: None


def hangul_convert(src, dst, fmt):
    """설치된 한글로 src를 fmt(HWP/HWPX)로 바꿔 dst에 저장한다. 원본은 임시 폴더에 복사해서 다룬다."""
    import pythoncom
    pythoncom.CoInitialize()
    tmp = tempfile.mkdtemp(prefix='munje_')
    hwp, stop = None, lambda: None
    try:
        ext = os.path.splitext(src)[1].lower()
        a, b = os.path.join(tmp, 'in' + ext), os.path.join(tmp, 'out.' + fmt.lower())
        shutil.copyfile(src, a)
        try:
            hwp, stop = start_hangul()
        except pythoncom.com_error:
            raise DocError('.hwp 파일을 다루려면 이 PC에 한글이 설치되어 있어야 합니다.')
        if not hwp.Open(a, ext[1:].upper(), 'forceopen:true'):
            raise DocError('한글이 이 파일을 열지 못했습니다. 암호가 걸렸거나 손상된 파일일 수 있습니다.')
        if not hwp.SaveAs(b, fmt, '') or not os.path.exists(b):
            raise DocError('한글이 파일을 변환하지 못했습니다.')
        hwp.Clear(1)
        hwp.Quit()
        hwp = None
        shutil.copyfile(b, dst)
    except pythoncom.com_error as e:
        raise DocError(f'한글과 통신이 끊겼습니다. 한글이 안내창을 띄운 채 멈췄거나 파일이 너무 클 수 있습니다. 그 파일을 한글에서 직접 열어 안내창이 뜨는지 보고 다시 해 주세요.\n({e.strerror})')
    finally:
        if hwp is not None:
            try:
                hwp.Clear(1)
                hwp.Quit()
            except Exception:
                pass
            hwp = None
        stop()
        shutil.rmtree(tmp, ignore_errors=True)
        pythoncom.CoUninitialize()


# ---------------------------------------------------------------- 문서
class Slot:
    """이어 붙일 수 있는 글자 한 토막 (요소의 text 또는 tail)"""
    __slots__ = ('e', 'k')

    def __init__(self, e, k):
        self.e, self.k = e, k

    @property
    def data(self):
        return getattr(self.e, self.k) or ''

    @data.setter
    def data(self, v):
        setattr(self.e, self.k, v)


class Item:
    __slots__ = ('k', 'n', 'run')

    def __init__(self, k, n, run):
        self.k, self.n, self.run = k, n, run


class Doc:
    def __init__(self, name, files, head, secs):
        self.name, self.files, self.head, self.secs = name, files, head, secs  # secs: [(파일명, 루트)]
        self.dirty = False
        self.images = {}

    @classmethod
    def from_bytes(cls, data, name):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise DocError('HWPX 형식이 아닙니다.')
        files = [(i, z.read(i)) for i in z.infolist()]
        get = {i.filename: d for i, d in files}
        if b'encryption-data' in get.get('META-INF/manifest.xml', b''):
            raise DocError('암호가 걸린 문서입니다. 한글에서 암호를 풀고 저장한 뒤 열어 주세요.')
        names = sorted((n for n in get if re.fullmatch(r'Contents/section\d+\.xml', n, re.I)), key=lambda n: int(re.search(r'\d+', n)[0]))
        if 'Contents/header.xml' not in get or not names:
            raise DocError('한글 문서가 아닙니다.')
        try:
            d = cls(name, files, etree.fromstring(get['Contents/header.xml'], PARSER), [(n, etree.fromstring(get[n], PARSER)) for n in names])
            if 'Contents/content.hpf' in get:
                for it in etree.fromstring(get['Contents/content.hpf'], PARSER).iter(q('opf:item')):
                    href = it.get('href', '')
                    raw = get.get(href, get.get('Contents/' + href))
                    if raw and it.get('media-type', '').startswith('image/'):
                        d.images[it.get('id')] = raw
        except etree.XMLSyntaxError:
            raise DocError('문서 내용을 읽을 수 없습니다.')
        return d

    @classmethod
    def open(cls, path):
        name = os.path.basename(path)
        with open(path, 'rb') as f:
            data = f.read()
        if data[:2] == b'PK':
            return cls.from_bytes(data, name)
        fd, tmp = tempfile.mkstemp(suffix='.hwpx')
        os.close(fd)
        try:
            hangul_convert(path, tmp, 'HWPX')
            with open(tmp, 'rb') as f:
                return cls.from_bytes(f.read(), name)
        finally:
            os.unlink(tmp)

    def to_bytes(self):
        rep = {}
        if self.dirty:
            rep['Contents/header.xml'] = self.head
            for n, s in self.secs:
                s = copy.deepcopy(s)
                for x in list(s.iter(q('hp:linesegarray'))):  # 줄 배치 캐시는 한글이 열 때 다시 계산한다
                    x.getparent().remove(x)
                rep[n] = s
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
            for info, data in self.files:
                if info.filename in rep:
                    data = DECL + etree.tostring(rep[info.filename], encoding='UTF-8', xml_declaration=False)
                i = zipfile.ZipInfo(info.filename, info.date_time)
                i.compress_type = info.compress_type
                z.writestr(i, data)
        return out.getvalue()

    def save(self, path):
        data = self.to_bytes()
        if path.lower().endswith('.hwp'):
            fd, tmp = tempfile.mkstemp(suffix='.hwpx')
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
            try:
                hangul_convert(tmp, path, 'HWP')
            finally:
                os.unlink(tmp)
        else:
            with open(path, 'wb') as f:
                f.write(data)

    def snapshot(self):
        return copy.deepcopy(self.head), [(n, copy.deepcopy(s)) for n, s in self.secs]

    def restore(self, snap):
        self.head, self.secs = snap

    def clone(self):
        d = Doc(self.name, self.files, *self.snapshot())
        return d

    def paras(self):
        return [p for _, s in self.secs for p in s.iter(q('hp:p'))]

    def top_paras(self):
        return [p for _, s in self.secs for p in kids(s, 'p')]

    def heads(self, name):
        return list(self.head.iter(q('hh:' + name)))

    def char_prs(self):
        return {c.get('id'): c for c in self.heads('charPr')}


def flow(p):
    """문단의 흐름. t=글자, eq=글자처럼 놓인 수식, x=탭·표·그림 등"""
    out = []
    for r in kids(p, 'run'):
        for c in r:
            n = ln(c)
            if n == 't':
                out.append(Item('t', Slot(c, 'text'), r))
                for g in c:
                    if not re.match('markpen|titleMark|insert|delete', ln(g)):
                        out.append(Item('x', g, r))
                    out.append(Item('t', Slot(g, 'tail'), r))
            elif n == 'equation':
                out.append(Item('x' if attr(kid(c, 'pos'), 'treatAsChar') == '0' else 'eq', c, r))
            elif n == 'ctrl' and all(ln(x) == 'colPr' for x in c):
                continue
            elif n not in ('secPr', 'linesegarray', ''):
                out.append(Item('x', c, r))
    return out


def script(e):
    s = kid(e, 'script')
    return (s.text or '') if s is not None else ''


def text(p, for_edit=False):
    o = []
    for i in flow(p):
        if i.k == 't':
            o.append(i.n.data.replace('$', '\\$') if for_edit else i.n.data)
        elif ln(i.n) == 'equation':
            o.append(f'${script(i.n)}$' if for_edit else f'⟦{script(i.n)}⟧')
        elif ln(i.n) == 'tab':
            o.append('\t')
        elif ln(i.n) == 'lineBreak':
            o.append('\n')
        elif for_edit:
            o.append(OBJ)
    return ''.join(o)


def splice(slots, s, e, r):
    """이어진 토막들의 [s,e)를 r로 바꾼다. 바뀌지 않는 앞뒤 글자의 서식은 유지한다."""
    old = ''.join(n.data for n in slots)[s:e]
    while old and r and old[0] == r[0]:
        old, r, s = old[1:], r[1:], s + 1
    while old and r and old[-1] == r[-1]:
        old, r, e = old[:-1], r[:-1], e - 1
    if not old and not r:
        return
    a, done = 0, False
    for i, n in enumerate(slots):
        t = n.data
        b = a + len(t)
        lo, hi = max(s, a), min(e, b)
        here = not done and s >= a and (s < b or (s == e and s == b) or i == len(slots) - 1)
        if hi > lo or here:
            n.data = t[:max(lo - a, 0)] + (r if here else '') + t[max(hi, lo) - a:]
            done = done or here
        a = b


# ---------------------------------------------------------------- 일괄 수정
DEFAULT_RULES = {
    'eqFont': 'HYhwpEQ', 'eqSize': 'match', 'eqBefore': 'one', 'eqAfter': 'one', 'eqMargin': '', 'rel': 'none', 'unit': 'one',
    'num': True, 'comma': True, 'bogi': True, 'multi': False, 'fonts': {}, 'sizes': {},
    'terms': '\n'.join(['전자배치 → 전자 배치', '바닥상태 → 바닥 상태', '들뜬상태 → 들뜬 상태', '동위원소 → 동위 원소', '원자번호 → 원자 번호',
                        '원자반지름 → 원자 반지름', '이온반지름 → 이온 반지름', '홀전자수 → 홀전자 수', '양성자수 → 양성자 수'])}
JOSA = re.compile(r'(?:은|는|이|가|을|를|의|에|와|과|로|으로|도|만|에서|에서는|에서의|에는|에게|보다|까지|부터|이다|이고|이며|이면|이라|이라고|라고|라|인|일|이므로'
                  r'|와의|과의|로부터|으로부터|처럼|만큼|이나|나|이거나)(?![가-힣])')
BAE = re.compile(r'배(?:이다|이고|이며|이면|보다|가|는|의)?(?![가-힣])')  # $10^5$배
HAN = re.compile('[가-힣]')
BOGI = re.compile(r'<[^<>]{0,3}보 *기[^<>]{0,3}>')


def text_rules(R):
    out = []

    def add(rx, rep, first=False, skip=None, bogi=False):
        out.append((re.compile(rx), rep, first, skip, bogi))
    sp = {'one': ' ', 'none': ''}
    for line in R['terms'].split('\n'):
        m = re.split(r'\s*(?:→|=>|->)\s*', line)
        if len(m) == 2 and m[0].strip():
            add(re.escape(m[0].strip()), lambda _, to=m[1].strip(): to)
    if R['bogi'] not in (False, 'keep'):
        form = '<보기>' if R['bogi'] is True else R['bogi']
        add(r'< *보 *기 *>', lambda m: form, bogi=True)
    if R['rel'] in sp:
        g = sp[R['rel']]
        # '÷ 4 = 88' 같은 계산식의 등호는 건드리지 않는다
        add(r'(?<=[A-Za-z0-9)\]]) *([=<>≤≥]) *(?=[A-Za-z0-9(\[])', lambda m: g + m[1] + g,
            skip=lambda t, m: re.search(r' [+÷×−-] \(?[A-Za-z0-9.]+\)?$', t[:m.start()]))
    if R['unit'] in sp:
        add(r'(?<=\d) *(mL|mol|kJ|pm|nm|cm|kg|mg|g|L|atm)(?![A-Za-z])', lambda m, g=sp[R['unit']]: g + m[1])
    if R['comma'] not in (False, 'keep'):
        cg = '' if R['comma'] == 'none' else ' '
        add(r'(?<=[^\s,]) *, *(?=[^\s\d,])', lambda m: ',' + cg)
    if R['num'] not in (False, 'keep'):
        ng = '' if R['num'] == 'none' else ' '
        add(r'^(\d{1,3})\. *(?=[^\s\d])', lambda m: m[1] + '.' + ng, first=True)
        add(r'^([ㄱ-ㅎ])\. *(?=\S)', lambda m: m[1] + '.' + ng, first=True)
    for a, b in R.get('vocab', {}).items():  # 예시 파일에서 배운 띄어쓰기. 낱말 전체가 맞을 때만 바꾼다
        add(rf'(?<![가-힣]){re.escape(a)}(?![가-힣])|(?<![가-힣]){re.escape(a)}(?={JOSA.pattern})', lambda _, to=b: to)
    if R['multi']:
        add(r'(?<=\S) {2,}(?=\S)', lambda m: ' ', skip=lambda t, m: re.search(f'[{CIRCLED}]', t))
    return out


def fix_text(p, rules):
    segs, cur = [], None
    for i, it in enumerate(flow(p)):
        if it.k == 't':
            if cur is None:
                cur = []
                segs.append((cur, i == 0))
            cur.append(it.n)
        else:
            cur = None
    for slots, first in segs:
        for rx, rep, only_first, skip, bogi in rules:
            if only_first and not first:
                continue
            t = ''.join(n.data for n in slots)
            if re.fullmatch(r'\s*< *보 *기 *>\s*', t):  # 보기 상자의 제목 줄
                continue
            keep = [] if bogi else [m.span() for m in BOGI.finditer(t)]
            hits = [m for m in rx.finditer(t) if not any(m.start() < b and m.end() > a for a, b in keep) and not (skip and skip(t, m))]
            for m in reversed(hits):
                splice(slots, m.start(), m.end(), rep(m))


def fix_eq_space(p, R):
    if R['eqBefore'] == R['eqAfter'] == 'keep':
        return
    f = flow(p)
    for i, it in enumerate(f):
        if it.k != 'eq':
            continue
        for mode, d in ((R['eqBefore'], -1), (R['eqAfter'], 1)):
            if mode == 'keep':
                continue
            slots, j = [], i + d
            while 0 <= j < len(f) and f[j].k == 't':
                slots.append(f[j].n)
                j += d
            if d < 0:
                slots.reverse()
            t = ''.join(n.data for n in slots)
            core = t.rstrip() if d < 0 else t.lstrip()
            if not core:  # 문단의 처음·끝, 들여쓰기
                continue
            c, gap = (core[-1] if d < 0 else core[0]), len(t) - len(core)
            if mode == 'none':
                want = gap if d < 0 and c in ',.?!:;' else 0
            elif d < 0:
                want = 1 if HAN.match(c) or c in ',.:;' else 0 if c in '([‘“\'"' else gap
            else:
                want = 0 if c in ')],.?!:;’”' or JOSA.match(core) or BAE.match(core) else 1 if HAN.match(c) else gap
            if want != gap:
                splice(slots, *((len(core), len(t)) if d < 0 else (0, gap)), ' ' * want)


HFT = {'한양견명조', '한양신명조', '한양중고딕', '한양견고딕', '한양그래픽', '한양궁서', '신명 신명조', '신명 중명조', '신명 태명조', '신명 견명조', '신명 중고딕', '신명 태고딕', '신명 견고딕', '명조', '고딕'}


def ensure_face(ff, face):
    """글꼴 목록에서 face의 번호. 없으면 넣는다."""
    fs = kids(ff, 'font')
    f = next((x for x in fs if x.get('face') == face), None)
    if f is None:
        f = etree.SubElement(ff, q('hh:font'), id=str(next_id(fs)), face=face, type='HFT' if face in HFT else 'TTF', isEmbedded='0')
        ff.set('fontCnt', str(len(fs) + 1))
    return f.get('id')


def _set_face(doc, cp, fonts):
    n, ref = 0, kid(cp, 'fontRef')
    if ref is None:
        return 0
    for ff in doc.heads('fontface'):
        lang, fs = ff.get('lang').lower(), kids(ff, 'font')
        cur = next((f for f in fs if f.get('id') == ref.get(lang)), None)
        to = fonts.get(attr(cur, 'face'))
        if not to or to == cur.get('face'):
            continue
        ref.set(lang, ensure_face(ff, to))
        n += 1
    return n


def _num(v):
    try:
        return float(str(v).strip())
    except ValueError:
        return None


def fix_equations(doc, R, hit=lambda k: None):
    cps = doc.char_prs()
    mm, want = _num(R['eqMargin']), R['eqFont'].strip()
    for _, s in doc.secs:
        for e in s.iter(q('hp:equation')):
            f = e.get('font') or '(없음)'
            if want and f != want:
                e.set('font', want)
                hit(f'수식 글꼴 {f} → {want}')
            if R['eqSize'] != 'keep':  # match: 주변 글자, 숫자: 정한 크기
                h = int(R['eqSize']) if str(R['eqSize']).isdigit() else int(attr(cps.get(e.getparent().get('charPrIDRef')), 'height', 0))
                u = int(e.get('baseUnit') or 0)
                if h and u and h != u:
                    e.set('baseUnit', str(h))
                    z = kid(e, 'sz')
                    for k in ('width', 'height'):
                        if z is not None:
                            z.set(k, str(round(int(z.get(k)) * h / u)))
                    hit(f'수식 크기 {u / 100:g} → {h / 100:g}pt')
            if mm is not None and mm >= 0:
                o, v = kid(e, 'outMargin'), str(round(mm * 283.465))
                if o is not None and (o.get('left'), o.get('right')) != (v, v):
                    o.set('left', v)
                    o.set('right', v)
                    hit(f'수식 좌우 여백 {mm:g}mm')


def apply_rules(doc, R, skip=()):
    """doc을 직접 고친다. ([(문단 번호, 전, 후, 적용 여부)], {서식 변경: 개수})"""
    changes, props, rules = [], {}, text_rules(R)

    def hit(k):
        props[k] = props.get(k, 0) + 1
    for i, p in enumerate(doc.paras()):
        t = p if i not in skip else copy.deepcopy(p)
        a = text(t)
        if not a.strip():
            continue
        fix_text(t, rules)
        fix_eq_space(t, R)
        b = text(t)
        if a != b:
            changes.append((i, a, b, i not in skip))
    fonts = {k: v.strip() for k, v in R['fonts'].items() if v and v.strip()}
    cps = doc.char_prs()
    for c in cps.values():
        h = int(c.get('height')) / 100
        to = _num(R['sizes'].get(f'{h:g}', ''))
        if to and to > 0 and to != h:
            c.set('height', str(round(to * 100)))
            hit(f'글자 크기 {h:g} → {to:g}pt')
        if fonts and _set_face(doc, c, fonts):
            hit('글꼴 바꾸기')
    fix_equations(doc, R, hit)
    return changes, props


def usage(doc):
    """문서에 쓰인 글꼴과 크기별 글자 수"""
    faces, fonts, sizes, cps = {}, {}, {}, doc.char_prs()
    for ff in doc.heads('fontface'):
        faces[ff.get('lang').lower()] = {f.get('id'): f.get('face') for f in kids(ff, 'font')}
    for p in doc.paras():
        for it in flow(p):
            c = cps.get(it.run.get('charPrIDRef'))
            t = re.sub(r'\s', '', it.n.data) if it.k == 't' else ''
            if not t or c is None:
                continue
            h = f"{int(c.get('height')) / 100:g}"
            sizes[h] = sizes.get(h, 0) + len(t)
            for lang, rx in (('hangul', '[가-힣ㄱ-ㅎ]'), ('latin', '[A-Za-z0-9]')):
                k, nm = len(re.findall(rx, t)), faces.get(lang, {}).get(attr(kid(c, 'fontRef'), lang))
                if k and nm:
                    fonts[nm] = fonts.get(nm, 0) + k
    top = lambda d: sorted(d.items(), key=lambda x: -x[1])
    return top(fonts), top(sizes)


# ---------------------------------------------------------------- 점검
def stems(doc):
    out = []
    for p in doc.top_paras():
        t = text(p)
        m = STEM.match(t)
        if m:
            out.append((p, int(m[1])))
    return out


def underlined(cp):
    return attr(kid(cp, 'underline'), 'type', 'NONE') != 'NONE'


def check(doc):
    ps, st, out, cps = doc.paras(), stems(doc), [], doc.char_prs()
    pos = {p: i for i, p in enumerate(ps)}
    if not st:
        return 0, [(0, '번호', '문항 번호를 찾지 못했습니다. 한글의 자동 번호를 쓴 문서일 수 있습니다.')]
    points = []
    for i, (p, n) in enumerate(st):
        a, b, tag = pos[p], pos[st[i + 1][0]] if i + 1 < len(st) else len(ps), f'{n}번'
        if i and n != st[i - 1][1] + 1:
            out.append((a, tag, f'앞 문항({st[i - 1][1]}번) 다음 번호가 아닙니다.'))
        t = '\n'.join(map(text, ps[a:b]))
        bad = [c for c in CIRCLED if t.count(c) != 1]
        if bad and len(bad) < 5 or bad and any(c in t for c in CIRCLED):
            out.append((a, tag, f"선택지 확인: {' '.join(bad)} 이(가) 빠졌거나 겹칩니다."))
        if re.search(r'< *보 *기 *>에서', t) and not re.search(r'(^|\n)\s*ㄱ\.', t):
            out.append((a, tag, '<보기>를 묻는데 ㄱ. ㄴ. ㄷ. 항목이 없습니다.'))
        if re.search(r'\[\s*[\d.]+\s*점\s*\]', t):
            points.append(n)
        for g in range(a, b):
            if '않은' in (gt := text(ps[g])) and re.search('것은|고른', gt):
                if any(it.k == 't' and '않' in it.n.data and not underlined(cps.get(it.run.get('charPrIDRef'))) for it in flow(ps[g])):
                    out.append((g, tag, '부정 발문(않은)에 밑줄이 없습니다.'))
    if points and len(points) < len(st):
        miss = next(p for p, n in st if n not in points)
        out.append((pos[miss], '배점', f"배점이 일부 문항에만 있습니다 (표시됨: {', '.join(map(str, points))}번)."))
    return len(st), out


def renumber(doc):
    st = stems(doc)
    for i, (p, n) in enumerate(st):
        slots = []
        for it in flow(p):
            if it.k != 't':
                break
            slots.append(it.n)
        m = re.search(r'\d+', ''.join(s.data for s in slots))
        if m:
            splice(slots, m.start(), m.end(), str(st[0][1] + i))


# ---------------------------------------------------------------- 만들기
def rid():
    return random.randint(10 ** 9, 2 * 10 ** 9)


POS = ('<hp:pos treatAsChar="1" affectLSpacing="0" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" vertRelTo="PARA" horzRelTo="PARA" '
       'vertAlign="TOP" horzAlign="LEFT" vertOffset="0" horzOffset="0"/>')


def eq_xml(s, unit, font):
    w, h, b = eqn.measure(s, unit)
    return (f'<hp:equation id="{rid()}" zOrder="0" numberingType="EQUATION" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" '
            f'version="Equation Version 60" baseLine="{b}" textColor="#000000" baseUnit="{unit}" lineMode="CHAR" font="{escape(font, {chr(34): "&quot;"})}">'
            f'<hp:sz width="{w}" widthRelTo="ABSOLUTE" height="{h}" heightRelTo="ABSOLUTE" protect="0"/>{POS}'
            f'<hp:outMargin left="56" right="56" top="0" bottom="0"/><hp:shapeComment>수식입니다.</hp:shapeComment><hp:script>{escape(s)}</hp:script></hp:equation>')


def split_eq(s):
    """'글 $식$ 글' → [('t',글),('eq',식),...]"""
    out = []
    for x in re.split(r'((?<!\\)\$[^$]+\$|\t|\n|' + OBJ + ')', s):
        if x == '\t':
            out.append(('tab', x))
        elif x == '\n':
            out.append(('lineBreak', x))
        elif x == OBJ:
            out.append(('obj', x))
        elif len(x) > 2 and x[0] == '$' and x[-1] == '$':
            out.append(('eq', x[1:-1].strip()))
        else:
            out.append(('t', x.replace('\\$', '$')))
    return out


def set_script(e, s):
    kid(e, 'script').text = s
    w, h, b = eqn.measure(s, int(e.get('baseUnit') or 1000))
    z = kid(e, 'sz')
    if z is not None:
        z.set('width', str(w))
        z.set('height', str(h))
    e.set('baseLine', str(b))


def set_text(doc, p, new, font):
    """편집한 문단 글(수식은 $...$)을 문단에 반영한다."""
    segs, slots = [], []
    for it in flow(p):
        if it.k == 't':
            slots.append(it.n)
        else:
            n = ln(it.n)
            segs += [('t', slots), ({'equation': 'eq', 'tab': 'tab', 'lineBreak': 'lineBreak'}.get(n, 'obj'), it.n)]
            slots = []
    segs.append(('t', slots))
    toks = split_eq(new)
    if [k for k, _ in segs] == [k for k, _ in toks] and all(k != 't' or v or not w for (k, v), (_, w) in zip(segs, toks)):
        for (k, v), (_, w) in zip(segs, toks):
            if k == 't' and v:
                splice(v, 0, sum(len(s.data) for s in v), w)
            elif k == 'eq' and script(v) != w:
                set_script(v, w)
        return
    if any(k == 'obj' for k, _ in segs + toks):
        raise DocError('표나 그림이 있는 문단은 글자만 고칠 수 있습니다. 수식·탭의 개수는 그대로 두어 주세요.')
    runs = kids(p, 'run')
    base = next((it.run for it in flow(p) if it.k == 't' and it.n.data.strip()), runs[0] if runs else None)
    if base is None:
        raise DocError('이 문단은 고칠 수 없습니다.')
    old_eq = {script(v): v for k, v in segs if k == 'eq'}
    unit = int(attr(doc.char_prs().get(base.get('charPrIDRef')), 'height', 1000))
    for r in runs:
        for c in kids(r, 't', 'equation'):
            r.remove(c)
        if r is not base and not len(r):
            p.remove(r)
    for k, w in toks:
        if k == 'eq':
            e = old_eq.pop(w, None)
            base.append(e if e is not None else frag(eq_xml(w, unit, font))[0])
        elif k == 't':
            if w or not len(base):
                base.append(frag(f'<hp:t>{escape(w)}</hp:t>')[0])
        else:
            base.append(frag('<hp:t><hp:tab width="4000" leader="0" type="1"/></hp:t>' if k == 'tab' else '<hp:t><hp:lineBreak/></hp:t>')[0])


def border_fill(i, t):
    return (f'<hh:borderFill id="{i}" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0"><hh:slash type="NONE" Crooked="0" isCounter="0"/>'
            '<hh:backSlash type="NONE" Crooked="0" isCounter="0"/>'
            + ''.join(f'<hh:{s}Border type="{t}" width="0.12 mm" color="#000000"/>' for s in ('left', 'right', 'top', 'bottom'))
            + '<hh:diagonal type="SOLID" width="0.1 mm" color="#000000"/></hh:borderFill>')


def next_id(es):
    return max([-1] + [int(e.get('id')) for e in es]) + 1


class Builder:
    def __init__(self, doc, font):
        self.doc, self.font = doc, font.strip() or 'HYhwpEQ'
        self.heights = {k: int(c.get('height')) for k, c in doc.char_prs().items()}

    def para(self, s, st):
        p, sid, c = st
        o = ''
        for k, v in split_eq(s):
            o += (eq_xml(v, self.heights.get(c, 1000), self.font) if k == 'eq' else
                  '<hp:t><hp:tab width="4000" leader="0" type="1"/></hp:t>' if k == 'tab' else f'<hp:t>{escape(v)}</hp:t>')
        return self.wrap(o, st)

    def wrap(self, inner, st):
        return (f'<hp:p id="0" paraPrIDRef="{st[0]}" styleIDRef="{st[1]}" pageBreak="0" columnBreak="0" merged="0">'
                f'<hp:run charPrIDRef="{st[2]}">{inner}</hp:run></hp:p>')

    def style_of(self, rx, fallback=None):
        for p in self.doc.paras():
            if re.match(rx, text(p)):
                it = next((i for i in flow(p) if i.k == 't' and i.n.data.strip()), None)
                if it:
                    return p.get('paraPrIDRef'), p.get('styleIDRef'), it.run.get('charPrIDRef')
        if fallback:
            return fallback
        s = next(iter(self.doc.heads('style')), None)
        return attr(s, 'paraPrIDRef', '0'), attr(s, 'id', '0'), attr(s, 'charPrIDRef', '0')

    def box_fill(self):
        w = self.doc.heads('borderFills')[0]
        bs = kids(w, 'borderFill')
        for b in bs:
            if kid(b, 'fillBrush') is None and all(attr(kid(b, s + 'Border'), 'type') == 'SOLID' for s in ('left', 'right', 'top', 'bottom')):
                return b.get('id')
        i = next_id(bs)
        w.append(frag(border_fill(i, 'SOLID'))[0])
        w.set('itemCnt', str(len(bs) + 1))
        return str(i)

    def center(self, fallback):
        return next((p.get('id') for p in self.doc.heads('paraPr') if attr(kid(p, 'align'), 'horizontal') == 'CENTER'), fallback)

    def choice_style(self, ch, w):
        """단 너비의 1/3, 2/3 지점에 탭을 둔 문단 모양"""
        tabs, pw = self.doc.heads('tabProperties'), self.doc.heads('paraProperties')
        base = next((p for p in self.doc.heads('paraPr') if p.get('id') == ch[0]), None)
        if not tabs or base is None:
            return ch
        pos = [round(w / 3), round(w * 2 / 3)]
        item = lambda v, u: f'<hh:tabItem pos="{v}" type="LEFT" leader="NONE"{u}/>'
        new = frag('<hh:tabPr id="0" autoTabLeft="0" autoTabRight="0">' + ''.join(
            f'<hp:switch><hp:case hp:required-namespace="{NS["hp10"].replace("paragraph", "HwpUnitChar")}">' + item(v, ' unit="HWPUNIT"')
            + '</hp:case><hp:default>' + item(v * 2, '') + '</hp:default></hp:switch>' for v in pos) + '</hh:tabPr>')[0]
        tid = self.intern(tabs[0], 'tabPr', new)
        n = copy.deepcopy(base)
        n.set('tabPrIDRef', tid)
        return (self.intern(pw[0], 'paraPr', n),) + tuple(ch[1:])

    @staticmethod
    def intern(parent, name, new):
        def key(e):
            e = copy.deepcopy(e)
            e.attrib.pop('id', None)
            e.tail = None
            etree.cleanup_namespaces(e)
            return etree.tostring(e, method='c14n')
        es, k = kids(parent, name), key(new)
        for e in es:
            if key(e) == k:
                return e.get('id')
        new.set('id', str(next_id(es)))
        parent.append(new)
        parent.set('itemCnt', str(len(es) + 1))
        return new.get('id')


def col_width(sec):
    g = next(sec.iter(q('hp:pagePr')), None)
    m = kid(g, 'margin')
    if m is None:
        return 23000
    W, H = int(g.get('width')), int(g.get('height'))
    body = (max(W, H) if g.get('landscape') == 'NARROWLY' else W) - sum(int(m.get(k, 0)) for k in ('left', 'right', 'gutter'))
    c = list(sec.iter(q('hp:colPr')))
    n, gap = (int(c[-1].get('colCount') or 1), int(c[-1].get('sameGap') or 0)) if c else (1, 0)
    return (body - (n - 1) * gap) // n


def table_xml(inner, w, bf):
    m = 'left="510" right="510" top="283" bottom="283"'
    return (f'<hp:tbl id="{rid()}" zOrder="0" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" pageBreak="CELL" '
            f'repeatHeader="1" rowCnt="1" colCnt="1" cellSpacing="0" borderFillIDRef="{bf}" noAdjust="0"><hp:sz width="{w}" widthRelTo="ABSOLUTE" height="6000" '
            f'heightRelTo="ABSOLUTE" protect="0"/>{POS}<hp:outMargin left="0" right="0" top="141" bottom="141"/><hp:inMargin {m}/><hp:tr><hp:tc name="" header="0" '
            f'hasMargin="0" protect="0" editable="0" dirty="0" borderFillIDRef="{bf}"><hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="CENTER" '
            f'linkListIDRef="0" linkListNextIDRef="0" textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0">{inner}</hp:subList><hp:cellAddr colAddr="0" rowAddr="0"/>'
            f'<hp:cellSpan colSpan="1" rowSpan="1"/><hp:cellSz width="{w}" height="6000"/><hp:cellMargin {m}/></hp:tc></hp:tr></hp:tbl>')


def add_question(doc, stem, ask='', bogi=(), choices=(), point='', after=None, font='HYhwpEQ'):
    """after 문단이 속한 문항의 바로 뒤(없으면 문서 끝)에 문항을 넣고 새 문단들을 돌려준다."""
    B, st = Builder(doc, font), stems(doc)
    at = after
    while at is not None and ln(at.getparent()) != 'sec':
        at = at.getparent()
    if at is not None:
        heads = {p for p, _ in st}
        while (n := at.getnext()) is not None and ln(n) == 'p' and n not in heads and not re.match(r'\s*\[\d+\s*[~∼～-]\s*\d+\]', text(n)):
            at = n
    sec = at.getparent() if at is not None else doc.secs[-1][1]
    order = {p: i for i, p in enumerate(doc.top_paras())}
    prev = [n for p, n in st if at is None or order[p] <= order[at]]
    s = B.style_of(STEM)
    ch, bo = B.style_of(r'\s*①', s), B.style_of(r'\s*ㄱ\.', s)
    pt = f' [{point}점]' if point else ''
    x = B.para(f'{(prev[-1] if prev else 0) + 1}. {stem.strip()}{"" if ask.strip() else pt}', s)
    if ask.strip():
        x += B.para(ask.strip() + pt, s)
    bogi = [re.sub(r'^\s*[ㄱ-ㅎ]\.\s*', '', b).strip() for b in bogi if b.strip()]
    w = col_width(sec)
    if bogi:
        inner = B.para('< 보기 >', (B.center(bo[0]),) + tuple(bo[1:])) + ''.join(
            B.para(f"{'ㄱㄴㄷㄹㅁㅂㅅ'[i] if i < 7 else '·'}. {b}", bo) for i, b in enumerate(bogi))
        x += B.wrap(table_xml(inner, w, B.box_fill()) + '<hp:t/>', s)
    cs = [f'{CIRCLED[i]} {c}' for i, c in enumerate([re.sub(rf'^\s*[{CIRCLED}]\s*', '', c).strip() for c in choices if c.strip()][:5])]
    if cs and all(len(c) <= 9 for c in cs):
        cst = B.choice_style(ch, w)
        x += ''.join(B.para('\t'.join(r), cst) for r in (cs[:3], cs[3:]) if r)
    else:
        x += ''.join(B.para(c, ch) for c in cs)
    new = frag(x + B.para('', s))
    if at is not None:
        i = sec.index(at)
        sec[i + 1:i + 1] = new
    else:
        sec.extend(new)
    return new


def delete_para(p):
    if next(p.iter(q('hp:secPr')), None) is not None:
        raise DocError('쪽 설정이 들어 있는 첫 문단은 지울 수 없습니다.')
    if ln(p.getparent()) == 'subList' and len(kids(p.getparent(), 'p')) == 1:
        raise DocError('칸의 마지막 문단은 지울 수 없습니다.')
    p.getparent().remove(p)


def blank(title):
    langs = ['HANGUL', 'LATIN', 'HANJA', 'JAPANESE', 'OTHER', 'SYMBOL', 'USER']
    each = lambda v: ' '.join(f'{x.lower()}="{v}"' for x in langs)
    cp = lambda i, h, b='': (f'<hh:charPr id="{i}" height="{h}" textColor="#000000" shadeColor="none" useFontSpace="0" useKerning="0" symMark="NONE" borderFillIDRef="1">'
                             f'<hh:fontRef {each(0)}/><hh:ratio {each(100)}/><hh:spacing {each(0)}/><hh:relSz {each(100)}/><hh:offset {each(0)}/>{b}'
                             '<hh:underline type="NONE" shape="SOLID" color="#000000"/><hh:strikeout shape="NONE" color="#000000"/><hh:outline type="NONE"/>'
                             '<hh:shadow type="NONE" color="#B2B2B2" offsetX="10" offsetY="10"/></hh:charPr>')
    pp = lambda i, al: (f'<hh:paraPr id="{i}" tabPrIDRef="0" condense="0" fontLineHeight="0" snapToGrid="1" suppressLineNumbers="0" checked="0">'
                        f'<hh:align horizontal="{al}" vertical="BASELINE"/><hh:heading type="NONE" idRef="0" level="0"/><hh:breakSetting breakLatinWord="KEEP_WORD" '
                        'breakNonLatinWord="KEEP_WORD" widowOrphan="0" keepWithNext="0" keepLines="0" pageBreakBefore="0" lineWrap="BREAK"/>'
                        '<hh:autoSpacing eAsianEng="0" eAsianNum="0"/><hh:margin>'
                        + ''.join(f'<hc:{k} value="0" unit="HWPUNIT"/>' for k in ('intent', 'left', 'right', 'prev', 'next'))
                        + '</hh:margin><hh:lineSpacing type="PERCENT" value="160" unit="HWPUNIT"/><hh:border borderFillIDRef="1" offsetLeft="0" offsetRight="0" '
                        'offsetTop="0" offsetBottom="0" connect="0" ignoreMargin="0"/></hh:paraPr>')
    head = (f'<hh:head {NSD} version="1.4" secCnt="1"><hh:beginNum page="1" footnote="1" endnote="1" pic="1" tbl="1" equation="1"/><hh:refList><hh:fontfaces itemCnt="7">'
            + ''.join(f'<hh:fontface lang="{x}" fontCnt="1"><hh:font id="0" face="함초롬바탕" type="TTF" isEmbedded="0"/></hh:fontface>' for x in langs)
            + f'</hh:fontfaces><hh:borderFills itemCnt="2">{border_fill(1, "NONE")}{border_fill(2, "SOLID")}</hh:borderFills><hh:charProperties itemCnt="2">'
            + cp(0, 1000) + cp(1, 1600, '<hh:bold/>') + '</hh:charProperties><hh:tabProperties itemCnt="1"><hh:tabPr id="0" autoTabLeft="0" autoTabRight="0"/></hh:tabProperties>'
            '<hh:numberings itemCnt="1"><hh:numbering id="1" start="0">'
            + ''.join(f'<hh:paraHead start="1" level="{i}" align="LEFT" useInstWidth="1" autoIndent="1" widthAdjust="0" textOffsetType="PERCENT" textOffset="50" '
                      f'numFormat="DIGIT" charPrIDRef="4294967295" checkable="0">^{i}.</hh:paraHead>' for i in range(1, 8))
            + f'</hh:numbering></hh:numberings><hh:paraProperties itemCnt="2">{pp(0, "JUSTIFY")}{pp(1, "CENTER")}</hh:paraProperties><hh:styles itemCnt="1">'
            '<hh:style id="0" type="PARA" name="바탕글" engName="Normal" paraPrIDRef="0" charPrIDRef="0" nextStyleIDRef="0" langID="1042" lockForm="0"/></hh:styles></hh:refList>'
            '<hh:compatibleDocument targetProgram="HWP201X"><hh:layoutCompatibility/></hh:compatibleDocument><hh:docOption><hh:linkinfo path="" pageInherit="0" '
            'footnoteInherit="0"/></hh:docOption><hh:trackchageConfig flags="56"/></hh:head>')
    note = lambda t, n, place: (f'<hp:{t}><hp:autoNumFormat type="DIGIT" userChar="" prefixChar="" suffixChar=")" supscript="0"/><hp:noteLine length="{n}" type="SOLID" '
                                'width="0.12 mm" color="#000000"/><hp:noteSpacing betweenNotes="283" belowLine="567" aboveLine="850"/><hp:numbering type="CONTINUOUS" newNum="1"/>'
                                f'<hp:placement place="{place}" beneathText="0"/></hp:{t}>')
    sec = (f'<hs:sec {NSD}><hp:p id="0" paraPrIDRef="1" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="1"><hp:secPr id="" textDirection="HORIZONTAL" '
           'spaceColumns="1134" tabStop="8000" tabStopVal="4000" tabStopUnit="HWPUNIT" outlineShapeIDRef="1" memoShapeIDRef="0" textVerticalWidthHead="0" masterPageCnt="0">'
           '<hp:grid lineGrid="0" charGrid="0" wonggojiFormat="0"/><hp:startNum pageStartsOn="BOTH" page="0" pic="0" tbl="0" equation="0"/><hp:visibility hideFirstHeader="0" '
           'hideFirstFooter="0" hideFirstMasterPage="0" border="SHOW_ALL" fill="SHOW_ALL" hideFirstPageNum="0" hideFirstEmptyLine="0" showLineNumber="0"/>'
           '<hp:lineNumberShape restartType="0" countBy="0" distance="0" startNumber="0"/><hp:pagePr landscape="WIDELY" width="59528" height="84186" gutterType="LEFT_ONLY">'
           '<hp:margin header="2834" footer="2834" gutter="0" left="4251" right="4251" top="4251" bottom="4251"/></hp:pagePr>'
           + note('footNotePr', -1, 'EACH_COLUMN') + note('endNotePr', 14692344, 'END_OF_DOCUMENT')
           + ''.join(f'<hp:pageBorderFill type="{t}" borderFillIDRef="1" textBorder="PAPER" headerInside="0" footerInside="0" fillArea="PAPER"><hp:offset left="1417" right="1417" '
                     'top="1417" bottom="1417"/></hp:pageBorderFill>' for t in ('BOTH', 'EVEN', 'ODD'))
           + '</hp:secPr><hp:ctrl><hp:colPr id="" type="NEWSPAPER" layout="LEFT" colCount="2" sameSz="1" sameGap="2268"/></hp:ctrl></hp:run><hp:run charPrIDRef="1">'
           f'<hp:t>{escape(title)}</hp:t></hp:run></hp:p><hp:p id="0" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0"><hp:t/></hp:run></hp:p></hs:sec>')
    rdf = lambda f, t: ('<rdf:Description rdf:about=""><ns0:hasPart xmlns:ns0="http://www.hancom.co.kr/hwpml/2016/meta/pkg#" rdf:resource="Contents/%s.xml"/></rdf:Description>'
                        '<rdf:Description rdf:about="Contents/%s.xml"><rdf:type rdf:resource="http://www.hancom.co.kr/hwpml/2016/meta/pkg#%sFile"/></rdf:Description>') % (f, f, t)
    files = [('mimetype', 'application/hwp+zip'),
             ('version.xml', '<hv:HCFVersion xmlns:hv="http://www.hancom.co.kr/hwpml/2011/version" tagetApplication="WORDPROCESSOR" major="5" minor="1" micro="0" buildNumber="1" '
                             'os="1" xmlVersion="1.4" application="Hancom Office Hangul" appVersion="11, 0, 0, 7571 WIN32LEWindows_10"/>'),
             ('Contents/header.xml', head), ('Contents/section0.xml', sec), ('Preview/PrvText.txt', title),
             ('settings.xml', f'<ha:HWPApplicationSetting xmlns:ha="{NS["ha"]}" xmlns:config="{NS["config"]}"><ha:CaretPosition listIDRef="0" paraIDRef="0" pos="0"/></ha:HWPApplicationSetting>'),
             ('META-INF/container.rdf', '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">' + rdf('header', 'Header') + rdf('section0', 'Section')
              + '<rdf:Description rdf:about=""><rdf:type rdf:resource="http://www.hancom.co.kr/hwpml/2016/meta/pkg#Document"/></rdf:Description></rdf:RDF>'),
             ('Contents/content.hpf', f'<opf:package {NSD} version="" unique-identifier="" id=""><opf:metadata><opf:title xml:space="preserve">{escape(title)}</opf:title>'
              '<opf:language>ko</opf:language></opf:metadata><opf:manifest>' + ''.join(f'<opf:item id="{i}" href="{h}" media-type="application/xml"/>' for i, h in
                                                                                    (('header', 'Contents/header.xml'), ('section0', 'Contents/section0.xml'), ('settings', 'settings.xml')))
              + '</opf:manifest><opf:spine><opf:itemref idref="header"/><opf:itemref idref="section0" linear="yes"/></opf:spine></opf:package>'),
             ('META-INF/container.xml', f'<ocf:container xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container" xmlns:hpf="{NS["hpf"]}"><ocf:rootfiles>'
              '<ocf:rootfile full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/><ocf:rootfile full-path="Preview/PrvText.txt" media-type="text/plain"/>'
              '<ocf:rootfile full-path="META-INF/container.rdf" media-type="application/rdf+xml"/></ocf:rootfiles></ocf:container>'),
             ('META-INF/manifest.xml', '<odf:manifest xmlns:odf="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"/>')]
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for n, c in files:
            z.writestr(n, (DECL if c.startswith('<') else b'') + c.encode(), zipfile.ZIP_STORED if n == 'mimetype' else zipfile.ZIP_DEFLATED)
    return Doc.from_bytes(out.getvalue(), title + '.hwpx')


PRESETS = [['ㄱ', 'ㄴ', 'ㄱ, ㄴ', 'ㄱ, ㄷ', 'ㄱ, ㄴ, ㄷ'], ['ㄱ', 'ㄷ', 'ㄱ, ㄴ', 'ㄴ, ㄷ', 'ㄱ, ㄴ, ㄷ'], ['ㄱ', 'ㄴ', 'ㄷ', 'ㄱ, ㄴ', 'ㄴ, ㄷ'],
           ['ㄴ', 'ㄷ', 'ㄱ, ㄴ', 'ㄱ, ㄷ', 'ㄱ, ㄴ, ㄷ']]


def sample():
    """규칙이 섞여 있는 예시 문제지"""
    d, ask = blank('화학Ⅰ 예시 문제지'), '이에 대한 설명으로 옳은 것만을 < 보기 >에서 있는 대로 고른 것은?'
    add_question(d, '표는 바닥상태 원자 X~Z의 제1 이온화 에너지($E_1$)와$E_2$를 나타낸 것이다. X~Z는 각각 O,F,Na 중 하나이다.', ask,
                 ['홀전자수는 X > Y이다.', 'Z의 ${E_2} over {E_1}$ 는 가장 크다.', '원자반지름은 Z>X이다.'], PRESETS[0], font='HancomEQN')
    add_question(d, '그림은 수소 원자의 전자배치를 나타낸 것이다. 주 양자수는$n$ 이고, 방위 양자수는  $l$이다.', ask,
                 ['$n$=2인 오비탈은 2가지이다.', '$n+l$은 (가) = (나)이다.', '에너지 준위는 (가)>(나)이다.'], PRESETS[1], '3')
    add_question(d, '다음 중 물 18g에 대한 설명으로 옳지 않은 것은?', '', [],
                 ['물 분자의 양은 1mol이다.', '수소 원자의 양은 2 mol이다.', '산소의 동위원소는 존재하지 않는다.', '표준 상태에서 액체이다.', '분자량은 18이다.'])
    d.dirty = True
    return d
