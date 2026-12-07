#!/usr/bin/env python3
"""Extract exact anchors and render semantic annotations as optional PDF content."""
import argparse,json,unicodedata,hashlib
from pathlib import Path
import fitz
MODES=['01 原文','02 略读','03 精读','04 研读']
ROLES={'claim':1,'other_claim':1,'reason':2,'other_reason':2,'elaboration':2,'critique':3}

def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFKC',s) if not c.isspace() and unicodedata.category(c) not in ('Co','Cf'))

def chars(page):
    out=[]; lines=[]
    for b in page.get_text('rawdict',sort=False)['blocks']:
        for line in b.get('lines',[]):
            seq=[]; li=len(lines)
            for span in line['spans']:
                for c in span['chars']:
                    for k in norm(c['c']):
                        out.append((k,fitz.Rect(c['bbox']),li)); seq.append(k)
            lines.append(''.join(seq))
    return out,lines

def locate(data,quote,occurrence=None):
    s=''.join(c[0] for c in data); q=norm(quote)
    if not q: raise ValueError('empty anchor')
    starts=[]; k=s.find(q)
    while k>=0:
        starts.append(k); k=s.find(q,k+1)
    if occurrence is None:
        if len(starts)!=1: raise ValueError(f'expected unique anchor, found {len(starts)}: {quote[:55]}')
        pos=starts[0]
    else:
        if not isinstance(occurrence,int) or not 1<=occurrence<=len(starts): raise ValueError('occurrence out of range')
        pos=starts[occurrence-1]
    groups={}
    for _,r,li in data[pos:pos+len(q)]:
        if li in groups: groups[li] |= r
        else: groups[li]=fitz.Rect(r)
    return list(groups.values())

def fingerprint(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def extract(src,out):
    with fitz.open(src) as d:
        pages=[]
        for p in d:
            data,lines=chars(p)
            pages.append({'page':p.number+1,'characters':len(data),'lines':[{ 'line':i+1,'text':v} for i,v in enumerate(lines) if v]})
        Path(out).write_text(json.dumps({'sha256':fingerprint(src),'page_count':len(d),'pages':pages},ensure_ascii=False,indent=2),encoding='utf-8')

def validate_coverage(spec,page_count):
    # A coverage ledger guards against silent truncation; it is not proof of semantic accuracy.
    scope=spec.get('scope','full')
    if scope=='sample':
        if not spec.get('coverage','').strip(): raise ValueError('sample requires explicit coverage description')
        return
    if scope!='full': raise ValueError('scope must be full or sample')
    entries=spec.get('page_review',[])
    if not isinstance(entries,list) or len(entries)!=page_count: raise ValueError('full reading requires review ledger for every physical page')
    if sorted(x.get('page',0) for x in entries)!=list(range(1,page_count+1)): raise ValueError('missing or duplicate page in review ledger')
    for item in entries:
        if item.get('status')!='read_and_reviewed' or not str(item.get('scope','')).strip(): raise ValueError(f'page {item["page"]} not fully reviewed')
        n=sum(m.get('page')==item['page'] for m in spec.get('marks',[]))
        if item.get('marks')!=n: raise ValueError(f'page {item["page"]} mark count mismatch')
        if not n and not str(item.get('no_marks_reason','')).strip(): raise ValueError(f'page {item["page"]} missing explanation for zero marks')

def question_list(value):
    return [value] if isinstance(value,str) else value

def validate_critique_format(mark):
    questions=question_list(mark.get('question'))
    note=mark.get('note')
    if not isinstance(questions,list) or not questions or any(not isinstance(q,str) or not q.strip() or '\n' in q or '\r' in q or q.strip()[-1] not in '？?' or not q.strip()[:-1].strip() for q in questions):
        raise ValueError(f'{mark.get("id")}: critique requires one or more single-line questions ending in question marks')
    if not isinstance(note,str) or not note.strip():
        raise ValueError(f'{mark.get("id")}: critique requires substantive analysis (note)')


def format_questions(value):
    questions=question_list(value)
    if len(questions)==1: return '问题：'+questions[0]
    numbers='一二三四五六七八九十'
    return '\n'.join('问题'+(numbers[i] if i<len(numbers) else str(i+1))+'：'+q for i,q in enumerate(questions))

def validate_critique_review(spec):
    marks={m['id']:m for m in spec.get('marks',[])}
    critiques={i for i,m in marks.items() if m.get('role')=='critique'}
    for i in critiques: validate_critique_format(marks[i])
    approved=spec.get('approved_questions',{})
    if not isinstance(approved,dict): raise ValueError('invalid approved question record')
    for i,qs in approved.items():
        if i not in critiques or not isinstance(qs,list) or question_list(marks[i].get('question'))!=qs:
            raise ValueError(f'{i}: approved question wording/order changed or critique deleted')
    kept={}
    for r in spec.get('critique_review',[]):
        if r.get('disposition')=='drop': continue
        i=r.get('id')
        if r.get('disposition')!='keep' or i in kept or i not in critiques:
            raise ValueError('invalid or duplicate retained critique review')
        claims=r.get('claims',[]); branches=r.get('branches',[])
        if not claims or any(c not in marks or marks[c]['role'] not in ('claim','other_claim') for c in claims):
            raise ValueError(f'{i}: missing or invalid reviewed claims')
        if not branches or not str(r.get('selection','')).strip():
            raise ValueError(f'{i}: missing chain review or selection reason')
        reviewed=set()
        for b in branches:
            ids=b.get('ids',[])
            if not ids or any(x not in marks or marks[x]['role']=='critique' for x in ids) or not str(b.get('chain','')).strip():
                raise ValueError(f'{i}: invalid reviewed branch')
            reviewed.update(ids)
        required={k for k,m in marks.items() if m['role'] in ('reason','other_reason') and set(m.get('targets',[])).intersection(claims)}
        if not required.issubset(reviewed):
            raise ValueError(f'{i}: direct reasons missing from review: {sorted(required-reviewed)}')
        kept[i]=r
    if set(kept)!=critiques:
        raise ValueError('every retained critique requires a complete chain review')


def render(src,plan,out,report,mode=3):
    if Path(src).resolve()==Path(out).resolve(): raise ValueError('never overwrite original')
    spec=json.loads(Path(plan).read_text(encoding='utf-8')); d=fitz.open(src)
    if spec.get('sha256')!=fingerprint(src): raise ValueError('source hash mismatch')
    validate_coverage(spec,len(d))
    validate_critique_review(spec)
    if d.get_ocgs(): raise ValueError('source already has PDF layers; refusing to modify them')
    cache={}; resolved=[]; errors=[]; ids=set()
    for rec in spec['marks']:
        try:
            ident=rec['id']; page=rec['page']; role=rec['role']
            if ident in ids: raise ValueError('duplicate id')
            ids.add(ident)
            if role not in ROLES or not isinstance(page,int) or not 1<=page<=len(d): raise ValueError('invalid role/page')
            if role=='critique' and not rec.get('note','').strip(): raise ValueError('critique requires note')
            if page not in cache: cache[page]=chars(d[page-1])[0]
            rects=locate(cache[page],rec['quote'],rec.get('occurrence'))
            if any(r.is_empty or not d[page-1].rect.contains(r) for r in rects): raise ValueError('invalid bounds')
            resolved.append((rec,rects))
        except Exception as e: errors.append({'id':rec.get('id'),'error':str(e)})
    for rec in spec['marks']:
        for target in rec.get('targets',[]):
            if target not in ids: errors.append({'id':rec.get('id'),'error':f'unknown target {target}'})
    bookmarks=[]
    if not d.get_toc():
        for h in spec.get('headings',[]):
            try:
                p=h['page']; assert 1<=p<=len(d)
                if p not in cache: cache[p]=chars(d[p-1])[0]
                rs=locate(cache[p],h['quote'],h.get('occurrence')); bookmarks.append([h['level'],h['title'],p,rs[0].y0])
            except Exception as e: errors.append({'heading':h,'error':str(e)})
    stats={'source':str(src),'coverage':spec.get('coverage','unspecified'),'page_count':len(d),'marks':len(resolved),'errors':errors,'bookmarks_added':len(bookmarks),'mode':MODES[mode]}
    Path(report).write_text(json.dumps(stats,ensure_ascii=False,indent=2),encoding='utf-8')
    if errors: raise ValueError(f'{len(errors)} unresolved anchors/metadata errors; see {report}')
    ocgs=[d.add_ocg(n,on=i==mode) for i,n in enumerate(MODES)]
    levels={i:d.set_ocmd(ocgs=ocgs[i:],policy='AnyOn') for i in (1,2)}; levels[3]=ocgs[3]
    notes={}
    for rec,rs in resolved:
        p=d[rec['page']-1]; role=rec['role']; oc=levels[ROLES[role]]
        if role in ('claim','other_claim'):
            color=(1,.80,.18) if role=='claim' else (.55,.55,.55)
            for r in rs: p.draw_rect(r,color=None,fill=color,fill_opacity=.22,oc=oc)
        elif role in ('reason','other_reason'):
            color=(.28,.52,.36) if role=='reason' else (.48,.48,.48)
            for r in rs: p.draw_line((r.x0,r.y1-.3),(r.x1,r.y1-.3),color=color,width=.75,oc=oc,dashes=None if role=='reason' else '[2 1] 0')
        elif role=='elaboration':
            # A short bracket at each affected line, not a large mark across unrelated paragraphs.
            for r in rs:
                x=max(1,r.x0-2.2); y0=r.y0+.8; y1=r.y1-.8
                p.draw_polyline([(x+1.6,y0),(x,y0),(x,y1),(x+1.6,y1)],color=(.48,.48,.48),width=.65,oc=oc)
        elif role=='critique':
            r=rs[0]; y=r.y0; x=p.rect.width-28
            used=notes.setdefault(p.number,[])
            while any(abs(y-v)<21 for v in used): y+=22
            if y>p.rect.height-25: raise ValueError('insufficient margin for research annotation')
            used.append(y)
            a=p.add_text_annot((x,y),'【AI研读｜非作者观点】\n'+format_questions(rec['question'])+'\n\n分析：'+rec['note'].strip()+'\n定位：'+rec['id'],icon='Comment')
            a.set_info(title='AI研读',subject=rec['id']); a.set_colors(stroke=(.65,.2,.3)); a.set_oc(oc); a.update()
        # Put source/role explanations in optional sidecar, not on page.
    if bookmarks: d.set_toc(bookmarks)
    d.set_layer(-1,basestate='ON',on=[ocgs[mode]],off=[x for i,x in enumerate(ocgs) if i!=mode],rbgroups=[ocgs]); d.save(out,garbage=3,deflate=True); d.close()

def verify(src,out,report):
    a=fitz.open(src); b=fitz.open(out); ocgs=b.get_ocgs(); byname={v['name']:x for x,v in ocgs.items()}; assert all(m in byname for m in MODES)
    xs=[byname[m] for m in MODES]; assert len(a)==len(b)
    same_text=all(p.get_text()==q.get_text() for p,q in zip(a,b)); assert same_text
    original_hash=[hashlib.sha256(p.get_pixmap().samples).digest() for p in a]
    changes=[]
    for i in range(4):
        b.set_layer(-1,basestate='ON',on=[xs[i]],off=[x for x in xs if x!=xs[i]],rbgroups=[xs]); tmp=fitz.open(stream=b.tobytes(),filetype='pdf')
        changed=[p.number+1 for p in tmp if hashlib.sha256(p.get_pixmap().samples).digest()!=original_hash[p.number]]; changes.append(changed); tmp.close()
    assert not changes[0],f'original mode pixel difference: {changes[0]}'
    result={'page_count':len(a),'text_identical':same_text,'original_mode_pixel_identical':True,'changed_pages_by_mode':dict(zip(MODES,changes)),'bookmarks':len(b.get_toc()),'original_bookmarks_preserved':not a.get_toc() or a.get_toc()==b.get_toc()}
    Path(report).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8'); a.close();b.close()

if __name__=='__main__':
    ap=argparse.ArgumentParser(); sub=ap.add_subparsers(dest='cmd',required=True)
    p=sub.add_parser('extract');p.add_argument('src');p.add_argument('out')
    p=sub.add_parser('render');p.add_argument('src');p.add_argument('plan');p.add_argument('out');p.add_argument('report');p.add_argument('--mode',type=int,choices=range(4),default=3)
    p=sub.add_parser('verify');p.add_argument('src');p.add_argument('out');p.add_argument('report')
    args=ap.parse_args(); kw=vars(args); cmd=kw.pop('cmd');globals()[cmd](**kw)
