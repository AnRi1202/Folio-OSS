"""Loopback-only reference manager server. Library data lives in PDF_WORKBENCH_DATA (default ~/.local/share/folio)."""
import argparse, base64, html, json, mimetypes, os, re, secrets, subprocess, sys, tempfile, threading, time, urllib.error, urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ai, chat_tools, classifier, metadata, people, reading
from library import Library, COLORS, norm_text, printed_reference, same_entry

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / 'static'
TOKEN = secrets.token_urlsafe(32)
LIMIT = 90 * 1024 * 1024
UPLOAD_LIMIT = 200 * 1024 * 1024
RESEARCH = Path(os.environ.get('PDF_WORKBENCH_RESEARCH') or Path.home() / 'research')  # imozuru の調べもの（取得待ちを読むだけ）
WORKERS = threading.BoundedSemaphore(4)
LAN_HOST = ''  # --lan のときだけ入る、このPCのLAN側IP。ここからのHost/Originも許可する
LIB = None
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; connect-src 'self'; "
       "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
       "require-trusted-types-for 'script'; trusted-types md")
SECURITY_HEADERS = {'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'Cross-Origin-Resource-Policy': 'same-origin',
                    'Cross-Origin-Opener-Policy': 'same-origin', 'X-Frame-Options': 'DENY', 'Content-Security-Policy': CSP,
                    'Permissions-Policy': 'camera=(), microphone=(self), geolocation=(), usb=(), serial=(), bluetooth=()'}


def library():
    global LIB
    if LIB is None: LIB = Library(os.environ.get('PDF_WORKBENCH_DATA') or Path.home() / '.local/share/folio')
    return LIB


def infer_outline(pages):
    """Conservative heading candidates from extracted page text; page positions are estimates."""
    entries = []
    numbered = re.compile(r'^((?:[IVX]{1,6}\.|\d{1,2}(?:\.\d{1,2}){0,3}\.?)\s+)([A-Za-z][A-Za-z0-9 ,:;()&/\-–]{2,95})$')
    named = re.compile(r'^(abstract|introduction|background|related work|methodology|conclusions?|references|acknowledg(?:e)?ments?)$', re.I)
    for page, text in enumerate(pages):
        for line in text.splitlines():
            line = re.sub(r'\s+', ' ', line).strip()
            match = numbered.fullmatch(line)
            if not (match or named.fullmatch(line)): continue
            if line.endswith(('.', ',', ';')) or len(line.split()) > 12: continue
            level = min(3, match.group(1).strip().rstrip('.').count('.')) if match else 0
            entries.append({'title': line, 'page': page, 'level': level})
            if len(entries) >= 300: return entries
    return entries


def atomic_write(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix='.part')
    with os.fdopen(fd, 'wb') as f: f.write(data)
    os.replace(tmp, path)


def process(j, timeout=55):
    with WORKERS:
        result = subprocess.run([sys.executable, str(ROOT / 'worker.py')], input=json.dumps(j), text=True, capture_output=True, timeout=timeout)
    try: out = json.loads(result.stdout)
    except ValueError: raise ValueError('PDF処理が終了しました。ファイルサイズや形式を確認してください。')
    if 'error' in out: raise ValueError(out['error'])
    return out


def text_layer(lib, item, page):
    path = lib.path(item)
    if not path or not path.exists(): raise ValueError('PDFファイルがありません。')
    cache = lib.cache / str(item['id']); cache.mkdir(exist_ok=True)
    target = cache / f't3-{page}.json'
    if not target.exists():
        result = process({'op': 'textlayer', 'path': str(path), 'page': page})
        atomic_write(target, json.dumps(result, ensure_ascii=False).encode())
        return result
    return json.loads(target.read_text())


def printed_refs(lib, item, labels, page=''):
    """Reference-list entries for clicked citation labels as printed in the PDF. The stored refs can come from Crossref,
    whose order may differ from the PDF numbering; 'same' tells whether the stored ref of that label matches the print.
    Looks at the link destination page first, then pages whose text has the label from the end (at most 4 pages)."""
    texts = lib.page_texts(item['id']); stored = {}
    for r in lib.q('select label,raw from refs where item_id=? order by pos', (item['id'],)): stored.setdefault(r['label'], r['raw'])
    out = []
    for label in list(dict.fromkeys(re.findall(r'\d{1,4}', labels)))[:30]:
        mark = re.compile(r'\[\s*(?:%s)\s*\]' % (label + '|l' if label == '1' else label))
        pages = [int(page)] if page.isdigit() else []
        pages += [n for n in range(len(texts) - 1, -1, -1) if mark.search(texts[n])]
        for n in list(dict.fromkeys(pages))[:4]:
            try: hit = printed_reference(text_layer(lib, item, n), label)
            except ValueError: continue
            if hit:
                out.append({**hit, 'page': n, 'same': same_entry(stored.get(label, ''), hit['text'])})
                break
    return out


# ---------- import pipeline
def meta_from_analysis(a, name):
    info = a.get('info') or {}
    title = a.get('title') or ''
    doc_title = info.get('Title', '').strip()
    if doc_title and not re.search(r'microsoft word|untitled|\.(docx?|tex|pdf|dvi)$', doc_title, re.I) and len(doc_title) > 8: title = title or doc_title
    venue = ''
    # IEEE Xplore writes 'Title - Venue, 1997. Proceedings., …' into docinfo Title; keep the venue (and its year) apart
    m = re.fullmatch(r'(.{8,}?) - (.*\b(?:Proceedings|Symposium|Conference|Workshop|Transactions|Journal|Letters|Magazine)\b.*)', title)
    if m and title == doc_title: title, venue = m.group(1).strip(), m.group(2).strip()
    title = title or re.sub(r'[_-]+', ' ', Path(name).stem)
    # docinfo Author is often a username or publisher; keep only person-like "First Last" names
    authors = [s.strip() for s in re.split(r';|,| and ', info.get('Author', ''))]
    authors = [s for s in authors if re.fullmatch(r"[A-Z][\w.'-]*(?: [A-Z][\w.'-]*){1,3}", s) and not re.search(r'IEEE|Inc|Corp|Press|Society|Instruments|University', s)]
    year = re.search(r'\b(?:19|20)\d{2}\b', venue) or re.search(r'(19|20)\d{2}', info.get('CreationDate', ''))
    return {'title': title, 'authors': authors, 'year': year.group(0) if year else '', 'venue': venue, 'doi': a.get('doi', ''), 'arxiv': a.get('arxiv', '')}


def patient(call, waits=(3, 10)):
    """Repeat a lookup after HTTP 429/503: import-research adds a topic's PDFs back to back and hits the arXiv/Crossref rate limits."""
    for wait in (*waits, None):
        try: return call()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or wait is None: raise
            time.sleep(wait)


def lookup_meta(meta, page1=''):
    """Crossref/arXiv enrich; returns (meta, refs, message). The DOI first, then the arXiv ID (a DOI printed in a preprint can
    be wrong). Without either (old IEEE PDFs print none) an OpenAlex title search, accepted only for the same title, and then
    the first lines of page 1 (page1) as a title, accepted only when the found title is printed there.
    An identifier read from the PDF can belong to a cited work (a DOI in the reference list on page 2, a DOI cut at a line
    break naming the whole proceedings): its record is used only when its title matches the PDF title or starts near the top of
    page 1 (own titles start within ~530 normalized characters; cited titles in a page-1 reference list or ACM's reference
    format block sit further down), and otherwise the identifier is dropped (it would also make the import a duplicate of that work)."""
    printed = norm_text(page1)
    def own(found):
        at = printed.find(norm_text(found.get('title'))) if found.get('title') else -1
        return not printed or 0 <= at <= 800 or metadata.same_title(meta.get('title'), found.get('title'))
    message = ''
    for key, get in (('doi', metadata.crossref), ('arxiv', lambda aid: (metadata.arxiv(aid), []))):
        ident = meta.get(key)
        if not ident: continue
        try: found, refs = patient(lambda: get(ident))
        except Exception as e:
            message = message or f'メタデータ取得に失敗: {str(e)[:120]}'; continue
        if own(found): return {**meta, **{k: v for k, v in found.items() if v}}, refs, ''
        meta = {**meta, key: ''}; message = message or f'PDFにあった {ident} は別の文献を指していたため使いませんでした。'
    merged = lambda found: {**meta, **{k: v for k, v in found.items() if v}}
    try:
        hit = metadata.openalex_by_title(meta.get('title') or '')
        if hit and (hit.get('doi') or hit.get('arxiv')):
            found, refs, _ = patient(lambda: metadata.resolve(hit['doi'] or hit['arxiv']))
            if metadata.same_title(meta.get('title'), found.get('title')): return merged(found), refs, ''
        hit = metadata.openalex_by_first_lines(page1) if page1 else None
        if hit:
            if hit.get('doi') or hit.get('arxiv'):
                found, refs, _ = patient(lambda: metadata.resolve(hit['doi'] or hit['arxiv']))
                if metadata.same_title(hit['title'], found.get('title')): return merged(found), refs, ''
            return {**meta, 'title': hit['title']}, [], ''
    except Exception as e: message = message or f'メタデータ取得に失敗: {str(e)[:120]}'
    return meta, [], message


def auto_classify(lib, item_id, extra_paths=()):
    """Rule-based 分野 filing and 種類 tag after a new import. Additive, offline, never raises on new items."""
    try: return classifier.assign(lib, lib.item(item_id), extra_paths)
    except Exception: return []


def import_pdf(data, name='document.pdf', lookup=False, meta=None, refs=None, collections=(), auto_classify_on=True):
    lib = library()
    if not data.startswith(b'%PDF') and b'%PDF' not in data[:1024]: raise ValueError(f'{name}: PDFではありません。')
    with tempfile.NamedTemporaryFile(dir=lib.cache, suffix='.pdf', delete=False) as f: f.write(data); tmp = f.name
    try: a = process({'op': 'analyze', 'path': tmp}, timeout=120)
    finally: os.unlink(tmp)
    m = {**meta_from_analysis(a, name), **{k: v for k, v in (meta or {}).items() if v}}
    message = ''
    if lookup and not refs: m, refs, message = lookup_meta(m, (a.get('texts') or [''])[0][:3000])
    item_id, created = lib.create(m, data, a)
    if created:
        if refs and len(lib.q('select id from refs where item_id=?', (item_id,))) < 3: lib.set_refs(item_id, refs)
        for c in collections: lib.file_into(c, [item_id])
        if m.get('note'): lib.update(item_id, {'note': m['note']})
        if auto_classify_on:
            names = [r['name'] for c in collections for r in lib.q('select name from collections where id=?', (int(c),))]
            auto_classify(lib, item_id, [name, *names])
    return item_id, created, message


PREFETCH_CITING = False  # main() turns it on; tests and CLIs never reach OpenAlex on import


def fetch_citing_works(lib, item_id, work_id=''):
    """Look up later works citing an item on OpenAlex and save the result. A failed request is not saved (retried next time)."""
    it = lib.item(item_id)
    if it['deleted']: raise KeyError('アイテムが見つかりません。')
    try: data = metadata.citing_works(it.get('title') or '', it.get('doi') or '', work_id)
    except ValueError as e:
        if work_id: raise
        data = {'status': 'no_match', 'items': [], 'matched': {}, 'error': str(e)}  # e.g. a title too short to match
    return data if data.get('status') == 'api_error' else lib.save_citing_works(item_id, data)


def prefetch_citing_works(item_id):
    """A paper added from the screen gets its citing works looked up in the background, ready when the panel opens."""
    if not PREFETCH_CITING: return
    def run():
        try: fetch_citing_works(library(), item_id)
        except Exception: pass
    threading.Thread(target=run, daemon=True).start()


def import_summary(meta, refs, pdf_url, b):
    """Fetch a PDF from a URL into memory only and keep its summary (summarize_pdf), not the PDF."""
    consent(b); lib = library()
    if meta.get('doi') and (dup := lib.find_duplicate(doi=meta['doi'])): return {'id': dup, 'created': False}
    if not pdf_url and meta.get('doi'):
        try: pdf_url = metadata.openalex_pdf(meta['doi'])
        except Exception: pdf_url = ''
    if not pdf_url: raise ValueError('要約するには PDF の URL か arXiv ID が必要です（この DOI からは公開 PDF が見つかりませんでした）。')
    if (same := lib.q('select id from items where url=? and deleted=0', (pdf_url,))): return {'id': same[0]['id'], 'created': False}
    data, _, _ = metadata.fetch(pdf_url, limit=UPLOAD_LIMIT, accept='application/pdf', timeout=90)
    if not data.startswith(b'%PDF'): raise ValueError('URLからPDFを取得できませんでした（ログインが必要なページの可能性）。')
    return summarize_pdf(data, Path(urllib.parse.urlsplit(pdf_url).path).name or 'download.pdf', {**meta, 'url': meta.get('url') or pdf_url}, refs,
                         b.get('collections', []), bool(b.get('lookup', True)) and not meta.get('title'), ((meta.get('extra') or {}).get('pdf_source') or {}).get('url') or pdf_url)


def summarize_pdf(data, name, meta, refs, collections, lookup, source):
    """Analyze PDF bytes via a temp file, summarize with the local AI, keep bibliographic data + summary (note), not the PDF."""
    lib = library()
    if not data.startswith(b'%PDF') and b'%PDF' not in data[:1024]: raise ValueError(f'{name}: PDFではありません。')
    with tempfile.NamedTemporaryFile(dir=lib.cache, suffix='.pdf', delete=False) as f: f.write(data); tmp = f.name
    try: a = process({'op': 'analyze', 'path': tmp}, timeout=120)
    finally: os.unlink(tmp)
    m = {**meta_from_analysis(a, name), **{k: v for k, v in meta.items() if v}}
    message = ''
    if lookup: m, refs, message = lookup_meta(m, (a.get('texts') or [''])[0][:3000])
    dup = lib.find_duplicate(doi=m['doi']) if m.get('doi') else None
    if not dup and m.get('arxiv'): dup = next((r['id'] for r in lib.q('select id from items where arxiv=? and deleted=0', (m['arxiv'],))), None)
    if dup: return {'id': dup, 'created': False}
    cfg = ai.config()
    head = {'title': m.get('title') or '', 'authors': m.get('authors') or [], 'year': m.get('year') or ''}
    summary = ai.complete(ai.summary_prompt(head, a['texts'], cfg['context_chars']), 1500).strip()
    if not summary: raise ValueError('AIの要約が空でした。もう一度お試しください。')
    item_id, created = lib.create(m)
    if not created: return {'id': item_id, 'created': False}
    lib.update(item_id, {'note': f'AI要約（{cfg["model"]}・{time.strftime("%Y-%m-%d")}。PDFは保存していません。元: {source}）\n\n{summary}'})
    # Small derived data only (no page text): topic terms keep 関連 working, references feed the citation map.
    lib.index_topics(item_id, a['texts'])
    if refs: lib.set_refs(item_id, refs)
    else: lib.parse_refs(item_id, a['texts'])
    for c in collections: lib.file_into(int(c), [item_id])
    auto_classify(lib, item_id, [name])
    return {'id': item_id, 'created': True, 'message': '要約をノートに保存しました（PDFは保存していません）。' + (' ' + message if message else '')}


def wanted_entries(lib, root=None):
    """取得待ち: <research>/<話題>/wanted.jsonl（imozuru の wanted.py が書く）。読むだけ。同じ DOI・URL がライブラリにあれば item_id。"""
    out = []
    for path in sorted((root or RESEARCH).glob('*/wanted.jsonl')):
        if path.is_symlink() or path.parent.name.startswith('.'): continue
        try: lines = path.read_text(encoding='utf-8', errors='replace').splitlines()[:5000]
        except OSError: continue
        for line in lines:
            try: e = json.loads(line)
            except ValueError: continue
            if not isinstance(e, dict): continue
            doi = metadata.clean_doi(str(e.get('doi') or ''))
            url = str(e.get('url') or '')
            if not re.match(r'^https?://[^\s]+$', url): url = 'https://doi.org/' + doi if doi else ''  # only http(s) links reach the page
            if not url: continue
            found = lib.find_duplicate(doi=doi) if doi else None
            found = found or next((r['id'] for r in lib.q('select id from items where url=? and deleted=0', (url,))), None)
            out.append({'topic': path.parent.name, 'title': str(e.get('title') or '')[:300], 'why': str(e.get('why') or '')[:300],
                        'doi': doi, 'url': url, 'at': str(e.get('at') or '')[:40], 'item_id': found})
    return out


def collection_path(lib, path):
    """'A / B' -> id, creating nested collections."""
    parent = None
    for part in [p.strip() for p in path.split(' / ') if p.strip()]:
        rows = lib.q('select id from collections where name=? and parent_id is ?', (part, parent))
        parent = rows[0]['id'] if rows else lib.add_collection(part, parent)
    return parent


def import_zotero(zdir, lookup=False, log=print):
    lib = library(); n = 0
    for meta, pdf, annots, key in metadata.zotero_records(zdir):
        if lib.q("select id from items where json_extract(extra,'$.zotero_key')=?", (key,)): continue
        cids = [collection_path(lib, c) for c in meta.pop('collections', []) if c]
        try:
            if pdf:
                item_id, created, msg = import_pdf(pdf.read_bytes(), pdf.name, lookup, meta, collections=cids, auto_classify_on=False)
            else:
                item_id, created = lib.create(meta); msg = ''
                for c in cids: lib.file_into(c, [item_id])
        except Exception as e: log(f'skip {meta.get("title", "")[:60]}: {e}'); continue
        if created:
            for a in annots: lib.add_annotation(item_id, a)
            n += 1; log(f'+ {meta.get("title", "")[:80]}' + (f' ({len(annots)} annotations)' if annots else ''))
    return n


# ---------- HTTP
class Handler(BaseHTTPRequestHandler):
    timeout = 300  # per socket operation; drops stalled clients
    def log_message(self, *args): pass

    def send(self, code, data, kind='application/json', extra=None):
        if not isinstance(data, bytes): data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in {'Content-Type': kind, 'Content-Length': str(len(data)), 'Cache-Control': 'no-store', **SECURITY_HEADERS, **(extra or {})}.items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(data)

    def hosts(self): return [f'{h}:{self.server.server_port}' for h in ('127.0.0.1', 'localhost', LAN_HOST) if h]

    def valid_host(self): return self.headers.get('Host') in self.hosts()

    def authorized(self):
        origin = self.headers.get('Origin')
        return self.valid_host() and (not origin or origin in ['http://' + h for h in self.hosts()]) \
            and secrets.compare_digest(self.headers.get('X-Session-Token', ''), TOKEN)

    def do_GET(self):
        if not self.valid_host(): return self.send(403, {'error': 'Host rejected'})
        route = urllib.parse.urlsplit(self.path)
        if route.path == '/': return self.send(200, (STATIC / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        if not route.path.startswith('/api/'):
            name = route.path.lstrip('/')
            if re.fullmatch(r'(js/)?[a-z0-9_-]+\.(js|css|svg)', name) and (STATIC / name).is_file():
                kind = {'js': 'text/javascript', 'css': 'text/css', 'svg': 'image/svg+xml'}[name.rsplit('.', 1)[1]]
                return self.send(200, (STATIC / name).read_bytes(), kind + '; charset=utf-8')
            return self.send(404, {'error': 'Not found'})
        if not self.authorized(): return self.send(403, {'error': 'Access denied'})
        self.dispatch('GET', route.path, dict(urllib.parse.parse_qsl(route.query)), None)

    def do_POST(self):
        route = urllib.parse.urlsplit(self.path)
        if not self.authorized(): return self.send(403, {'error': 'Access denied'})
        try: length = int(self.headers.get('Content-Length', 0) or 0)
        except ValueError: return self.send(400, {'error': 'Content-Lengthが不正です。'})
        raw_upload = self.headers.get('Content-Type', '').startswith('application/pdf')
        if not 0 <= length <= (UPLOAD_LIMIT if raw_upload else LIMIT): return self.send(413, {'error': 'データが大きすぎます。'})
        body = self.rfile.read(length) if length else b''
        try: payload = body if raw_upload else (json.loads(body) if body else {})
        except ValueError: return self.send(400, {'error': 'JSONが不正です。'})
        self.dispatch('POST', route.path, dict(urllib.parse.parse_qsl(route.query)), payload)

    def dispatch(self, method, path, query, body):
        try:
            if path == '/api/pdf' and method == 'POST':  # legacy stateless tools: inline base64 only, never a server path
                if not isinstance(body, dict): raise ValueError('JSONが不正です。')
                return self.send(200, process({k: v for k, v in body.items() if k in ('op', 'pdf', 'page', 'pages', 'extra', 'rect', 'text', 'size')}))
            if path == '/api/ai/chat' and method == 'POST': return self.chat(body)
            parts = path.strip('/').split('/')[1:]
            fn = getattr(self, f'{method.lower()}_{parts[0]}'.replace('-', '_'), None) if parts else None
            if not fn: return self.send(404, {'error': 'Not found'})
            out = fn(parts[1:], query, body)
            if out is not None: self.send(200, out)
        except subprocess.TimeoutExpired: self.send(408, {'error': '処理時間の上限に達しました。'})
        except KeyError as e: self.send(404, {'error': str(e).strip("'")[:400]})
        except BrokenPipeError: pass
        except Exception as e: self.send(400, {'error': str(e)[:400]})

    # ----- GET
    def get_people(self, p, q, b):
        directory = people.Directory(library())
        if not p: return directory.list()
        pid = int(p[0])
        if len(p) == 3 and p[1] == 'image':
            pic = directory.image(pid, p[2])
            return self.send(200, pic['data'], pic['mime'])
        return directory.get(pid)

    def post_people(self, p, q, b):
        directory = people.Directory(library())
        if not isinstance(b, dict): raise ValueError('JSONが不正です。')
        if p and p[0] == 'import':
            source = str(b.get('sheet_url', ''))
            text = b.get('csv', '')
            if source:
                data, kind, _ = metadata.fetch(people.sheet_csv_url(source), limit=2*1024*1024, accept='text/csv')
                if 'html' in kind: raise ValueError('公開CSVを取得できません。CSVファイルから取り込んでください。')
                text = data.decode('utf-8-sig')
            return directory.import_csv(text, source)
        if not p: return directory.get(directory.save(b))
        pid = int(p[0])
        sub = p[1] if len(p) > 1 else ''
        if sub == 'fetch-images': return directory.fetch_images(pid)
        if sub == 'fetch-research': return directory.fetch_research(pid)
        if sub == 'link': return directory.link(pid, int(b['item_id']), b.get('linked', True) is True)
        if sub == 'image':
            data = base64.b64decode(str(b.get('data','')), validate=True)
            return directory.store_image(pid, str(b.get('role','')), data)
        if sub: raise KeyError('Not found')
        return directory.get(directory.save(b, pid))

    def get_conversations(self, p, q, b):
        lib = library()
        if not p: return lib.conversations(int(q['item']) if q.get('item') else None)
        return lib.conversation(int(p[0]))

    def post_conversations(self, p, q, b):
        lib = library()
        if not isinstance(b, dict): raise ValueError('JSONが不正です。')
        if not p: return {'id': lib.save_conversation(b.get('messages', []), modified=b.get('modified'))}
        cid = int(p[0]); sub = p[1] if len(p) > 1 else ''
        if sub == 'delete': lib.delete_conversation(cid); return {'ok': True}
        if sub: raise KeyError('Not found')
        return {'id': lib.save_conversation(b.get('messages', []), cid)}

    def get_reading(self, p, q, b):
        if p == ['status']: return reading.finished(library(), int(q['item']), q.get('timezone', 'Asia/Tokyo'))
        if p: raise KeyError('Not found')
        return reading.activity(library(), int(q['item']) if q.get('item') else None,
                                q.get('date'), q.get('timezone', 'Asia/Tokyo'))

    def post_reading(self, p, q, b):
        if not isinstance(b, dict): raise ValueError('読書イベントのJSONが不正です。')
        if p in (['finish'], ['unfinish']): return reading.press(library(), int(b['item_id']), b, finish=p == ['finish'])
        if p: raise ValueError('読書イベントのJSONが不正です。')
        return reading.add(library(), int(b['item_id']), b)

    def get_graph(self, p, q, b): return library().citation_graph()

    def get_state(self, p, q, b):
        lib = library()
        return {'ai': ai.config(), 'colors': COLORS, 'data': str(lib.root), 'fts': lib.fts,
                'counts': lib.q("select (select count(*) from items where deleted=0) items,(select count(*) from items where deleted=1) trash,(select count(*) from vocab) vocab,(select count(*) from vocab where due<=?) due", (time.time(),))[0]}

    def get_items(self, p, q, b):
        lib = library()
        if not p: return lib.items(q.get('collection'), q.get('tag'), q.get('author'), q.get('view', 'all'), q.get('q', ''))
        item_id = int(p[0]); it = lib.item(item_id, True)
        sub = p[1] if len(p) > 1 else ''
        if not sub: return it
        if sub == 'refs': return lib.refs(item_id)
        if sub == 'citedby': return lib.cited_by(item_id)
        if sub == 'citing-works': return lib.citing_works(item_id) or {'status': 'none'}
        if sub == 'related':
            if it['deleted']: raise KeyError('アイテムが見つかりません。')
            return {'topics': lib.item_topics(item_id), 'items': lib.related(item_id)}
        if sub == 'annotations': return lib.annotations(item_id)
        if sub == 'vocab': return lib.vocab(item_id=item_id)
        if sub == 'people': return people.Directory(lib).for_item(item_id)
        path = lib.path(it)
        if not path or not path.exists(): raise KeyError('PDFファイルがありません。')
        if sub == 'outline':
            entries = process({'op': 'outline', 'path': str(path)})['entries']
            if entries: return {'source': 'pdf', 'entries': entries}
            rows = lib.q('select page,body from page_text where item_id=? order by page', (item_id,))
            pages = [''] * (max((r['page'] for r in rows), default=-1) + 1)
            for row in rows: pages[row['page']] = row['body']
            return {'source': 'inferred', 'entries': infer_outline(pages)}
        if sub == 'printed-refs': return printed_refs(lib, it, q.get('labels', ''), q.get('page', ''))
        if sub == 'file':
            name = re.sub(r'[^\w\-. ]+', '_', (it['title'] or 'document'))[:80] + '.pdf'
            # HTTP headers are latin-1 only: keep an ASCII fallback and put the real name in filename* (RFC 5987).
            ascii_name = name.encode('ascii', 'ignore').decode() or 'document.pdf'
            disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(name)}"
            return self.send(200, path.read_bytes(), 'application/pdf', {'Content-Disposition': disposition})
        n = int(p[2]) if len(p) > 2 else 0
        cache = lib.cache / str(item_id); cache.mkdir(exist_ok=True)
        if sub == 'page':
            scale = min([1, 1.5, 2, 3, 4], key=lambda s: abs(s - float(q.get('scale', 1.5))))
            f = cache / f'p{n}@{scale}.png'
            if not f.exists():
                out = process({'op': 'render', 'path': str(path), 'page': n, 'scale': scale})
                atomic_write(f, base64.b64decode(out['image']))
            return self.send(200, f.read_bytes(), 'image/png')
        if sub == 'text':
            return text_layer(lib, it, n)
        raise KeyError('Not found')

    def get_collections(self, p, q, b): return library().collections()
    def get_tags(self, p, q, b): return library().tag_list()
    def get_authors(self, p, q, b): return library().authors()
    def get_search(self, p, q, b): return library().search(q.get('q', ''))

    def get_find(self, p, q, b):
        """In-document search over stored page texts."""
        lib = library(); term = q.get('q', '').strip().lower(); out = []
        if len(term) < 2: return []
        for n, t in enumerate(lib.page_texts(int(q['item']))):
            low = t.lower(); i = low.find(term)
            if i >= 0: out.append({'page': n, 'count': low.count(term), 'snip': re.sub(r'\s+', ' ', t[max(0, i - 50):i + len(term) + 70])})
        return out

    def get_vocab(self, p, q, b):
        lib = library()
        if p and p[0] == 'export':
            rows = lib.vocab()
            # Anki renders fields as HTML: escape text from PDFs/AI, then add our own <br>
            cell = lambda v: html.escape(str(v or '').replace('\t', ' ')).replace('\r', '').replace('\n', '<br>')
            tsv = '\n'.join('\t'.join(cell(r[k]) for k in ('term', 'meaning', 'detail', 'context', 'source')) for r in rows)
            return self.send(200, tsv.encode(), 'text/tab-separated-values; charset=utf-8')
        return lib.vocab(q.get('q', ''), q.get('due') == '1', int(q['item']) if q.get('item') else None)

    def get_wanted(self, p, q, b):
        return wanted_entries(library())

    def get_bibtex(self, p, q, b):
        lib = library()
        ids = [int(i) for i in q.get('ids', '').split(',') if i] or [i['id'] for i in lib.items(q.get('collection'))]
        return self.send(200, lib.bibtex(ids).encode(), 'text/plain; charset=utf-8')

    # ----- POST
    def post_import(self, p, q, b):
        result = self.import_one(p, q, b)
        if result.get('created'): prefetch_citing_works(result['id'])
        return result

    def import_one(self, p, q, b):
        lib = library()
        if p and p[0] == 'identifier':
            if b.get('summary_only') is True: consent(b)
            identifier = str(b.get('id', '')).strip()
            if metadata.manual_pdf(identifier): raise ValueError(metadata.MANUAL_PDF_MESSAGE)
            meta, refs, pdf_url = metadata.resolve(identifier)
            if b.get('summary_only') is True: return import_summary(meta, refs, pdf_url, b)
            if meta.get('doi'):
                dup = lib.find_duplicate(doi=meta['doi'])
                if dup: return {'id': dup, 'created': False}
            data = None
            if pdf_url:
                data, _, _ = metadata.fetch(pdf_url, limit=UPLOAD_LIMIT, accept='application/pdf', timeout=90)
                if not data.startswith(b'%PDF'):
                    if not meta.get('title'): raise ValueError('URLからPDFを取得できませんでした（ログインが必要なページの可能性）。')
                    data = None
            if data:
                item_id, created, msg = import_pdf(data, (meta.get('title') or 'download') + '.pdf', bool(b.get('lookup', True)) and not meta.get('title'), meta, refs, b.get('collections', []))
            else:
                item_id, created = lib.create(meta); msg = 'PDFは取得していません（メタデータのみ）。'
                if refs: lib.set_refs(item_id, refs)
                for c in b.get('collections', []): lib.file_into(int(c), [item_id])
                if created: auto_classify(lib, item_id)
            return {'id': item_id, 'created': created, 'message': msg}
        cols = [int(c) for c in q.get('collections', '').split(',') if c]
        # 取得待ちの行に落とした PDF は、その行の DOI・URL を書誌に使う（IEEE の PDF は DOI を印刷しないことが多い）
        meta = {k: v for k, v in (('doi', metadata.clean_doi(q.get('doi', ''))), ('url', metadata.canonical_publisher_url(q.get('url', '')) if re.match(r'^https?://', q.get('url', '')) else '')) if v}
        if q.get('summary') == '1':
            consent({'consent': q.get('consent') == '1'})
            return summarize_pdf(b, q.get('name', 'document.pdf'), meta, None, cols, q.get('lookup') == '1', q.get('name', 'document.pdf'))
        item_id, created, msg = import_pdf(b, q.get('name', 'document.pdf'), q.get('lookup') == '1', meta, collections=cols)
        return {'id': item_id, 'created': created, 'message': msg}

    def post_items(self, p, q, b):
        lib = library(); item_id = int(p[0]); sub = p[1] if len(p) > 1 else ''
        if not sub: return lib.update(item_id, b)
        it = lib.item(item_id)
        if sub == 'purge': lib.purge(item_id); return {'ok': True}
        if sub == 'annotations': return {'id': lib.add_annotation(item_id, b)}
        if sub == 'venue-search': return metadata.venue_candidates(it.get('title') or '')
        if sub == 'publication-details': return metadata.publication_details(it.get('title') or '', it.get('doi') or '')
        if sub == 'citing-works': return fetch_citing_works(lib, item_id, b.get('work_id') or '')
        if sub == 'citing-candidates':
            if it['deleted']: raise KeyError('アイテムが見つかりません。')
            return metadata.citing_candidates(b.get('query') or '')
        if sub == 'apply-publication':
            details = metadata.publication_details(it.get('title') or '', it.get('doi') or '')
            if not details.get('found'): raise ValueError('一致する出版情報が見つかりませんでした。')
            return lib.apply_publication(item_id, details)
        if sub == 'lookup':
            ident = b.get('id') or it['doi'] or it['arxiv']
            if not ident: raise ValueError('DOIかarXiv IDを入力してください。')
            meta, refs, _ = metadata.resolve(ident)
            fields = {k: v for k, v in meta.items() if v and k in lib.FIELDS + ('authors',)}
            out = lib.update(item_id, fields)
            if refs and len(lib.q('select id from refs where item_id=?', (item_id,))) < 3: lib.set_refs(item_id, refs)
            return out
        if sub == 'reparse-refs': return {'count': lib.parse_refs(item_id, lib.page_texts(item_id))}
        if sub == 'citations':
            count, source = metadata.citations(b.get('doi') or it['doi'])
            return lib.set_citations(item_id, count, source)
        path = lib.path(it)
        if sub == 'attach':
            with tempfile.NamedTemporaryFile(dir=lib.cache, suffix='.pdf', delete=False) as f: f.write(b); tmp = f.name
            try: a = process({'op': 'analyze', 'path': tmp}, timeout=120)
            finally: os.unlink(tmp)
            lib.attach(item_id, b, a); return lib.item(item_id, True)
        if sub == 'download-pdf':
            if it['file']: raise ValueError('このアイテムには既にPDFがあります。')
            if metadata.manual_pdf(it.get('url')) or metadata.manual_pdf(it.get('doi')):
                raise ValueError(metadata.MANUAL_PDF_MESSAGE)
            cands = metadata.pdf_candidates(it)
            found = None
            if not cands and not (it['doi'] or '').strip():
                try: found = metadata.openalex_by_title(it['title'])
                except Exception: found = None
                if found and found.get('pdf_url'): cands = [found['pdf_url']]
            if not cands and it['doi']:
                try: cands = [u] if (u := metadata.openalex_pdf(it['doi'])) else []
                except Exception: cands = []
            pub = metadata.publisher_pdf((found or {}).get('doi') or it['doi'])
            if pub and pub not in cands: cands.append(pub)
            if not cands:
                if it['doi'] or it['arxiv']:
                    raise ValueError('登録済みの識別子から公開PDFの候補を見つけられませんでした。出版元のページで公開状況を確認してください。')
                raise ValueError('公開PDFの候補が見つかりませんでした。DOI または arXiv ID を登録してから再度お試しください。')
            last = 'PDFを取得できませんでした（出版側が学内IPでもログイン必須の可能性があります）。'
            for url in cands[:4]:
                try: data, _, _ = metadata.fetch(url, limit=UPLOAD_LIMIT, accept='application/pdf,*/*', timeout=90)
                except Exception as e: last = str(e)[:120]; continue
                if not data.startswith(b'%PDF'): continue
                with tempfile.NamedTemporaryFile(dir=lib.cache, suffix='.pdf', delete=False) as f: f.write(data); tmp = f.name
                try: a = process({'op': 'analyze', 'path': tmp}, timeout=120)
                finally: os.unlink(tmp)
                lib.attach(item_id, data, a)
                if found:
                    fill = {k: v for k, v in (('doi', found.get('doi')), ('arxiv', found.get('arxiv'))) if v and not (it.get(k) or '').strip()}
                    if fill: lib.update(item_id, fill)
                return lib.item(item_id, True)
            raise ValueError(last)
        if not path: raise ValueError('PDFがありません。')
        if sub == 'ai-metadata':
            consent(b)
            m = ai.parse_json(ai.complete(ai.metadata_prompt('\n'.join(lib.page_texts(item_id)[:1])), 600))
            fields = {k: m[k] for k in ('title', 'year', 'venue', 'doi') if isinstance(m.get(k), str) and m[k].strip()}
            if isinstance(m.get('authors'), list) and m['authors']: fields['authors'] = [str(a) for a in m['authors']][:100]
            return lib.update(item_id, fields)
        if sub == 'export-annotated':
            return process({'op': 'annotated', 'path': str(path), 'annotations': lib.annotations(item_id)}, timeout=120)
        if sub == 'tool':
            op = b.get('op')
            if op not in ('rotate', 'select', 'merge', 'flatten', 'ocr', 'text'): raise ValueError('未対応の操作です。')
            return process({**{k: v for k, v in b.items() if k in ('op', 'page', 'pages', 'extra')}, 'pdf': base64.b64encode(path.read_bytes()).decode()})
        raise KeyError('Not found')

    def post_annotations(self, p, q, b):
        lib = library(); aid = int(p[0])
        if len(p) > 1 and p[1] == 'delete': lib.delete_annotation(aid)
        else: lib.edit_annotation(aid, b)
        return {'ok': True}

    def post_collections(self, p, q, b):
        lib = library()
        if not p: return {'id': lib.add_collection(b.get('name', ''), b.get('parent'))}
        cid = int(p[0]); sub = p[1] if len(p) > 1 else ''
        if sub == 'delete': lib.delete_collection(cid)
        elif sub == 'add': lib.file_into(cid, b.get('items', []))
        elif sub == 'remove':
            for i in b.get('items', []): lib.x('delete from collection_items where collection_id=? and item_id=?', (cid, int(i)))
        else: lib.rename_collection(cid, b.get('name', ''))
        return {'ok': True}

    def post_web_search(self, p, q, b):
        if p: raise KeyError('Not found')
        query = b.get('query') if isinstance(b, dict) else None
        query = ' '.join(query.split()) if isinstance(query, str) else ''
        if not 1 <= len(query) <= 240:
            raise ValueError('検索語は1〜240文字で入力してください。')
        try:
            results, _ = chat_tools.web_search(query)
            return results
        except (OSError, ValueError):
            self.send(502, {'error': '検索結果を取得できませんでした。時間をおいて再度お試しください。'})

    def post_match(self, p, q, b):
        lib = library(); ids = lib.match_text(str(b.get('text', ''))[:5000], exclude=b.get('exclude'))[:5]
        return [lib.item(i) for i in ids]

    def post_define(self, p, q, b):
        """Contextual meaning of a word without saving (Trancy-style lookup)."""
        consent(b)
        m = ai.parse_json(ai.complete(ai.word_prompt(str(b.get('term', ''))[:300], str(b.get('context', '')), paper_text(b.get('item_id'))), 500))
        detail = '\n'.join(x for x in [' / '.join(x for x in (m.get('pos', ''), m.get('reading', '')) if x), m.get('explanation', ''), ('訳: ' + m['translation']) if m.get('translation') else ''] if x)
        return {'meaning': str(m.get('meaning', ''))[:300], 'detail': detail}

    def post_vocab(self, p, q, b):
        lib = library()
        if not p:
            vid, created = lib.add_vocab(b); return {'id': vid, 'created': created}
        vid = int(p[0]); sub = p[1] if len(p) > 1 else ''
        if sub == 'delete': lib.delete_vocab(vid)
        elif sub == 'review': lib.review_vocab(vid, b.get('grade'))
        elif sub == 'explain':
            consent(b)
            row = lib.q('select term,context,item_id from vocab where id=?', (vid,))
            if not row: raise KeyError('単語が見つかりません。')
            m = ai.parse_json(ai.complete(ai.word_prompt(row[0]['term'], row[0]['context'], paper_text(row[0]['item_id'])), 500))
            detail = '\n'.join(x for x in [' / '.join(x for x in (m.get('pos', ''), m.get('reading', '')) if x), m.get('explanation', ''), ('訳: ' + m['translation']) if m.get('translation') else ''] if x)
            lib.edit_vocab(vid, {'meaning': str(m.get('meaning', ''))[:300], 'detail': detail})
        else: lib.edit_vocab(vid, b)
        return lib.q('select * from vocab where id=?', (vid,))[0] if sub != 'delete' else {'ok': True}

    # ----- AI chat (NDJSON stream)
    def chat(self, b):
        consent(b); lib = library()
        provider = b.get('provider', 'local')
        if provider not in ('local', 'codex', 'claude', 'cursor'): raise ValueError('AI接続先が不正です。')
        agent = b.get('agent') is True
        web = not agent and b.get('web') is True
        if web and provider not in ai.WEB_PROVIDERS: raise ValueError('Web検索は接続先が Claude Code のときだけ使えます。')
        history = []
        for m in b.get('messages', [])[-12:]:
            if m.get('role') not in ('user', 'assistant'): continue
            history.append({'role': m['role'], 'content': str(m['content'])[:20000]})
            if m['role'] == 'user' and m.get('images'): history[-1]['images'] = ai.chat_images(m['images'])
        if not history or history[-1]['role'] != 'user': raise ValueError('質問を入力してください。')
        ai.limit_images(history)
        cfg = ai.config(); context = []; sources = []; document = ''
        item = lib.item(int(b['item_id'])) if b.get('item_id') else None
        if item and b.get('include_doc', True):
            if item.get('has_file'):
                def numbered_pages():
                    for page in range(item.get('pages', 0)):
                        yield text_layer(lib, item, page).get('runs', [])
                document = ai.document_line_context(item, numbered_pages(), cfg['context_chars'])
            else:
                document = ai.document_context(item, lib.page_texts(item['id']), cfg['context_chars'])
        elif item and b.get('page') is not None:
            texts = lib.page_texts(item['id']); n = int(b['page'])
            if 0 <= n < len(texts): context.append(f'<document>[Page {n + 1}]\n{texts[n][:20000]}</document>')
        if b.get('library') and not agent:
            q = history[-1]['content']
            try: kw = ai.parse_json(ai.provider_complete(provider, ai.keywords_prompt(q, item['title'] if item else ''))).get('keywords', [])
            except Exception: kw = []
            kw = [str(k) for k in kw if isinstance(k, str)] + re.findall(r'[A-Za-z][A-Za-z0-9-]{3,}', q)[:4]
            sources = lib.passages(kw)
            if sources:
                context.append('<library>\n' + '\n'.join(f'[S{i + 1}] {s["title"]} (p.{s["page"] + 1})\n{s["text"]}\n' for i, s in enumerate(sources)) +
                               '</library>\n上の抜粋を根拠に答え、使った抜粋を [S1] のように示してください。抜粋と<document>の両方を使う場合はそれぞれ出典を示してください。抜粋に無いことは無いと答えてください。')
            else:
                context.append('<library>該当抜粋なし</library>\nライブラリ全文検索では該当抜粋が見つかりませんでした。その旨を一言添え、<document>や選択範囲があればそこから答え、無ければ質問の言い換えを提案してください。質問内容そのものについて確認の聞き返しはしないでください。')
        for s in b.get('selections', [])[:6]:
            context.append(f'<selection page="{int(s.get("page", 0)) + 1}">{str(s.get("text", ""))[:6000]}</selection>')
        if context: history[-1]['content'] = '\n\n'.join(context) + '\n\n質問: ' + history[-1]['content']
        if web: history[-1]['content'] += ai.WEB_NOTE
        # The paper sits right after the system prompt, ahead of the conversation, so follow-up questions on it
        # reuse the gateway's prompt cache (the whole paper is ~20k tokens to read again otherwise).
        messages = [{'role': 'system', 'content': ai.SYSTEM + (ai.DOCUMENT_INTRO + document if document else '')}] + history
        self.send_response(200)
        for k, v in {'Content-Type': 'application/x-ndjson; charset=utf-8', 'Cache-Control': 'no-store', **SECURITY_HEADERS}.items(): self.send_header(k, v)
        self.end_headers()
        emit = lambda o: (self.wfile.write((json.dumps(o, ensure_ascii=False) + '\n').encode()), self.wfile.flush())
        def source_refs():
            return [{k: s[k] for k in ('item_id', 'page', 'title')} for s in sources]

        def search_library(query):
            keywords = [s.strip() for s in query.split(',') if s.strip()]
            results = []
            for passage in lib.passages(keywords, limit=5):
                identity = (passage['item_id'], passage['page'])
                if identity not in source_indices:
                    source_indices[identity] = len(sources) + 1
                    sources.append(passage)
                results.append(dict(passage, citation=f'[S{source_indices[identity]}]'))
            return results, {'sources': source_refs()} if results else {}

        tools = {}
        source_indices = {}
        if agent and b.get('library') is True:
            tools['library_search'] = search_library
        if agent and b.get('web_search') is True:
            tools['web_search'] = chat_tools.web_search
        try:
            if sources: emit({'sources': source_refs()})
            thinking = b.get('thinking') if isinstance(b.get('thinking'), bool) else None
            def generate(turn):
                return ai.provider_stream(provider, turn, thinking, web)

            events = chat_tools.run(messages, generate, tools) if tools else generate(messages)
            try:
                for kind, delta in events: emit({kind: delta})
            finally:
                if close := getattr(events, 'close', None): close()
            emit({'done': True})
        except BrokenPipeError: pass
        except Exception as e:
            try: emit({'error': str(e)[:400]})
            except BrokenPipeError: pass


def paper_text(item_id):
    """単語の意味づけ用に論文全文（上限つき）を返す。論文が無い・読めないときは空。"""
    try:
        lib = library(); item = lib.item(int(item_id)) if item_id else None
        return ai.document_context(item, lib.page_texts(item['id']), ai.config()['context_chars']) if item else ''
    except Exception: return ''


def consent(b):
    if b.get('consent') is not True: raise ValueError('AIへの本文送信には設定での許可が必要です。')


def lan_address():
    """既定経路のLAN側IPv4（UDPのconnectは何も送らない）。"""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(('10.255.255.255', 1)); ip = sock.getsockname()[0]
    if ip.startswith('127.'): raise SystemExit('LAN側のIPを判定できません。--lan IP で指定してください。')
    return ip


def main():
    os.umask(0o077)  # library, cache and temp files readable only by this user
    p = argparse.ArgumentParser(description='Folio — local paper library')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--open', action='store_true', help='既定のブラウザで開く（ssh -Y でも可）')
    p.add_argument('--import', dest='imports', nargs='+', metavar='PATH', help='PDFファイル/フォルダを取り込んで終了')
    p.add_argument('--zotero', metavar='DIR', help='Zoteroデータディレクトリ（~/Zotero）から移行して終了')
    p.add_argument('--lookup', action='store_true', help='取り込み時にDOI/arXivでCrossref・arXivからメタデータ取得')
    p.add_argument('--collection', help='--import 先のコレクション名')
    p.add_argument('--lan', nargs='?', const='auto', metavar='IP', help='このPCのLAN側IPでも待ち受ける（sshで繋いだ別の機器のブラウザからURLを貼って開ける。平文HTTP・起動中のみ）')
    p.add_argument('--url-file', type=Path, help='サービス用: URLを0600のファイルに保存しログには出さない')
    a = p.parse_args()
    if a.zotero:
        print(f'{import_zotero(a.zotero, a.lookup)} 件を移行しました → {library().root}'); return
    if a.imports:
        cols = [collection_path(library(), a.collection)] if a.collection else []
        files = [f for x in a.imports for f in (sorted(Path(x).expanduser().rglob('*.pdf')) if Path(x).expanduser().is_dir() else [Path(x).expanduser()])]
        for f in files:
            try:
                item_id, created, msg = import_pdf(f.read_bytes(), f.name, a.lookup, collections=cols)
                print(('+ ' if created else '= ') + f.name + (f'  {msg}' if msg else ''))
            except Exception as e: print(f'! {f.name}: {e}')
        return
    library()
    global PREFETCH_CITING; PREFETCH_CITING = True
    global LAN_HOST
    if a.lan:
        LAN_HOST = lan_address() if a.lan == 'auto' else a.lan
    server = ThreadingHTTPServer((LAN_HOST or '127.0.0.1', a.port), Handler); server.daemon_threads = True
    url = f'http://{LAN_HOST or "127.0.0.1"}:{server.server_port}/#' + TOKEN
    if a.url_file:
        # A private runtime directory is supplied by systemd. Replace atomically.
        tmp = a.url_file.with_suffix('.tmp')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f: f.write(url + '\n')
        tmp.replace(a.url_file)
        print('Folio: 127.0.0.1で起動。URLはservice.sh urlで取得。', flush=True)
    else:
        print(f'Folio: {url}', flush=True)
    print(f'ライブラリ: {library().root}', flush=True)
    cfg = ai.config(); print(f'AI: {cfg["model"]} @ {cfg["host"]}' if cfg['enabled'] else 'AI: 未設定 (PDF_AI_URL / PDF_AI_MODEL)', flush=True)
    if a.open:
        # Browser argv is visible to other local users; pass a private redirect file instead of the token URL.
        import webbrowser
        launcher = Path(tempfile.mkdtemp(prefix='folio-')) / 'open.html'
        fd = os.open(launcher, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f: f.write(f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url={url}"><title>Folio</title>')
        threading.Timer(.5, webbrowser.open, (launcher.as_uri(),)).start()
        threading.Timer(60, lambda: (launcher.unlink(missing_ok=True), launcher.parent.rmdir())).start()
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        server.server_close()
        if a.url_file: a.url_file.unlink(missing_ok=True)


if __name__ == '__main__': main()
