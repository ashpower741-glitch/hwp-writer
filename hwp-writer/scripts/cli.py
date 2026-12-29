"""한글 문서를 읽고 채우고 만든 뒤, 실제 한글로 열어 그림으로 확인하는 명령 모음. hwp.py 가 불러 쓴다."""
import argparse
import glob
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build as B
import engine as E
import form as F
import learn as L
from engine import attr, kid, q

HOME = os.path.join(os.environ.get('HWP_WRITER_HOME') or os.path.join(os.path.expanduser('~'), '.hwp-writer'), 'styles')


# ---------------------------------------------------------------- 서식 보관함
def styles():
    """{이름: 경로}"""
    out = {}
    for f in sorted(glob.glob(os.path.join(glob.escape(HOME), '*.json'))):
        try:
            with open(f, encoding='utf-8') as h:
                out[json.load(h)['name']] = f
        except (ValueError, KeyError, TypeError, OSError):
            pass
    return out


def load_style(name):
    s = styles()
    hit = [n for n in s if n == name] or [n for n in s if name.replace(' ', '') in n.replace(' ', '')]
    if len(hit) != 1:
        raise E.DocError(f'서식 "{name}"을(를) ' + ('하나로 정할 수 없습니다: ' if hit else '찾지 못했습니다. 있는 서식: ') + (', '.join(hit or s) or '없음'))
    with open(s[hit[0]], encoding='utf-8') as f:
        o = json.load(f)
    p = L.validate(o)
    pg = o.get('page')
    if isinstance(pg, dict) and all(isinstance(pg.get(k), int) for k in ('width', 'height', 'cols', 'gap')) and isinstance(pg.get('margin'), dict):
        p['page'] = pg
    if isinstance(o.get('short2'), list) and all(isinstance(x, str) for x in o['short2']):
        p['short2'] = o['short2']
    n = o.get('num')
    if isinstance(n, dict) and isinstance(n.get('height'), int) and isinstance(n.get('face'), str):
        p['num'] = n
    return p


def page_of(doc, path):
    """예시의 용지·여백·단"""
    if not path.lower().endswith('.pdf'):
        s = doc.secs[0][1]
        g, c = next(s.iter(q('hp:pagePr')), None), next(s.iter(q('hp:colPr')), None)
        if g is None:
            return None
        return {'width': int(g.get('width')), 'height': int(g.get('height')), 'margin': {k: int(v) for k, v in kid(g, 'margin').attrib.items()},
                'cols': int(attr(c, 'colCount', 1) or 1), 'gap': int(attr(c, 'sameGap', 0) or 0), 'line': kid(c, 'colLine') is not None}
    import pdfread as P
    import pypdfium2
    f = pypdfium2.PdfDocument(path)
    W, H = f[0].get_size()
    f.close()
    k, ls = doc.pdf_scale, [l for p in P._paras(P._pages(path))[0] for l in p.ls]
    hu = lambda v: round(v / k * 100)
    a = [l for l in ls if l.x0 < W * .45]
    b = [l for l in ls if l.x0 > W * .5]
    two = len(b) > .2 * len(ls)
    ends = lambda s: sorted(l.cs[-1].x1 for l in s if l.cs)
    pick = lambda v, r: v[min(len(v) - 1, int(len(v) * r))]
    left = pick(sorted(l.x0 for l in a), .1)
    if two:
        l2, r2, r1 = pick(sorted(l.x0 for l in b), .1), pick(ends(b), .98), pick(ends([l for l in a if l.cs[-1].x1 < W * .55]), .98)
        gap = max(4, l2 - r1)
    else:
        r2, gap = pick(ends(ls), .98), 0
    top, bot = H - max(l.y + 10 for l in ls), min(l.y for l in ls) - 3
    mg = {'left': hu(left), 'right': hu(W - r2), 'top': max(1400, hu(top) - 2834), 'bottom': max(1400, hu(bot) - 2834), 'header': 2834, 'footer': 2834, 'gutter': 0}
    size = min(((59528, 84188), (72852, 103180), (84188, 119055)), key=lambda s: abs(s[0] - hu(W)))
    if abs(size[0] - hu(W)) > 900 or abs(size[1] - hu(H)) > 900:
        size = hu(W), hu(H)
    return {'width': size[0], 'height': size[1], 'margin': mg, 'cols': 2 if two else 1, 'gap': hu(gap) if two else 0, 'line': two}


def pdf_num(doc, path):
    """문항 번호만 크기나 굵기가 다른 PDF"""
    import pdfread as P
    from collections import Counter
    n = Counter()
    for p in P._paras(P._pages(path))[0]:
        if P.STEM.match(p.text) and p.style():
            c, (f, b, s) = p.ls[0].cs[0], p.style()
            look = (round(c.size / doc.pdf_scale * 2) * 50, c.bold, c.face)
            n[None if look == (round(s / doc.pdf_scale * 2) * 50, b, f) else look] += 1
    v = n.most_common(1)[0] if n else (None, 0)
    return dict(zip(('height', 'bold', 'face'), v[0])) if v[0] and v[1] > .6 * sum(n.values()) else None


# ---------------------------------------------------------------- 한글
def measure(h, eqs):
    """수식의 실제 크기를 한글에게 물어 넣는다. 크기가 틀리면 글자와 겹친다."""
    keys = list(dict.fromkeys((e.get('font'), e.get('baseUnit'), E.script(e)) for e in eqs))
    if not keys:
        return []
    h.Clear(1)
    for f, u, s in keys:
        p = h.HParameterSet.HEqEdit
        h.HAction.GetDefault('EquationCreate', p.HSet)
        p.EqFontName, p.string, p.BaseUnit = f, s, int(u)
        h.HAction.Execute('EquationCreate', p.HSet)
        h.HAction.Run('MoveDocEnd')
    x = h.GetTextFile('HWPML2X', '')
    got = []
    for m in re.finditer(r'<EQUATION.*?</EQUATION>', x, re.S):
        g = lambda k: int(re.search(k + r'="(-?\d+)"', m[0])[1])
        got.append((g('Width'), g('Height'), g('BaseLine')))
    h.Clear(1)
    if len(got) != len(keys):
        return ['수식 크기를 한글에서 재지 못해 계산값을 썼습니다. 그림에서 수식 겹침을 꼭 확인하세요.']
    size = dict(zip(keys, got))
    for e in eqs:
        w, hh, b = size[e.get('font'), e.get('baseUnit'), E.script(e)]
        z = kid(e, 'sz')
        z.set('width', str(w))
        z.set('height', str(hh))
        e.set('baseLine', str(b))
    return []


def too_wide(doc, eqs):
    """놓인 칸이나 단보다 넓어 잘리는 수식"""
    out = []
    for e in eqs:
        w, room = int(kid(e, 'sz').get('width')), F.room(doc, e)
        if w > room:
            out.append(f'수식이 자리보다 {(w - room) / B.MM:.0f}mm 넓어 잘립니다: ${E.script(e)[:70]}$  → 화살표나 = 앞에서 $…$ 두 개로 나누세요. 한글은 수식 하나를 줄바꿈하지 않습니다.')
    return out


def with_hangul(fn):
    return L._with_hangul(lambda h, p: fn(h, os.path.dirname(p)))


def images(pdf, out, stem, pages=None, dpi=110, columns=True):
    """PDF 쪽마다 전체 그림과, 단이 나뉜 쪽이면 단별 확대 그림을 만든다."""
    import pypdfium2
    from PIL import ImageChops
    os.makedirs(out, exist_ok=True)
    d, made = pypdfium2.PdfDocument(pdf), []

    def save(im, name):
        p = os.path.join(out, name)
        im.save(p)
        made.append(p)
    try:
        for n in range(len(d)):
            if pages and n + 1 not in pages:
                continue
            w, h = d[n].get_size()
            z = 2.0
            big = d[n].render(scale=z).to_pil().convert('L')
            save(big.resize((round(w * dpi / 72), round(h * dpi / 72))), f'{stem}_p{n + 1}.png')
            if not columns:
                continue
            for side, a, b in (('L', 0, .5), ('R', .5, 1)):
                c = big.crop((round(w * z * a) + (5 if a else 0), round(h * z * .04), round(w * z * b) - (0 if a else 5), round(h * z * .96)))
                box = ImageChops.invert(c).point(lambda v: 255 if v > 40 else 0).getbbox()
                if not box or box[2] - box[0] < 60:
                    continue
                c = c.crop((max(0, box[0] - 15), max(0, box[1] - 15), min(c.width, box[2] + 15), min(c.height, box[3] + 15)))
                for i in range(0, c.height, 1400):  # 읽을 때 줄어들지 않을 만큼씩 자른다
                    t = c.crop((0, max(0, i - 40), c.width, min(c.height, i + 1400)))
                    if t.height > 60:
                        save(t, f'{stem}_p{n + 1}{side}{i // 1400 + 1}.png')
        return made, len(d)
    finally:
        d.close()


def check(tops_text, back, exam):
    """저장한 .hwp를 다시 연 문서(back)와 비교한다."""
    out = []
    now = {}
    for p in back.paras():
        t = re.sub(r'\s', '', E.text(p))
        now[t] = now.get(t, 0) + 1
    lost = [t for t in tops_text if re.sub(r'\s', '', t) not in now]
    if lost:
        out.append(f'저장한 뒤 달라진 문단이 {len(lost)}개 있습니다. 예: {lost[0][:60]}')
    if exam and E.stems(back):
        out += [f'{tag}: {m}' for _, tag, m in E.check(back)[1]]
    return out


# ---------------------------------------------------------------- 명령
def out_path(p, force, *inputs):
    p = os.path.abspath(p)
    if os.path.splitext(p)[1].lower() not in ('.hwp', '.hwpx'):
        raise E.DocError('결과 파일 이름은 .hwp 나 .hwpx 로 끝나야 합니다.')
    if any(i and os.path.exists(p) and os.path.samefile(p, i) for i in inputs):
        raise E.DocError('원본 파일에 덮어쓸 수 없습니다. 다른 이름을 주세요.')
    if os.path.exists(p) and not force:
        raise E.DocError(f'이미 있는 파일입니다: {p}\n이 스킬로 방금 만든 파일을 고쳐 쓰는 것이라면 --force 를 붙이세요.')
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def finish(doc, out, eqs, texts, shots, notes, form=None):
    """수식 크기 재기 → 저장 → 저장한 파일을 다시 열기 → PDF·그림 → 점검"""
    wide = []

    def fn(h, tmp):
        notes.extend(measure(h, eqs))
        wide.extend(too_wide(doc, eqs))
        a, b, c, pdf = (os.path.join(tmp, x) for x in ('a.hwpx', 'out.hwp', 'back.hwpx', 'out.pdf'))
        with open(a, 'wb') as f:
            f.write(doc.to_bytes())
        fmt = os.path.splitext(out)[1][1:].upper()
        b = b if fmt == 'HWP' else os.path.join(tmp, 'out.hwpx')
        if not h.Open(a, 'HWPX', 'forceopen:true') or not h.SaveAs(b, fmt, ''):
            raise E.DocError('한글이 결과를 저장하지 못했습니다.')
        h.Clear(1)
        if not h.Open(b, fmt, 'forceopen:true') or not h.SaveAs(pdf, 'PDF', '') or not h.SaveAs(c, 'HWPX', ''):
            raise E.DocError('저장한 파일을 한글로 다시 열지 못했습니다.')
        with open(c, 'rb') as f:
            back = E.Doc.from_bytes(f.read(), 'back')
        now = h.PageCount
        if form:  # 채우기 전의 쪽수와 견준다
            f = os.path.join(tmp, 'form' + os.path.splitext(form)[1].lower())
            shutil.copyfile(form, f)
            if h.Open(f, os.path.splitext(form)[1][1:].upper(), 'forceopen:true') and h.PageCount != now:
                notes.append(f'쪽수가 {h.PageCount}쪽에서 {now}쪽으로 바뀌었습니다.')
        shutil.copyfile(b, out)
        return images(pdf, shots, os.path.splitext(os.path.basename(out))[0]), back
    (pics, n), back = with_hangul(fn)
    return pics, n, wide + check(texts, back, not form)


def report(out, notes, pics, n, warn):
    print(f'만든 파일: {out}  ({n}쪽)')
    for x in notes:
        print('· ' + x)
    for x in warn:
        print('확인 필요: ' + x)
    print('그림:')
    for x in pics:
        print('  ' + x)


def cmd_make(a):
    with open(a.source, encoding='utf-8-sig') as f:
        src = B.Source(f.read(), os.path.dirname(os.path.abspath(a.source)))
    out = out_path(a.out, a.force, a.into, a.source)
    roles = None
    if a.roles:
        roles = {}
        for x in a.roles.split(','):
            k, _, v = x.replace('P', '').partition('=')
            if k.strip() not in ('stem', 'choice', 'body', 'box') or not v.strip().isdigit():
                raise E.DocError('--roles 는 stem=0,choice=1,body=6,box=7 처럼 씁니다. 번호는 show 명령에 나온 문단 번호입니다.')
            roles[k.strip()] = int(v)
    base = E.Doc.open(a.into) if a.into else None
    if roles and base is not None:
        P, tops = base.paras(), base.top_paras()
        for k, v in roles.items():
            if v >= len(P) or P[v] not in tops:
                raise E.DocError(f'본보기 {k}=P{v}: 표나 머리말 안의 문단이거나 없는 번호입니다. 바깥 문단 번호를 쓰세요.')
            roles[k] = tops.index(P[v])
    doc, tops, eqs, notes = B.build(src, load_style(a.style) if a.style else None, base, roles, a.after, a.replace, a.clear, a.number, a.gap,
                                    not a.no_keep, a.set or ())
    texts = [E.text(p) for t in tops for p in t.iter(q('hp:p')) if E.text(p).strip()]
    report(out, notes, *finish(doc, out, eqs, texts, a.shots or os.path.join(os.path.dirname(out), '확인용 그림'), notes))


def cmd_fix(a):
    out = out_path(a.out, a.force, a.file)
    doc = E.Doc.open(a.file)
    doc, changes, notes = L.convert(doc, load_style(a.style))
    notes = [f'글 바꿈: {x[1].strip()[:50]}  →  {x[2].strip()[:50]}' for x in changes] + notes
    texts = [E.text(p) for p in doc.paras() if E.text(p).strip()]
    report(out, notes, *finish(doc, out, [], texts, a.shots or os.path.join(os.path.dirname(out), '확인용 그림'), notes))


def cmd_learn(a):
    doc = L.open_example(a.file)
    name = a.name or os.path.splitext(os.path.basename(a.file))[0]
    p = L.learn(doc, name)
    p['page'] = page_of(doc, a.file)
    p['num'] = pdf_num(doc, a.file) if a.file.lower().endswith('.pdf') else B.num_look(doc, E.stems(doc))
    if not p['count']:
        f = B.auto_roles(doc)
        print('"1."처럼 적힌 문항 번호가 없어 배운 문항이 없습니다.' + (' 한글 자동 번호를 쓴 양식입니다. 배울 필요 없이 make 의 --into 로 바로 쓰세요.' if f else ''))
        return
    os.makedirs(HOME, exist_ok=True)
    with open(os.path.join(HOME, re.sub(r'[\\/:*?"<>|]', '_', name) + '.json'), 'w', encoding='utf-8') as f:
        json.dump(p, f, ensure_ascii=False, indent=1)
    describe(p)


def describe(p):
    print(f"서식 '{p['name']}': {p['count']}문항에서 배움")
    for k, (label, opts) in L.LABELS.items():
        v, seen = p['rules'][k], p['seen'].get(k, {})
        say = dict(opts or []).get(v, v)
        mixed = ' / '.join(f'{dict(opts or []).get(s, s)} {n}곳' for s, n in seen.items())
        print(f'  {label}: ' + (f'{say}' if v not in ('', 'keep') else '정하지 않음') + (f'   (예시: {mixed})' if mixed else ''))
    if p.get('num'):
        print(f"  문항 번호: {p['num']['face']} {p['num']['height'] / 100:g}pt{' 굵게' if p['num']['bold'] else ''}")
    print('  모양: ' + ', '.join(f"{n} {'배움' if p[k] else '없음 → 기본 모양'}" for n, k in (('보기 상자', 'box'), ('짧은 선택지', 'short'), ('긴 선택지', 'long'))))
    if pg := p.get('page'):
        print(f"  용지: {pg['width'] / B.MM:.0f}×{pg['height'] / B.MM:.0f}mm, {pg['cols']}단")
    else:
        print('  용지: 정보 없음 (A4 2단). 예시 파일로 learn 을 다시 하면 용지도 배웁니다.')


def cmd_styles(a):
    s = styles()
    if a.name:
        return describe(load_style(a.name))
    for n, f in s.items():
        with open(f, encoding='utf-8') as h:
            o = json.load(h)
        print(f"{n}  ({o.get('count', 0)}문항에서 배움)")
    if not s:
        print('배운 서식이 없습니다. learn 명령으로 예시 시험지를 배우세요.')


def cmd_show(a):
    """문단·표·칸의 번호와 글을 보여 준다. 이 번호를 fill 과 make --roles 에 쓴다."""
    d = L.open_example(a.file)
    pdf = a.file.lower().endswith('.pdf')
    roles = None if pdf else B.auto_roles(d)
    cnt, P = E.stems(d), d.paras()
    if roles:
        print('자동 번호로 된 시험지 양식입니다. 본보기 문단: ' + ', '.join(f'{k}=P{P.index(p)}' for k, p in roles.items()))
    if cnt:
        print(f'번호를 직접 적은 문항: {len(cnt)}개 ({cnt[0][1]}~{cnt[-1][1]}번)')
    if pdf:
        print('(PDF에서 되살린 글입니다. 수식은 내용을 읽을 수 없어 $x$ 로 나옵니다. 내용은 view 로 보세요.)')
    out = F.outline(d)
    if a.question:
        k = next((i for i, (_, n) in enumerate(cnt) if n == a.question), None)
        if k is None:
            raise E.DocError(f'{a.question}번 문항이 없습니다.')
        at = lambda p: next(i for i, x in enumerate(out) if x.startswith(f'P{P.index(p)} '))
        out = out[at(cnt[k][0]):at(cnt[k + 1][0]) if k + 1 < len(cnt) else None]
    print('\n'.join(out))


def cmd_fill(a):
    with open(a.plan, encoding='utf-8-sig') as f:
        try:
            ops = json.load(f)
        except ValueError as e:
            raise E.DocError(f'{a.plan} 이(가) 올바른 JSON이 아닙니다: {e}')
    out = out_path(a.out, a.force, a.file, a.plan)
    doc = E.Doc.open(a.file)
    made, eqs, notes = F.apply(doc, ops, os.path.dirname(os.path.abspath(a.plan)))
    texts = [E.text(p) for p in doc.paras() if E.text(p).strip()]  # 손대지 않은 곳까지 모두 견준다
    notes.insert(0, f'{len(ops)}가지를 고쳤습니다.')
    report(out, notes, *finish(doc, out, eqs, texts, a.shots or os.path.join(os.path.dirname(out), '확인용 그림'), notes, a.file))


def cmd_selftest(a):
    """이 PC의 한글로 짧은 문서를 만들어 본다."""
    d = E.blank('한글 연결 확인')
    d.dirty = True

    def fn(h, tmp):
        p, o, pdf = (os.path.join(tmp, x) for x in ('a.hwpx', 'a.hwp', 'a.pdf'))
        with open(p, 'wb') as f:
            f.write(d.to_bytes())
        if not h.Open(p, 'HWPX', 'forceopen:true'):
            raise E.DocError('설치된 한글이 HWPX 파일을 열지 못합니다. 한글 2020 이상으로 올리거나 최신으로 업데이트해 주세요.')
        if not h.SaveAs(o, 'HWP', '') or not h.SaveAs(pdf, 'PDF', '') or not os.path.getsize(pdf):
            raise E.DocError('한글이 HWP나 PDF로 저장하지 못했습니다.')
        return h.Version
    print(f'준비되었습니다. 한글 {with_hangul(fn)}')


def cmd_view(a):
    pages = {int(x) for x in a.pages.split(',')} if a.pages else None
    stem = os.path.splitext(os.path.basename(a.file))[0]
    if a.file.lower().endswith('.pdf'):
        pics, n = images(a.file, a.out, stem, pages)
    else:
        def fn(h, tmp):
            ext = os.path.splitext(a.file)[1].lower()
            p, pdf = os.path.join(tmp, 'v' + ext), os.path.join(tmp, 'v.pdf')
            shutil.copyfile(a.file, p)
            if not h.Open(p, ext[1:].upper(), 'forceopen:true') or not h.SaveAs(pdf, 'PDF', ''):
                raise E.DocError('한글이 이 파일을 열지 못했습니다.')
            return images(pdf, a.out, stem, pages)
        pics, n = with_hangul(fn)
    print(f'모두 {n}쪽')
    for x in pics:
        print('  ' + x)


def main():
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)

    def cmd(name, fn, h):
        p = sub.add_parser(name, help=h)
        p.set_defaults(fn=fn)
        return p
    p = cmd('fill', cmd_fill, '양식 채우기: 번호로 글·칸·줄·그림 넣기')
    p.add_argument('file')
    p.add_argument('plan', help='고칠 내용 JSON')
    p.add_argument('-o', '--out', required=True)
    p.add_argument('--shots', help='확인용 그림 폴더')
    p.add_argument('--force', action='store_true')
    cmd('selftest', cmd_selftest, '한글이 되는지 확인')
    p = cmd('styles', cmd_styles, '배운 서식 보기')
    p.add_argument('name', nargs='?')
    p = cmd('learn', cmd_learn, '예시 시험지(.hwp .hwpx .pdf)에서 서식 배우기')
    p.add_argument('file')
    p.add_argument('--name')
    p = cmd('show', cmd_show, '파일의 구조와 글을 번호와 함께 보기')
    p.add_argument('file')
    p.add_argument('--question', type=int)
    p = cmd('view', cmd_view, '파일을 그림으로 보기')
    p.add_argument('file')
    p.add_argument('--out', required=True)
    p.add_argument('--pages', help='예: 1,3')
    p = cmd('make', cmd_make, '원고로 한글 파일 만들기')
    p.add_argument('source')
    p.add_argument('-o', '--out', required=True)
    p.add_argument('--style', help='배운 서식 이름')
    p.add_argument('--into', help='문제를 넣을 시험지나 양식 (원본은 바뀌지 않는다)')
    g = p.add_mutually_exclusive_group()
    g.add_argument('--clear', action='store_true', help='양식의 본문을 비우고 채우기 (머리말·쪽 설정은 남는다)')
    g.add_argument('--after', type=int, help='이 번호 문항 뒤에 넣기')
    g.add_argument('--replace', type=int, help='이 번호 문항을 바꾸기')
    p.add_argument('--roles', help='본보기 문단 번호 stem=P0,choice=P1,body=P9,box=P7')
    p.add_argument('--set', nargs=2, action='append', metavar=('찾을글', '바꿀글'), help='양식의 글 바꾸기')
    p.add_argument('--number', type=int, help='첫 문항 번호')
    p.add_argument('--gap', type=int, help='문항 사이 빈 줄 수')
    p.add_argument('--no-keep', action='store_true', help='문항이 단 사이에서 나뉘는 것을 허용')
    p.add_argument('--shots', help='확인용 그림 폴더')
    p.add_argument('--force', action='store_true')
    p = cmd('fix', cmd_fix, '이미 있는 문제 파일을 서식에 맞게 고치기')
    p.add_argument('file')
    p.add_argument('-o', '--out', required=True)
    p.add_argument('--style', required=True)
    p.add_argument('--shots')
    p.add_argument('--force', action='store_true')
    a = ap.parse_args()
    try:
        a.fn(a)
    except E.DocError as e:
        sys.exit(f'오류: {e}')
    except FileNotFoundError as e:
        sys.exit(f'오류: 파일이 없습니다: {e.filename}')


if __name__ == '__main__':
    main()
