"""양식 채우기: 문서의 구조를 번호와 함께 보여 주고, 그 번호로 글·칸·줄·그림을 넣는다. 손대지 않은 곳은 그대로 남는다."""
import copy
import os
import re

import build as B
import engine as E
from engine import attr, flow, frag, kid, kids, ln, q

Err = E.DocError
LINE = {'t', 'equation', 'linesegarray'}


# ---------------------------------------------------------------- 구조 보기
def look(doc, p):
    """문단의 겉모습 한 줄: 크기, 굵기, 정렬, 자동 번호"""
    c = doc.char_prs().get(B.base_char(doc, p))
    pr = next((x for x in doc.heads('paraPr') if x.get('id') == p.get('paraPrIDRef')), None)
    al = {'CENTER': '가운데', 'RIGHT': '오른쪽'}.get(attr(kid(pr, 'align'), 'horizontal'), '')
    h = kid(pr, 'heading')
    num = {'BULLET': '글머리표', 'OUTLINE': '자동 번호', 'NUMBER': '자동 번호'}.get(attr(h, 'type'), '')
    s = [f"{int(c.get('height')) / 100:g}pt" if c is not None else '', '굵게' if kid(c, 'bold') is not None else '', al, num]
    return ' '.join(x for x in s if x)


def below(e):
    """e 바로 아래 단계의 표와 글상자·머리말 (더 깊은 것은 빼고)"""
    for c in e:
        if ln(c) == 'tbl':
            yield 'tbl', c
        elif ln(c) == 'subList':
            yield 'sub', c
        else:
            yield from below(c)


def outline(doc):
    paras = {p: i for i, p in enumerate(doc.paras())}
    tables = {t: i for i, t in enumerate(all_tables(doc))}
    out = []

    def show(p, d):
        t = E.text(p, True).replace('\n', '⏎')
        t = re.sub('\ufffc', lambda _: '', t).replace('\u200b', '')
        names = [attr(x, 'name') or '이름 없음' for x in p.iter(q('hp:fieldBegin')) if next(x.iterancestors(q('hp:p'))) is p]
        pics = sum(1 for i in flow(p) if i.k == 'x' and ln(i.n) == 'pic')
        out.append(f"{'  ' * d}P{paras[p]} {t or '(빈 문단)'}   〈{look(doc, p)}〉" + ''.join(f' [누름틀: {n}]' for n in names) + (f' [그림 {pics}]' if pics else ''))
        for r in kids(p, 'run'):
            for k, x in below(r):
                if k == 'tbl':
                    out.append(f"{'  ' * d}  T{tables[x]} 표 {x.get('rowCnt')}줄×{x.get('colCnt')}칸")
                    for tr in kids(x, 'tr'):
                        for tc in kids(tr, 'tc'):
                            a, s = kid(tc, 'cellAddr'), kid(tc, 'cellSpan')
                            span = f" (합친 칸 {s.get('rowSpan')}×{s.get('colSpan')})" if (s.get('rowSpan'), s.get('colSpan')) != ('1', '1') else ''
                            out.append(f"{'  ' * d}    [{a.get('rowAddr')},{a.get('colAddr')}]{span}")
                            for y in kids(kid(tc, 'subList'), 'p'):
                                show(y, d + 3)
                else:
                    up = ln(x.getparent())
                    out.append(f"{'  ' * d}  ({ {'header': '머리말', 'footer': '꼬리말', 'footNote': '각주', 'endNote': '미주'}.get(up, '글상자') })")
                    for y in kids(x, 'p'):
                        show(y, d + 2)
    for n, (_, s) in enumerate(doc.secs):
        if len(doc.secs) > 1:
            out.append(f'── 구역 {n + 1} ──')
        for p in kids(s, 'p'):
            show(p, 0)
    return out


def all_tables(doc):
    return [t for _, s in doc.secs for t in s.iter(q('hp:tbl'))]


# ---------------------------------------------------------------- 고치기
def set_para(D, p, s):
    """문단의 글을 s로 바꾼다. 문단 모양, 글자 모양, 누름틀, 쪽 설정은 남긴다."""
    doc = D.doc
    if any(ln(x) not in LINE | {'ctrl', 'secPr'} for r in kids(p, 'run') for x in r):
        raise Err(f'표나 그림이 든 문단에는 글을 바꿔 쓸 수 없습니다: {E.text(p)[:30]!r}. 안쪽 칸의 문단 번호를 쓰거나 after 로 새 문단을 넣으세요.')
    base = B.base_char(doc, p)
    anchor = None  # 새 글은 누름틀 시작 뒤, 없으면 맨 뒤 조각 다음에
    for r in kids(p, 'run'):
        for x in list(r):
            if ln(x) in LINE:
                r.remove(x)
            elif anchor is None or next(anchor.iter(q('hp:fieldBegin')), None) is None:
                anchor = x
    new = frag(D.runs(s, base))
    if anchor is None:
        for r in kids(p, 'run'):
            p.remove(r)
        for i, r in enumerate(new):
            p.insert(i, r)
        return
    run = anchor.getparent()
    rest = list(anchor.itersiblings())
    if rest:
        tail = frag(f'<hp:run charPrIDRef="{run.get("charPrIDRef")}"/>')[0]
        tail.extend(rest)
        run.addnext(tail)
    for r in reversed(new):
        run.addnext(r)
    for r in kids(p, 'run'):
        if not len(r):
            p.remove(r)


def like_para(D, like, s):
    return frag(D.para(s, like.get('paraPrIDRef'), like.get('styleIDRef'), B.base_char(D.doc, like)))[0]


def write(D, p, s):
    """여러 줄이면 같은 모양의 문단을 이어 붙인다."""
    rows = str(s).split('\n')
    set_para(D, p, rows[0])
    out, at = [p], p
    for x in rows[1:]:
        n = like_para(D, p, x)
        at.addnext(n)
        at = n
        out.append(n)
    return out


def set_cell(D, tc, s):
    ps = kids(kid(tc, 'subList'), 'p')
    ok = [p for p in ps if all(ln(x) in LINE | {'ctrl'} for r in kids(p, 'run') for x in r)]
    if not ok:
        raise Err('표나 그림이 든 칸입니다. 안쪽 문단 번호로 고치세요.')
    host = next((p for p in ok if E.text(p).strip()), ok[0])
    for p in ok:
        if p is not host:
            p.getparent().remove(p)
    return write(D, host, s)


def simple_row(t, r, name):
    """줄 r에 위아래로 합친 칸이 걸려 있으면 복사하거나 지울 수 없다."""
    rows = kids(t, 'tr')
    for tr in rows:
        for tc in kids(tr, 'tc'):
            a, n = int(kid(tc, 'cellAddr').get('rowAddr')), int(kid(tc, 'cellSpan').get('rowSpan'))
            if n > 1 and a <= r < a + n:
                raise Err(f'{name}번째 줄에는 위아래로 합친 칸이 있어 줄을 늘리거나 지울 수 없습니다.')
    return rows[r]


def renumber(t):
    """줄을 넣거나 뺀 뒤 줄 번호를 다시 매긴다. 줄마다 첫 칸의 옛 번호 순서를 따른다."""
    rows = kids(t, 'tr')
    for i, tr in enumerate(rows):
        for tc in kids(tr, 'tc'):
            kid(tc, 'cellAddr').set('rowAddr', str(i))
    t.set('rowCnt', str(len(rows)))
    h = sum(max((int(kid(tc, 'cellSz').get('height')) for tc in kids(tr, 'tc') if kid(tc, 'cellSpan').get('rowSpan') == '1'), default=0) for tr in rows)
    if h:
        kid(t, 'sz').set('height', str(h))


def room(doc, e):
    """e가 놓인 칸이나 단의 너비"""
    c = next(e.iterancestors(q('hp:tc')), None)
    if c is None:
        sec = next((s for _, s in doc.secs if s in list(e.iterancestors())), doc.secs[-1][1])
        return E.col_width(sec)
    m = kid(c, 'cellMargin') if c.get('hasMargin') == '1' else kid(next(c.iterancestors(q('hp:tbl'))), 'inMargin')
    return int(kid(c, 'cellSz').get('width')) - int(attr(m, 'left', 0)) - int(attr(m, 'right', 0))


KEYS = {'text': {'p', 'text'}, 'replace': {'find', 'to'}, 'cell': {'table', 'at', 'text'}, 'rows': {'table', 'row', 'data'}, 'delrows': {'table', 'rows'},
        'insert': {'lines'}, 'delete': {'p'}, 'image': {'path'}, 'table': {'data'}}
MORE = {'replace': {'p', 'all'}, 'insert': {'after', 'before', 'like'}, 'image': {'p', 'after', 'width'}, 'table': {'after', 'like'}}


def strings(x):
    if isinstance(x, (list, tuple)):
        for y in x:
            yield from strings(y)
    elif x is not None:
        yield str(x)


def apply(doc, ops, folder):
    """번호는 모두 고치기 전 문서의 것이다. (새로 쓴 문단들, 알림)"""
    if not isinstance(ops, list) or not ops:
        raise Err('고칠 내용은 [ {"op": …}, … ] 모양의 목록이어야 합니다.')
    P, T, D, made, notes = doc.paras(), all_tables(doc), B.Decor(doc), [], []
    ROWS = [kids(t, 'tr') for t in T]
    CELLS = [{(int(kid(tc, 'cellAddr').get('rowAddr')), int(kid(tc, 'cellAddr').get('colAddr'))): tc for tr in rs for tc in kids(tr, 'tc')} for rs in ROWS]

    def para(i):
        if not isinstance(i, int) or not 0 <= i < len(P):
            raise Err(f'문단 P{i} 이(가) 없습니다. show 로 번호를 확인하세요.')
        if next(P[i].iterancestors(q('hs:sec')), None) is None:
            raise Err(f'문단 P{i} 은(는) 앞에서 이미 지웠습니다.')
        return P[i]

    def table(i):
        if not isinstance(i, int) or not 0 <= i < len(T):
            raise Err(f'표 T{i} 이(가) 없습니다. show 로 번호를 확인하세요.')
        return T[i]

    def row(i, r):
        t = table(i)
        if not isinstance(r, int) or not 0 <= r < len(ROWS[i]):
            raise Err(f'표 T{i}에 {r}번째 줄이 없습니다 (0부터 셉니다).')
        if ROWS[i][r].getparent() is not t:
            raise Err(f'표 T{i}의 {r}번째 줄은 앞에서 이미 지웠습니다.')
        return simple_row(t, kids(t, 'tr').index(ROWS[i][r]), r)

    def cell(i, r, c):
        table(i)
        if (r, c) not in CELLS[i]:
            raise Err(f'표 T{i}에 [{r},{c}] 칸이 없습니다. 합친 칸은 왼쪽 위 번호로 적습니다.')
        row_gone = CELLS[i][r, c].getparent().getparent() is None
        if row_gone:
            raise Err(f'표 T{i}의 [{r},{c}] 칸은 앞에서 이미 지웠습니다.')
        return CELLS[i][r, c]
    for n, o in enumerate(ops, 1):
        op = o.get('op') if isinstance(o, dict) else None
        if op not in KEYS:
            raise Err(f'{n}번째: op 는 {", ".join(KEYS)} 가운데 하나여야 합니다.')
        lack, extra = KEYS[op] - set(o), set(o) - KEYS[op] - MORE.get(op, set()) - {'op'}
        if lack or extra:
            raise Err(f'{n}번째 {op}: ' + (f'{", ".join(lack)} 이(가) 빠졌습니다. ' if lack else '') + (f'모르는 항목: {", ".join(extra)}' if extra else ''))
        try:
            for s in strings([o.get(k) for k in ('text', 'data', 'lines')]):
                B.Source.lint(s)
            if op == 'text':
                made += write(D, para(o['p']), o['text'])
            elif op == 'replace':
                if re.search(r'\$[^$\n]+\$|\*\*|(?<!_)__(?!_)', str(o['to'])):
                    raise Err('replace 의 to 에는 수식이나 꾸밈을 쓸 수 없습니다. text 로 문단 전체를 쓰세요.')
                scope = [para(o['p'])] if 'p' in o else doc.paras()
                k = sum(len(re.findall(re.escape(o['find']), E.text(p))) for p in scope)
                if not o['find'] or not k:
                    raise Err(f'"{o["find"]}" 을(를) 찾지 못했습니다.')
                if k > 1 and not o.get('all'):
                    raise Err(f'"{o["find"]}" 이(가) {k}곳에 있습니다. 문단 번호 p 를 적거나, 모두 바꾸려면 "all": true 를 적으세요.')
                done = B.replace_text(doc, o['find'], str(o['to']), scope)
                if done != k:
                    raise Err(f'"{o["find"]}" 은(는) 표시나 수식으로 끊겨 있어 바꾸지 못했습니다. text 로 문단 전체를 쓰세요.')
                made += [p for p in scope if o['to'] and str(o['to']) in E.text(p)]
            elif op == 'cell':
                made += set_cell(D, cell(o['table'], *o['at']), o['text'])
            elif op == 'rows':
                t = table(o['table'])
                src = row(o['table'], o['row'])
                blank, at = copy.deepcopy(src), src
                for k, vals in enumerate(o['data']):
                    tr = src if not k else copy.deepcopy(blank)
                    cells = kids(tr, 'tc')
                    if len(vals) != len(cells):
                        raise Err(f'이 줄은 {len(cells)}칸인데 값이 {len(vals)}개입니다: {vals}')
                    if k:
                        at.addnext(tr)
                        at = tr
                        for x in tr.iter(q('hp:tbl'), q('hp:pic'), q('hp:equation')):
                            x.set('id', str(E.rid()))
                    for tc, v in zip(cells, vals):
                        if v is not None:
                            made += set_cell(D, tc, v)
                if len(o['data']) > 1:
                    renumber(t)
            elif op == 'delrows':
                t = table(o['table'])
                for tr in [row(o['table'], r) for r in dict.fromkeys(o['rows'])]:
                    t.remove(tr)
                if not kids(t, 'tr'):
                    raise Err('표의 줄을 모두 지울 수는 없습니다.')
                renumber(t)
            elif op == 'delete':
                for i in o['p'] if isinstance(o['p'], list) else [o['p']]:
                    E.delete_para(para(i))
            elif op == 'insert':
                if ('after' in o) == ('before' in o):
                    raise Err('after 와 before 가운데 하나만 적으세요.')
                at = para(o.get('after', o.get('before')))
                like = para(o['like']) if 'like' in o else at
                new = [like_para(D, like, x) for x in o['lines']]
                if 'before' in o and next(at.iter(q('hp:secPr')), None) is not None and at.getparent().index(at) == 0:
                    raise Err('쪽 설정이 든 첫 문단 앞에는 넣을 수 없습니다. 첫 문단을 text 로 바꾸고 after 로 이어 쓰세요.')
                for x in new if 'before' in o else reversed(new):
                    (at.addprevious if 'before' in o else at.addnext)(x)
                made += new
            else:
                if op == 'image' and ('p' in o) == ('after' in o):
                    raise Err('p(그 문단 안에)와 after(그 뒤 새 문단에) 가운데 하나만 적으세요.')
                if op == 'table' and 'after' not in o:
                    raise Err('after 가 빠졌습니다.')
                if 'p' in o:
                    host = para(o['p'])
                    set_para(D, host, '')
                else:
                    host = like_para(D, para(o.get('like', o['after'])), '')
                    para(o['after']).addnext(host)
                w, ch = room(doc, host), B.base_char(doc, host)
                if op == 'image':
                    path = o['path'] if os.path.isabs(o['path']) else os.path.join(folder, o['path'])
                    if not os.path.isfile(path):
                        raise Err(f'그림 파일이 없습니다: {path}')
                    x = B.picture(doc, path, float(o.get('width', w / B.MM)), w, notes)
                else:
                    rows, al = o['data'], ['CENTER'] * len(o['data'][0])
                    if len({len(r) for r in rows}) != 1:
                        raise Err('표의 줄마다 칸 수가 다릅니다.')
                    pid = B.edit_para(doc, host.get('paraPrIDRef'), flat=True, align='CENTER')
                    x = B.table(doc, D, [[str(v) for v in r] for r in rows], al, round(w * .99), ch, (pid, host.get('styleIDRef')), E.Builder(doc, '').box_fill(), notes, True)
                kids(host, 'run')[-1].extend(frag(x))
                made.append(host)
        except (Err, TypeError, ValueError, KeyError, IndexError) as e:
            raise Err(f'{n}번째 {op}: ' + (str(e) if isinstance(e, Err) else f'값의 모양이 맞지 않습니다 ({type(e).__name__}: {e})'))
    cps = doc.char_prs()
    eqs = list(dict.fromkeys(e for p in made for e in p.iter(q('hp:equation')) if e.get('version') == 'Equation Version 60' and e.get('font') == 'HYhwpEQ'))
    for e in eqs:
        e.set('baseUnit', attr(cps.get(e.getparent().get('charPrIDRef')), 'height', '1000'))
    doc.dirty = True
    return made, eqs, notes
