"""Isolated, time-limited PDF processing.

Input is JSON on stdin with either "path" (library file) or "pdf" (base64).
Library coordinates are PDF user space [x0,y0,x1,y1] (bottom-left origin, unrotated);
legacy edit ops ('note','highlight') keep normalized top-left rects.
"""
import base64, io, json, math, os, re, subprocess, sys, tempfile
import resource
def limit_resources():
    resource.setrlimit(resource.RLIMIT_CPU, (45, 45))
    resource.setrlimit(resource.RLIMIT_FSIZE, (150*1024**2, 150*1024**2))
    if sys.platform.startswith('linux'):
        resource.setrlimit(resource.RLIMIT_AS, (1536*1024**2, 1536*1024**2))

from pypdf import PdfReader, PdfWriter
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.lib.utils import ImageReader
from ocr_support import require_ocr
pdfmetrics.registerFont(UnicodeCIDFont('HeiseiKakuGo-W5'))

EDIT_PAGES=300
READ_PAGES=3000
DOI_RE=re.compile(r'\b(10\.\d{4,9}/[^\s"<>]+)',re.I)
ARXIV_RE=re.compile(r'arXiv:\s?(\d{4}\.\d{4,5})(v\d+)?',re.I)
# template DOIs left in preprints (ACM: 10.1145/nnnnnnn.nnnnnnn and the acmart sample 10.1145/1122445.1122456)
PLACEHOLDER_DOI=re.compile(r'/(?:.*(?:nnnn|xxxx|0000000))|^10\.1145/1122445\.1122456$',re.I)

def reader(data, limit=EDIT_PAGES):
    r = PdfReader(io.BytesIO(data))
    if r.is_encrypted:
        try: r.decrypt('')
        except Exception: raise ValueError('暗号化PDFには未対応です。')
        if r.is_encrypted and not r.decrypt(''): raise ValueError('暗号化PDFには未対応です。')
    if not 0 < len(r.pages) <= limit: raise ValueError(f'PDFは1〜{limit}ページにしてください。')
    return r

def load(j):
    if 'path' in j:
        with open(j['path'],'rb') as f: return f.read()
    return base64.b64decode(j['pdf'], validate=True)

def document(data):
    try: doc=pdfium.PdfDocument(data)
    except pdfium.PdfiumError: raise ValueError('PDFとして読み込めません。')
    if not 0 < len(doc) <= READ_PAGES: raise ValueError(f'PDFは1〜{READ_PAGES}ページにしてください。')
    return doc

def geometry(page):
    x0,y0,x1,y1=page.get_bbox()
    return {'box':[round(x0,2),round(y0,2),round(x1,2),round(y1,2)],'rot':page.get_rotation()}

def runs(page):
    """Group characters into same-line runs with user-space boxes (for the selectable text layer)."""
    tp=page.get_textpage(); out=[]; cur=None; high=0
    def flush():
        nonlocal cur
        if cur and cur['t'].strip():
            cites=[]
            for m in re.finditer(r'\[(\d{1,4}(?:\s*[,–-]\s*\d{1,4})*)\]',cur['t']):
                boxes=[v for v in cur['boxes'][m.start():m.end()] if v is not None]
                if boxes: cites.append({'labels':m.group(1),'b':[round(min(v[0] for v in boxes),2),round(min(v[1] for v in boxes),2),round(max(v[2] for v in boxes),2),round(max(v[3] for v in boxes),2)]})
            size,rest=cur['sizes'][0],max(cur['sizes'][1:],default=0)
            size=rest if size>1.5*rest else max(size,rest)  # a drop cap does not make the paragraph a heading; small caps keep the capital size
            out.append({'t':cur['t'],'b':[round(v,2) for v in cur['b']],'s':round(size,1),'c':cites,'chars':[[round(v,2) for v in box] if box else None for box in cur['boxes']]})
        cur=None
    for i in range(tp.count_chars()):
        code=pdfium_c.FPDFText_GetUnicode(tp.raw,i) or 32
        if 0xD800<=code<0xDC00: high=code; continue  # UTF-16 pair: box is on the low half
        if 0xDC00<=code<0xE000: code=0x10000+((high-0xD800)<<10)+(code-0xDC00) if high else 0xFFFD
        high=0; ch=chr(code)
        if ch in '\ufffe\u0002': ch='-'
        if ch in '\r\n':
            flush(); continue
        l,b,r,t=tp.get_charbox(i,loose=True)
        if ch.isspace() or r-l<=0 or t-b<=0:
            if cur and not cur['t'].endswith(' '): cur['t']+=' '; cur['boxes'].append(None)
            continue
        size=pdfium_c.FPDFText_GetFontSize(tp.raw,i)
        if size<4: size=max(size,t-b)  # scaled by the text matrix (nominal 1 pt): the glyph box is closer to the real size
        if cur:
            cb=cur['b']; h=min(t-b,cb[3]-cb[1])
            overlap=min(t,cb[3])-max(b,cb[1])
            gap=l-cb[2]; last=cur['boxes'][-1]
            ligature=last is not None and max(abs(l-last[0]),abs(b-last[1]),abs(r-last[2]),abs(t-last[3]))<.01  # "fi" → f and i share one glyph box
            if not ligature and (overlap<.5*h or gap>max(2.5*size,12) or gap<-.5*size): flush()
        if cur:
            cb=cur['b']; cur['b']=[min(cb[0],l),min(cb[1],b),max(cb[2],r),max(cb[3],t)]; cur['t']+=ch; cur['boxes'].append([l,b,r,t]); cur['sizes'].append(size)
        else: cur={'t':ch,'b':[l,b,r,t],'s':size,'sizes':[size],'boxes':[[l,b,r,t]]}
    flush(); tp.close()
    return out

def page_index(r):
    return {p.indirect_reference.idnum:i for i,p in enumerate(r.pages) if p.indirect_reference}

def resolve(dest, r, pages, named):
    """Explicit or named destination -> {'page','top'}."""
    try:
        if hasattr(dest,'get_object'): dest=dest.get_object()
        if isinstance(dest,(str,bytes)) or type(dest).__name__ in ('NameObject','TextStringObject','ByteStringObject'):
            d=named.get(str(dest))
            if d is None: return None
            n=r.get_destination_page_number(d)
            return {'page':n,'top':float(d.top) if d.top is not None else None}
        if isinstance(dest,dict) and '/D' in dest: return resolve(dest['/D'],r,pages,named)
        arr=list(dest); ref=arr[0]
        n=pages.get(ref.idnum) if hasattr(ref,'idnum') else int(ref)
        if n is None: return None
        top=None
        if len(arr)>3 and str(arr[1])=='/XYZ' and arr[3] is not None:
            try: top=float(arr[3])
            except (TypeError,ValueError): top=None
        elif len(arr)>2 and str(arr[1]) in ('/FitH','/FitBH') and arr[2] is not None: top=float(arr[2])
        return {'page':n,'top':top}
    except Exception: return None

def links(data, n):
    """Link annotations on page n: internal destinations and http(s) URIs only."""
    try: r=reader(data,READ_PAGES)
    except Exception: return []
    page=r.pages[n]; out=[]
    annots=page.get('/Annots')
    if not annots: return []
    pages=page_index(r)
    try: named=r.named_destinations
    except Exception: named={}
    for a in annots.get_object()[:500]:
        try:
            a=a.get_object()
            if a.get('/Subtype')!='/Link' or '/Rect' not in a: continue
            rect=[float(v) for v in a['/Rect']]
            rect=[min(rect[0],rect[2]),min(rect[1],rect[3]),max(rect[0],rect[2]),max(rect[1],rect[3])]
            item={'r':[round(v,2) for v in rect]}
            action=a.get('/A'); action=action.get_object() if action else None
            if action and action.get('/S')=='/URI':
                uri=str(action.get('/URI',''))
                if re.match(r'^https?://',uri,re.I): item['uri']=uri[:2000]
                else: continue
            else:
                dest=a.get('/Dest') if '/Dest' in a else (action.get('/D') if action and action.get('/S')=='/GoTo' else None)
                d=resolve(dest,r,pages,named) if dest is not None else None
                if not d: continue
                item['dest']=d
            out.append(item)
        except Exception: continue
    return out

def guess_title(page):
    """Largest-font text in the upper half of page 1."""
    best=[]; top=0
    h=page.get_bbox()[3]
    for run in runs(page):
        if run['b'][1]<h*.35 or len(run['t'].strip())<2: continue
        best.append(run)
    for size in sorted({r['s'] for r in best if r['s']<=96},reverse=True)[:3]:  # larger is a watermark across the page
        if size<12: break
        lines=[r for r in best if size-.6<=r['s']<size+.6]
        lines.sort(key=lambda r:(-r['b'][3],r['b'][0]))
        # the title is one block of lines: same-size figure labels, a thesis author or a journal name stand apart from it
        blocks=[lines[:1]]
        for r in lines[1:]:
            if blocks[-1][-1]['b'][1]-r['b'][3]>1.5*size: blocks.append([])
            blocks[-1].append(r)
        lines=next((b for b in blocks if len(' '.join(r['t'] for r in b).split())>=4),blocks[0])
        title=re.sub(r'\s+',' ',' '.join(r['t'].strip() for r in lines))
        words=title.lower().split()
        if len(words)>=6 and len(set(words))<len(words)/2: continue  # figure labels ("PE PE PE … RF PE"): try the next size
        return title[:400]
    return ''

def clean(t):
    # pdfium marks soft hyphens at line ends with U+FFFE / U+0002
    return re.sub(r'[\ufffe\u0002\u00ad]\r?\n?','',t).replace('\r','')

def analyze(data):
    doc=document(data); pages=[]; texts=[]
    for i in range(len(doc)):
        p=doc[i]; pages.append(geometry(p))
        budget=max(0,30_000_000-sum(map(len,texts)))  # bound JSON returned to the server
        tp=p.get_textpage(); texts.append(clean(tp.get_text_range(errors='replace')[:min(200000,budget)])); tp.close()
    info={}
    try:
        meta=doc.get_metadata_dict()
        info={k:str(meta.get(k,''))[:500] for k in ('Title','Author','Subject','Keywords','CreationDate')}
    except Exception: pass
    head='\n'.join(texts[:2])
    doi=next((d for d in (m.group(1).rstrip('.,;)]') for m in DOI_RE.finditer(head)) if not PLACEHOLDER_DOI.search(d)),'')
    arxiv=ARXIV_RE.search(head)
    return {'pages':pages,'texts':texts,'info':info,'title':guess_title(doc[0]) if len(doc) else '',
            'doi':doi,'arxiv':arxiv.group(1) if arxiv else ''}

def render(doc, n, scale):
    p=doc[n]; w,h=p.get_size()
    if w*h>10_000_000: raise ValueError('ページサイズが大きすぎます。')
    scale=max(.25,min(float(scale),4,math.sqrt(24_000_000/(w*h))))
    return p.render(scale=scale).to_pil()

def annotated(data, notes):
    """Copy with real PDF highlight annotations (editable in other viewers)."""
    from pypdf.annotations import Highlight
    from pypdf.generic import ArrayObject, FloatObject, NameObject, TextStringObject
    r=reader(data,READ_PAGES); out=PdfWriter(clone_from=r)
    for p in out.pages: p.pop(NameObject('/AA'),None)
    for a in notes[:5000]:
        n=int(a['page']); rects=a['rects'][:200]
        if not 0<=n<len(out.pages) or not rects: continue
        quads=[]
        for x0,y0,x1,y1 in rects: quads+=[x0,y1,x1,y1,x0,y0,x1,y0]
        xs=[q[0] for q in rects]+[q[2] for q in rects]; ys=[q[1] for q in rects]+[q[3] for q in rects]
        color=re.sub(r'[^0-9a-fA-F]','',a.get('color','#ffd400'))[:6] or 'ffd400'
        h=Highlight(rect=(min(xs),min(ys),max(xs),max(ys)),quad_points=ArrayObject([FloatObject(v) for v in quads]),highlight_color=color)
        if a.get('comment'): h[NameObject('/Contents')]=TextStringObject(str(a['comment'])[:5000])
        out.add_annotation(n,h)
    out.add_metadata({'/Producer':'Local PDF Workbench'})
    b=io.BytesIO(); out.write(b); return b.getvalue()

def main(j):
    data=load(j); op=j['op']
    if op=='analyze': return analyze(data)
    if op=='outline':
        doc=document(data); entries=[]
        for bm in doc.get_toc(max_depth=8):
            dest=bm.get_dest(); page=dest.get_index() if dest else None
            title=bm.get_title().strip()[:300]
            if title and page is not None and 0 <= page < len(doc):
                entries.append({'title':title,'page':page,'level':bm.level})
            if len(entries)>=1000: break
        return {'entries':entries}
    if op=='textlayer':
        doc=document(data); n=int(j.get('page',0))
        if not 0<=n<len(doc): raise ValueError('ページ範囲が不正です。')
        p=doc[n]; return {**geometry(p),'runs':runs(p),'links':links(data,n)}
    if op=='annotated': return {'pdf':base64.b64encode(annotated(data,j.get('annotations',[]))).decode()}
    if op=='render' and 'scale' in j:
        doc=document(data); n=int(j.get('page',0))
        if not 0<=n<len(doc): raise ValueError('ページ範囲が不正です。')
        b=io.BytesIO(); render(doc,n,j['scale']).save(b,format='PNG'); return {'image':base64.b64encode(b.getvalue()).decode()}
    r=reader(data);
    if op=='info':
        return {'pages':len(r.pages),'sizes':[[float(p.mediabox.width),float(p.mediabox.height)] for p in r.pages]}
    n=int(j.get('page',0))
    if not 0 <= n < len(r.pages): raise ValueError('ページ範囲が不正です。')
    if op in ('render','ocr'):
        executable = require_ocr() if op == 'ocr' else None
        doc=pdfium.PdfDocument(data); p=doc[n]; w,h=p.get_size()
        if w*h>10_000_000: raise ValueError('ページサイズが大きすぎます。')
        pic=p.render(scale=min(2,1600/max(w,h)) if op=='render' else min(3,2400/max(w,h))).to_pil()
        if op=='render':
            b=io.BytesIO(); pic.save(b,format='PNG'); return {'image':base64.b64encode(b.getvalue()).decode()}
        with tempfile.TemporaryDirectory(prefix='pdf-ocr-') as d:
            path=os.path.join(d,'page.png'); pic.save(path)
            result=subprocess.run([executable,path,'stdout','-l','eng+jpn'],capture_output=True,timeout=40,check=True)
            return {'text':result.stdout.decode()[:80000]}
    if op=='text': return {'text': '\n'.join(f'[Page {i+1}]\n{p.extract_text() or ""}' for i,p in enumerate(r.pages))[:80000]}
    out=PdfWriter()
    if op=='merge':
        for doc in [r]+[reader(base64.b64decode(x,validate=True)) for x in j['extra']]:
            for p in doc.pages: out.add_page(p)
        if len(out.pages)>300: raise ValueError('結合後は300ページ以下にしてください。')
    elif op=='select':
        pages=j['pages']
        if not isinstance(pages,list) or not 0<len(pages)<=300: raise ValueError('1〜300ページ選択してください。')
        for i in pages:
            if type(i)!=int or not 0<=i<len(r.pages): raise ValueError('ページ番号が不正です。')
            out.add_page(r.pages[i])
    else:
        for p in r.pages: out.add_page(p)
        p=out.pages[n]
        if op=='rotate': p.rotate(90)
        elif op in ('note','highlight'):
            p.transfer_rotation_to_content()
            w,h=float(p.mediabox.width),float(p.mediabox.height)
            a=j['rect']
            if len(a)!=4 or not all(isinstance(x,(float,int)) and math.isfinite(x) and 0<=x<=1 for x in a): raise ValueError('範囲が不正です。')
            x,y,rw,rh=a
            if x+rw>1.001 or y+rh>1.001: raise ValueError('ページ外です。')
            b=io.BytesIO(); c=canvas.Canvas(b,pagesize=(w,h))
            if op=='highlight':
                c.setFillColorRGB(1,.85,0); c.setFillAlpha(.3); c.rect(x*w,(1-y-rh)*h,rw*w,rh*h,fill=1,stroke=0)
            else:
                c.setFont('HeiseiKakuGo-W5',max(8,min(36,int(j.get('size',14)))))
                for i,line in enumerate(str(j.get('text',''))[:2000].splitlines()): c.drawString(x*w,(1-y)*h-16*(i+1),line)
            c.save(); p.merge_page(PdfReader(b).pages[0])
        elif op=='flatten':
            # Raster export strips active content, attachments, metadata and selectable text.
            out=PdfWriter(); doc=pdfium.PdfDocument(data)
            for i,original in enumerate(r.pages):
                page=doc[i]; w,h=page.get_size()
                if w*h>10_000_000: raise ValueError('ページサイズが大きすぎます。')
                pic=page.render(scale=min(2,2400/max(w,h))).to_pil()
                b=io.BytesIO(); c=canvas.Canvas(b,pagesize=(w,h)); c.drawImage(ImageReader(pic),0,0,w,h); c.save(); out.add_page(PdfReader(b).pages[0])
        else: raise ValueError('未対応の操作です。')
    # Copy page content only; reject active actions and embedded content in output.
    from pypdf.generic import NameObject
    for p in out.pages:
        for k in ['/AA','/Annots']: p.pop(NameObject(k),None)
    out.add_metadata({'/Producer':'Local PDF Workbench'})
    b=io.BytesIO(); out.write(b)
    return {'pdf':base64.b64encode(b.getvalue()).decode()}

if __name__=='__main__':
    limit_resources()
    try: print(json.dumps(main(json.load(sys.stdin)),ensure_ascii=False))
    except Exception as e: print(json.dumps({'error':str(e)[:400]},ensure_ascii=False)); sys.exit(1)
