"""Local professor/lab directory. Explicit imports and image downloads only."""
import csv
import hashlib
from html.parser import HTMLParser
import io
import json
import re
import time
import unicodedata
import urllib.parse
import warnings
import metadata
from PIL import Image, ImageOps

SCHEMA = '''
create table if not exists people(
 id integer primary key, identity text unique not null, name text not null,
 university text default '', lab text default '', homepage text default '', personal_url text default '',
 field text default '', keywords text default '[]', priority text default '', summary text default '',
 representative text default '', notes text default '', aliases text default '[]',
 source_url text default '', source_rows text default '[]', created real, updated real);
create table if not exists people_research(person_id integer primary key, terms text not null, source_url text not null, updated real not null);
create table if not exists people_items(person_id integer,item_id integer,primary key(person_id,item_id));
create table if not exists people_images(person_id integer,role text,data blob,mime text,source_url text,page_url text,updated real,
 primary key(person_id,role));
'''
FIELDS = ('name','university','lab','homepage','personal_url','field','keywords','priority','summary','representative','notes','aliases')
SHEET_FIELDS = {'Professor':'name','f':'university','大学':'university','University':'university','Lab URL':'homepage',
 '個人web':'personal_url','主分類':'field','関連キーワード':'keywords','志望度':'priority','メモ':'summary',
 '代表研究':'representative','個人的メモ':'notes'}


def normal(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',str(s)).lower() if c.isalnum())


def safe_url(value):
    value = str(value or '').strip()
    if not value: return ''
    u = urllib.parse.urlsplit(value)
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or len(value)>2000:
        raise ValueError('http(s)のURLを指定してください。')
    return value


def sheet_csv_url(value):
    u = urllib.parse.urlsplit(safe_url(value))
    m = re.fullmatch(r'/spreadsheets/d/([A-Za-z0-9_-]+)/(?:edit|view|export)?/?',u.path)
    if u.hostname != 'docs.google.com' or not m: raise ValueError('Google Sheetsの共有URLを指定してください。')
    q = dict(urllib.parse.parse_qsl(u.fragment)); q.update(urllib.parse.parse_qsl(u.query))
    gid = q.get('gid','0')
    if not gid.isdigit(): raise ValueError('gidが不正です。')
    return f'https://docs.google.com/spreadsheets/d/{m[1]}/export?format=csv&gid={gid}'


class ImageCandidates(HTMLParser):
    def __init__(self, base):
        super().__init__(); self.base=base; self.portraits=[]; self.cover=[]
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag=='img':
            src=a.get('src') or a.get('data-src') or ''
            if src:
                self.portraits.append({'url':urllib.parse.urljoin(self.base,src), 'label':' '.join((a.get('alt',''),a.get('title','')))})
        if tag=='meta' and (a.get('property') or a.get('name')) in ('og:image','twitter:image') and a.get('content'):
            self.cover.append({'url':urllib.parse.urljoin(self.base,a['content']), 'label':'研究室・公式ページの画像'})


def portrait_matches(name, candidate):
    # Need two meaningful name components; never use a generic group/student image as a portrait.
    parts=[normal(p) for p in name.replace('-','').split() if len(normal(p))>=3]
    if len(parts)<2: return False
    text=normal(candidate.get('label','')+' '+urllib.parse.unquote(urllib.parse.urlsplit(candidate['url']).path.rsplit('/',1)[-1]))
    return parts[0] in text and parts[-1] in text


def image_bytes(data):
    if len(data)>6*1024*1024: raise ValueError('画像は6MB以下にしてください。')
    with warnings.catch_warnings():
        warnings.simplefilter('error',Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as image:
            if image.width*image.height>12_000_000: raise ValueError('画像の解像度が大きすぎます。')
            if image.format not in ('JPEG','PNG','WEBP','GIF'): raise ValueError('JPEG/PNG/WebP/GIF画像を指定してください。')
            image=ImageOps.exif_transpose(image).convert('RGB'); image.thumbnail((1000,1000))
            out=io.BytesIO(); image.save(out,format='JPEG',quality=88)
    return out.getvalue()


# Recognizable research areas, deliberately bounded to avoid treating navigation as topics.
RESEARCH_TERMS = {
 'コンピュータアーキテクチャ': r'computer architecture|microarchitecture',
 'CGRA・再構成可能計算': r'coarse.grained reconfigurable|\bcgra\b|reconfigurable computing',
 '機械学習・AI': r'machine learning|deep learning|artificial intelligence|neural network',
 'AIアクセラレータ': r'(?:machine learning|neural|\bai\b|deep learning).{0,40}accelerat|accelerat.{0,40}(?:machine learning|neural|\bai\b)',
 '集積回路・VLSI': r'integrated circuits?|\bvlsi\b',
 '低消費電力回路': r'low.power|energy.efficient|ultra.low.power',
 'EDA・設計自動化': r'electronic design automation|design automation|\beda\b',
 'ハードウェアセキュリティ': r'hardware security|secure hardware|security of (?:integrated|hardware)',
 '組込み・エッジコンピューティング': r'embedded systems?|edge computing|intermittent computing',
 '通信・無線': r'wireless|radio.frequency|\brf circuits?',
 'フォトニクス': r'photonics|photonic',
 'センサ・バイオ': r'biosens|biomedical|sensor',
 'メモリ・インメモリ計算': r'in.memory comput|compute.in.memory|memory systems?',
 'プロセッサ・SoC': r'processors?|system.on.chip|\bsoc\b',
 'ロボティクス': r'robotics|robots?',
}
class ResearchText(HTMLParser):
    def __init__(self): super().__init__(); self.parts=[]; self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','nav','footer','header'): self.hidden+=1
        if tag=='meta' and not self.hidden:
            a=dict(attrs)
            if a.get('name','').lower()=='description' or a.get('property','').lower()=='og:description': self.parts.append(a.get('content',''))
    def handle_endtag(self,tag):
        if tag in ('script','style','nav','footer','header') and self.hidden: self.hidden-=1
    def handle_data(self,data):
        if not self.hidden: self.parts.append(data)

def research_terms(text):
    return [label for label, pattern in RESEARCH_TERMS.items() if re.search(pattern, text, re.I)]


class Directory:
    def __init__(self, lib): self.lib=lib
    def _decode(self,row):
        for k in ('keywords','aliases','source_rows'): row[k]=json.loads(row[k] or '[]')
        return row
    def get(self,pid):
        rows=self.lib.q('select * from people where id=?',(int(pid),))
        if not rows: raise KeyError('教授・研究室が見つかりません。')
        p=self._decode(rows[0]); p['images']=self.lib.q('select role,source_url,page_url,updated from people_images where person_id=?',(pid,))
        p['research']=self.lib.q('select terms,source_url,updated from people_research where person_id=?',(pid,))
        if p['research']: p['research'][0]['terms']=json.loads(p['research'][0]['terms'])
        p['papers']=self.papers(p)
        return p
    def papers(self,p):
        from library import norm_author
        names=[p['name'],*p['aliases']]; full={normal(n) for n in names}; abbreviated={norm_author(n) for n in names}
        confirmed={r['item_id'] for r in self.lib.q('select item_id from people_items where person_id=?',(p['id'],))}
        matches={}
        for c in self.lib.q('select c.item_id,c.name,c.norm from creators c join items i on i.id=c.item_id where i.deleted=0'):
            if normal(c['name']) in full: matches[c['item_id']]='full_name'
            elif c['norm'] in abbreviated and c['item_id'] not in matches: matches[c['item_id']]='initials'
        ids=confirmed|matches.keys()
        if not ids: return []
        marks=','.join('?' for _ in ids)
        rows=self.lib.q(f'select id,title,year,file from items where deleted=0 and id in ({marks}) order by year desc,title',list(ids))
        for row in rows:
            row['has_file']=bool(row.pop('file',None)); row['match']='confirmed' if row['id'] in confirmed else matches[row['id']]
        return rows
    def for_item(self,iid):
        """People who may be authors of one paper, with the same rules as papers(): confirmed link, full name, then surname+initial."""
        from library import norm_author
        creators=self.lib.q('select name,norm from creators where item_id=?',(int(iid),))
        full={normal(c['name']) for c in creators}-{''}; abbreviated={c['norm'] for c in creators}-{''}
        confirmed={r['person_id'] for r in self.lib.q('select person_id from people_items where item_id=?',(int(iid),))}
        out=[]
        for p in self.lib.q('select id,name,university,lab,aliases from people order by name'):
            names=[n for n in [p['name'],*json.loads(p['aliases'] or '[]')] if n]
            if p['id'] in confirmed: match='confirmed'
            elif any(normal(n) in full for n in names): match='full_name'
            elif any(norm_author(n) in abbreviated for n in names): match='initials'
            else: continue
            # which author strings of this paper stand for the person, so the UI can tell the rest apart
            authors=list(dict.fromkeys(c['name'] for c in creators if any(normal(n)==normal(c['name']) or norm_author(n)==c['norm'] for n in names)))
            out.append({'id':p['id'],'name':p['name'],'university':p['university'],'lab':p['lab'],'match':match,'authors':authors})
        rank={'confirmed':0,'full_name':1,'initials':2}
        return sorted(out,key=lambda p:rank[p['match']])
    def list(self):
        rows=self.lib.q('select * from people order by university,name')
        # Compute candidate counts once from the creator index, not by reading PDFs.
        from library import norm_author
        by_norm={}; by_full={}
        for c in self.lib.q('select distinct c.item_id,c.name,c.norm from creators c join items i on i.id=c.item_id where i.deleted=0'):
            by_norm.setdefault(c['norm'],set()).add(c['item_id']); by_full.setdefault(normal(c['name']),set()).add(c['item_id'])
        manual={}; images={}; research={r['person_id']:json.loads(r['terms']) for r in self.lib.q('select person_id,terms from people_research')}
        for r in self.lib.q('select p.person_id,p.item_id from people_items p join items i on i.id=p.item_id where i.deleted=0'): manual.setdefault(r['person_id'],set()).add(r['item_id'])
        for r in self.lib.q('select person_id,role from people_images'): images.setdefault(r['person_id'],[]).append(r['role'])
        for row in rows:
            self._decode(row); candidates=set()
            for n in [row['name'],*row['aliases']]: candidates|=by_norm.get(norm_author(n),set())|by_full.get(normal(n),set())
            row['paper_count']=len(candidates|manual.get(row['id'],set())); row['confirmed_count']=len(manual.get(row['id'],set()))
            row['research_terms']=research.get(row['id'],[]); row['image_roles']=images.get(row['id'],[]); row.pop('source_rows',None)
        return rows
    def save(self,fields,pid=None):
        if not isinstance(fields,dict): raise ValueError('プロフィールが不正です。')
        if pid is not None:
            old=self.get(pid); values={k:old[k] for k in FIELDS}; values.update({k:v for k,v in fields.items() if k in FIELDS})
        else: values={k:fields.get(k,[] if k in ('keywords','aliases') else '') for k in FIELDS}
        for key in FIELDS:
            if key in ('keywords','aliases'):
                v=values[key]
                if isinstance(v,str): v=[s.strip() for s in re.split('[;；,、\n]',v) if s.strip()]
                if not isinstance(v,list) or len(v)>100: raise ValueError('キーワード・別名が不正です。')
                values[key]=json.dumps(list(dict.fromkeys(str(s).strip()[:200] for s in v if str(s).strip())),ensure_ascii=False)
            else: values[key]=str(values[key] or '').strip()[:(20000 if key in ('notes','summary','representative') else 2000)]
        if not values['name']: raise ValueError('教授名を入力してください。')
        for key in ('homepage','personal_url'): values[key]=safe_url(values[key])
        identity=normal(values['name'])+'|'+normal(re.sub(r'\([^)]*\)','',values['university']))
        now=time.time()
        with self.lib.lock,self.lib.db:
            if pid is None:
                row=self.lib.db.execute('select id from people where identity=?',(identity,)).fetchone()
                if row: return int(row[0])
                pid=self.lib.db.execute('insert into people(identity,name,created,updated) values(?,?,?,?)',(identity,values['name'],now,now)).lastrowid
            self.lib.db.execute('update people set '+','.join(k+'=?' for k in FIELDS)+',identity=?,updated=? where id=?', [values[k] for k in FIELDS]+[identity,now,int(pid)])
        return int(pid)
    def import_csv(self,text,source=''):
        if not isinstance(text,str) or len(text)>2_000_000: raise ValueError('CSVは2MB以下にしてください。')
        rows=list(csv.DictReader(io.StringIO(text.lstrip('\ufeff'))))
        if len(rows)>500 or not rows or 'Professor' not in rows[0]: raise ValueError('Professor列のある500行以下のCSVを指定してください。')
        report={'rows':0,'created':0,'merged':0,'errors':[],'ids':[]}
        for number,raw in enumerate(rows,2):
            if not (raw.get('Professor') or '').strip(): continue
            try:
                fields={v:raw.get(k,'') or '' for k,v in SHEET_FIELDS.items() if k in raw}
                identity=normal(fields['name'])+'|'+normal(re.sub(r'\([^)]*\)','',fields.get('university','')))
                existing=self.lib.q('select id from people where identity=?',(identity,))
                if existing:
                    old=self.get(existing[0]['id']); fields={k:(old[k] if old[k] else v) for k,v in fields.items()}; pid=self.save(fields,old['id']); report['merged']+=1
                else: pid=self.save(fields); report['created']+=1
                p=self.get(pid); original={'row':number,'cells':raw}
                if original not in p['source_rows']: p['source_rows'].append(original)
                self.lib.x('update people set source_url=?,source_rows=? where id=?',(source,json.dumps(p['source_rows'],ensure_ascii=False),pid))
                report['ids'].append(pid);report['rows']+=1
            except (ValueError,KeyError) as e: report['errors'].append({'row':number,'name':raw.get('Professor',''),'error':str(e)})
        report['ids']=list(dict.fromkeys(report['ids']))
        return report
    def link(self,pid,iid,linked=True):
        self.get(pid);self.lib.item(int(iid))
        if linked: self.lib.x('insert or ignore into people_items values(?,?)',(int(pid),int(iid)))
        else:self.lib.x('delete from people_items where person_id=? and item_id=?',(int(pid),int(iid)))
        return self.get(pid)
    def image(self,pid,role):
        rows=self.lib.q('select data,mime from people_images where person_id=? and role=?',(int(pid),role))
        if not rows: raise KeyError('画像が未登録です。')
        return rows[0]
    def store_image(self,pid,role,data,source='',page=''):
        self.get(pid)
        if role not in ('portrait','lab'): raise ValueError('画像の種類が不正です。')
        image=image_bytes(data)
        self.lib.x('insert or replace into people_images values(?,?,?,?,?,?,?)',(int(pid),role,image,'image/jpeg',source,page,time.time()))
        return {'role':role,'bytes':len(image)}
    def fetch_research(self,pid):
        p=self.get(pid); errors=[]
        for url in dict.fromkeys(u for u in (p['homepage'],p['personal_url']) if u):
            try:
                data,kind,final=metadata.fetch(url,limit=2*1024*1024,accept='text/html',timeout=15)
                if 'html' not in kind: continue
                parser=ResearchText();parser.feed(data.decode('utf-8','replace'))
                terms=research_terms(' '.join(parser.parts))
                if not terms: continue
                self.lib.x('insert or replace into people_research values(?,?,?,?)',(int(pid),json.dumps(terms,ensure_ascii=False),final,time.time()))
                return {'terms':terms,'source_url':final}
            except Exception as e: errors.append(str(e)[:180])
        raise ValueError('研究テーマを抽出できませんでした。登録URLや公式ページを確認してください。')
    def fetch_images(self,pid,only_missing=True):
        p=self.get(pid); existing={i['role'] for i in p['images']}; errors=[]; saved=[]
        pages=list(dict.fromkeys(u for u in (p['personal_url'],p['homepage']) if u))
        for url in pages[:2]:
            try:
                data,kind,final=metadata.fetch(url,limit=2*1024*1024,accept='text/html',timeout=15)
                if 'html' not in kind: raise ValueError('HTMLページではありません。')
                parser=ImageCandidates(final);parser.feed(data.decode('utf-8','replace'))
                candidates=[]
                if not only_missing or 'portrait' not in existing:
                    candidates += [('portrait',c) for c in parser.portraits if portrait_matches(p['name'],c)][:3]
                if not only_missing or 'lab' not in existing:
                    # A page image is a visual cue, not a claim that it depicts the professor.
                    candidates += [('lab',c) for c in parser.cover[:1]]
                for role,candidate in candidates:
                    if role in existing and only_missing: continue
                    try:
                        image,_,image_url=metadata.fetch(safe_url(candidate['url']),limit=6*1024*1024,accept='image/*',timeout=15)
                        self.store_image(pid,role,image,image_url,final);existing.add(role);saved.append(role)
                    except Exception as e: errors.append(str(e)[:180])
            except Exception as e: errors.append(str(e)[:180])
            if 'portrait' in existing and 'lab' in existing: break
        return {'saved':saved,'errors':errors,'message':'本人名と画像の説明・URLが対応する顔写真だけを自動保存。確認できない写真はアップロードで登録できます。'}
