"""Persistent paper library: SQLite metadata + PDF files on local disk (no quota)."""
import hashlib, json, math, os, re, secrets, shutil, sqlite3, threading, time, unicodedata
from pathlib import Path
import people, topics, reading

SCHEMA = '''
create table if not exists items(
  id integer primary key, key text unique not null, type text default 'article',
  title text default '', year text default '', venue text default '', doi text default '',
  arxiv text default '', url text default '', abstract text default '', note text default '',
  file text, sha256 text, pages integer default 0, geometry text default '[]',
  added real, modified real, opened real, deleted integer default 0, extra text default '{}');
create index if not exists items_sha on items(sha256);
create table if not exists creators(item_id integer, pos integer, name text, norm text);
create index if not exists creators_item on creators(item_id);
create index if not exists creators_norm on creators(norm);
create table if not exists collections(id integer primary key, name text not null, parent_id integer);
create table if not exists collection_items(collection_id integer, item_id integer, primary key(collection_id,item_id));
create table if not exists tags(item_id integer, tag text, primary key(item_id,tag));
create table if not exists annotations(id integer primary key, item_id integer, page integer, color text,
  rects text, text text default '', comment text default '', created real);
create index if not exists annotations_item on annotations(item_id);
create table if not exists refs(id integer primary key, item_id integer, pos integer, label text,
  raw text, doi text default '', norm text default '');
create index if not exists refs_item on refs(item_id);
create table if not exists vocab(id integer primary key, term text not null, norm text, meaning text default '',
  detail text default '', context text default '', item_id integer, page integer, created real,
  level integer default 0, due real default 0, reviews integer default 0, color text);
create index if not exists vocab_norm on vocab(norm);
create table if not exists chats(item_id integer primary key, messages text default '[]', modified real);
create table if not exists conversations(id integer primary key, title text default '', messages text default '[]',
  created real, modified real, legacy_item integer);
create table if not exists conversation_items(conversation_id integer, item_id integer, primary key(conversation_id,item_id));
create index if not exists conversation_items_item on conversation_items(item_id);
create table if not exists page_text(item_id integer, page integer, body text, primary key(item_id,page));
create table if not exists topics(item_id integer, term text, weight real, primary key(item_id,term));
create index if not exists topics_term on topics(term);
create table if not exists citing_works(item_id integer primary key, fetched real, data text);
'''
COLORS = ['#ffd400', '#ff6666', '#5fb236', '#2ea8e5', '#a28ae5', '#e56eee', '#f19837', '#aaaaaa']
INTERVALS = [0, 1, 3, 7, 14, 30, 90, 180]  # days per SRS level


def norm_text(s):
    s = unicodedata.normalize('NFKC', s or '').lower()
    return re.sub(r'[^0-9a-z぀-ヿ一-鿿]+', '', s)


# A short title can be part of a venue name ("…Symposium on Computer Architecture", "IEEE Computer Architecture
# Letters", "…Conference on Parallel Processing"); an occurrence inside one does not count as citing that title.
# Only words that end a venue name before the title or follow it as a suffix: a real title is often preceded by
# "submitted to ACM" (page footers) and followed by "Transactions on …", so those do not count.
VENUE_BEFORE = re.compile(r'(?:symposiumon|sympon|conferenceon|confon|workshopon|transactionson|journalof|journalon|proceedingsof|lectureson|highperformance|sigarch)$')
VENUE_AFTER = re.compile(r'(?:letters|news|magazine)')


def title_in(title, text):
    """Whether a norm_text title occurs in norm_text text outside a venue name."""
    start = text.find(title)
    while start >= 0:
        if not VENUE_BEFORE.search(text[max(0, start - 16):start]) and not VENUE_AFTER.match(text, start + len(title)): return True
        start = text.find(title, start + 1)
    return False


def match_key(title):
    """norm_text of a title for finding it in reference texts. A trailing parenthetical ("… Architectures (CGRAs)", a note
    "（Benini & De Micheli, 2002）") is often left out by the citing paper, so it is not required when the rest is a title of
    5+ words: a shorter rest is a generic phrase ("Coarse Grained Reconfigurable Array (CGRA)") found in many references."""
    rest = re.sub(r'\s*[（(][^（）()]*[)）]\s*$', '', title or '')
    return norm_text(rest) if len(rest.split()) >= 5 and len(norm_text(rest)) >= 16 else norm_text(title)


def norm_author(name):
    """'Smith, John' / 'John Smith' -> 'smith j' (last name + first initial)."""
    name = unicodedata.normalize('NFKD', name or '')
    name = ''.join(c for c in name if not unicodedata.combining(c)).strip()
    if ',' in name: last, first = [x.strip() for x in name.split(',', 1)]
    else:
        parts = name.split()
        if not parts: return ''
        last, first = parts[-1], ' '.join(parts[:-1])
    if re.search(r'[぀-ヿ一-鿿]', last + first): return re.sub(r'\s+', '', name)
    return (last.lower() + ' ' + (first[:1].lower() if first else '')).strip()


def display_author(name):
    return re.sub(r'\s+', ' ', name).strip()


class Library:
    def __init__(self, root):
        self.root = Path(root).expanduser()
        self.files = self.root / 'files'; self.cache = self.root / 'cache'
        for d in (self.root, self.files, self.cache): d.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.root / 'library.sqlite3', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # secure_delete: purged papers' text is overwritten instead of lingering in free pages
        self.db.executescript('pragma journal_mode=wal; pragma foreign_keys=off; pragma secure_delete=on;' + SCHEMA + people.SCHEMA + reading.SCHEMA)
        try:
            self.db.execute("create virtual table if not exists fts using fts5(body, item_id unindexed, page unindexed, tokenize='trigram')")
            self.fts = True
        except sqlite3.OperationalError: self.fts = False
        cols = {r['name'] for r in self.db.execute('pragma table_info(items)')}
        for name, decl in (('cited_by', 'integer'), ('cited_at', 'real')):
            if name not in cols: self.db.execute(f'alter table items add column {name} {decl}')
        if 'color' not in {r['name'] for r in self.db.execute('pragma table_info(vocab)')}:
            self.db.execute('alter table vocab add column color text')
        self.migrate_chats()
        self.db.commit()

    # ---------- helpers
    def q(self, sql, args=()):
        with self.lock: return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def x(self, sql, args=()):
        with self.lock:
            c = self.db.execute(sql, args); self.db.commit(); return c

    def path(self, item):
        return self.files / item['file'] if item.get('file') else None

    # ---------- items
    def item(self, item_id, full=False):
        rows = self.q('select * from items where id=?', (item_id,))
        if not rows: raise KeyError('アイテムが見つかりません。')
        it = rows[0]; self.decorate([it])
        if full:
            it['collections'] = [r['collection_id'] for r in self.q('select collection_id from collection_items where item_id=?', (item_id,))]
        return it

    def decorate(self, items):
        if not items: return items
        ids = [i['id'] for i in items]; marks = ','.join('?' * len(ids))
        creators, tags = {}, {}
        for r in self.q(f'select item_id,name from creators where item_id in ({marks}) order by pos', ids): creators.setdefault(r['item_id'], []).append(r['name'])
        for r in self.q(f'select item_id,tag from tags where item_id in ({marks}) order by tag', ids): tags.setdefault(r['item_id'], []).append(r['tag'])
        for i in items:
            i['authors'] = creators.get(i['id'], []); i['tags'] = tags.get(i['id'], [])
            i['geometry'] = json.loads(i.get('geometry') or '[]'); i['extra'] = json.loads(i.get('extra') or '{}')
            i['has_file'] = bool(i.get('file'))
        return items

    def items(self, collection=None, tag=None, author=None, view='all', query='', limit=2000):
        where, args = ['deleted=?'], [1 if view == 'trash' else 0]
        if collection:
            where.append('id in (with recursive descendants(id) as (select ? union select c.id from collections c join descendants d on c.parent_id=d.id) select ci.item_id from collection_items ci join descendants d on ci.collection_id=d.id)')
            args.append(int(collection))
        if view == 'unfiled': where.append('id not in (select item_id from collection_items)')
        if tag: where.append('id in (select item_id from tags where tag=?)'); args.append(tag)
        if author: where.append('id in (select item_id from creators where norm=?)'); args.append(author)
        if query:
            like = '%' + query + '%'
            where.append('(title like ? or venue like ? or year like ? or doi like ? or abstract like ? or note like ? or id in (select item_id from creators where name like ?) or id in (select item_id from tags where tag like ?))')
            args += [like] * 8
        order = 'added desc' if view != 'recent' else 'coalesce(opened,added) desc'
        rows = self.q(f"""
            select id,key,type,title,year,venue,doi,arxiv,file,pages,added,opened,deleted,cited_by,cited_at,
                   '[]' geometry,'{{}}' extra,
                   coalesce((select kind from reading_events where item_id=items.id
                             and kind in {reading.FINISH_EVENT_KINDS}
                             order by id desc limit 1) = 'finished', 0) finished
            from items where {' and '.join(where)} order by {order} limit ?
        """, args + [limit])
        for row in rows:
            row['finished'] = bool(row['finished'])
        return self.decorate(rows)

    def find_duplicate(self, sha=None, doi=None):
        if sha:
            r = self.q('select id from items where sha256=? and deleted=0', (sha,))
            if r: return r[0]['id']
        if doi:
            r = self.q('select id from items where lower(doi)=lower(?) and deleted=0', (doi,))
            if r: return r[0]['id']
        return None

    def create(self, meta, data=None, analysis=None, deduplicate_doi=True):
        """Insert an item; copies PDF bytes into files/. Returns (id, created)."""
        sha = hashlib.sha256(data).hexdigest() if data else None
        dup = self.find_duplicate(sha, meta.get('doi') if deduplicate_doi else None)
        if dup: return dup, False
        key = secrets.token_hex(4).upper(); now = time.time()
        fname = None
        if data:
            fname = key + '.pdf'; tmp = self.files / (fname + '.tmp')
            tmp.write_bytes(data); os.replace(tmp, self.files / fname)
        geometry = json.dumps(analysis['pages']) if analysis else '[]'
        with self.lock:
            c = self.db.execute('insert into items(key,type,title,year,venue,doi,arxiv,url,abstract,file,sha256,pages,geometry,added,modified,extra) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                (key, meta.get('type') or 'article', meta.get('title') or '', str(meta.get('year') or ''), meta.get('venue') or '',
                                 meta.get('doi') or '', meta.get('arxiv') or '', meta.get('url') or '', meta.get('abstract') or '', fname, sha,
                                 len(analysis['pages']) if analysis else 0, geometry, meta.get('added') or now, now, json.dumps(meta.get('extra') or {})))
            item_id = c.lastrowid
            self._set_creators(item_id, meta.get('authors') or [])
            for t in meta.get('tags') or []: self.db.execute('insert or ignore into tags values(?,?)', (item_id, t))
            if analysis: self._index(item_id, analysis['texts'])
            self.db.commit()
        if analysis: self.parse_refs(item_id, analysis['texts'])
        return item_id, True

    def attach(self, item_id, data, analysis):
        """Add a PDF to an existing metadata-only item."""
        it = self.item(item_id)
        if it['file']: raise ValueError('このアイテムには既にPDFがあります。')
        fname = it['key'] + '.pdf'; tmp = self.files / (fname + '.tmp')
        tmp.write_bytes(data); os.replace(tmp, self.files / fname)
        with self.lock:
            self.db.execute('update items set file=?,sha256=?,pages=?,geometry=?,modified=? where id=?',
                            (fname, hashlib.sha256(data).hexdigest(), len(analysis['pages']), json.dumps(analysis['pages']), time.time(), item_id))
            self._index(item_id, analysis['texts']); self.db.commit()
        self.parse_refs(item_id, analysis['texts'])

    def _set_creators(self, item_id, authors):
        self.db.execute('delete from creators where item_id=?', (item_id,))
        for i, a in enumerate(authors[:500]):
            a = display_author(a)
            if a: self.db.execute('insert into creators values(?,?,?,?)', (item_id, i, a, norm_author(a)))

    def _index(self, item_id, texts):
        self.db.execute('delete from page_text where item_id=?', (item_id,))
        if self.fts: self.db.execute('delete from fts where item_id=?', (item_id,))
        for n, t in enumerate(texts):
            self.db.execute('insert into page_text values(?,?,?)', (item_id, n, t))
            if self.fts and t.strip(): self.db.execute('insert into fts(body,item_id,page) values(?,?,?)', (t, item_id, n))
        self.index_topics(item_id, texts, commit=False)

    TOPIC_LIMIT = 15

    def index_topics(self, item_id, texts=None, commit=True):
        """Recompute stored topic terms for one item from its page texts (local, no AI).

        commit=False lets _index (inside create/attach's transaction) defer the commit to its caller.
        """
        it = self.item(item_id)
        if texts is None: texts = self.page_texts(item_id)
        scored = topics.extract(texts, it['title'], it['abstract'], self.TOPIC_LIMIT)
        with self.lock:
            self.db.execute('delete from topics where item_id=?', (item_id,))
            for term, weight in scored.items():
                self.db.execute('insert into topics values(?,?,?)', (item_id, term, float(weight)))
            if commit: self.db.commit()
        return scored

    def item_topics(self, item_id):
        rows = self.q('select term,weight from topics where item_id=? order by weight desc,term', (item_id,))
        return [(r['term'], r['weight']) for r in rows]

    RELATED_TAG, RELATED_TAG_CAP, RELATED_CITE, RELATED_AUTHOR = 0.3, 0.6, 0.5, 0.2

    def related(self, item_id, limit=12):
        """Library items related by topic terms, tags, citations and authors. Excludes self and trash."""
        with self.lock:  # one consistent snapshot across topics/tags/refs/creators, like citation_graph
            return self._related(item_id, limit)

    def _related(self, item_id, limit):
        it = self.item(item_id)
        own = dict(self.item_topics(item_id))
        norm = math.sqrt(sum(w * w for w in own.values())) or 1.0
        scores, reasons = {}, {}
        def add(iid, points, reason):
            if iid == item_id: return
            scores[iid] = scores.get(iid, 0) + points
            r = reasons.setdefault(iid, [])
            if reason not in r: r.append(reason)
        # topic cosine over stored weights (topics table is top-N per item, so the full scan stays small)
        if own:
            cand = {}
            for r in self.q("select t.item_id,t.term,t.weight from topics t join items i on i.id=t.item_id where i.deleted=0"):
                cand.setdefault(r['item_id'], {})[r['term']] = r['weight']
            cand.pop(item_id, None)
            for iid, terms in cand.items():
                common = set(own) & set(terms)
                if not common: continue
                dot = sum(own[t] * terms[t] for t in common)
                onorm = math.sqrt(sum(w * w for w in terms.values()))
                add(iid, dot / (norm * onorm), 'テーマ語')
        # shared tags (capped so tag count cannot outrank a strong topic match)
        own_tags = {t.lower() for t in it['tags']}
        if own_tags:
            shared_tags = {}
            for r in self.q("select t.item_id,t.tag from tags t join items i on i.id=t.item_id where i.deleted=0 and t.item_id!=?", (item_id,)):
                if r['tag'].lower() in own_tags: shared_tags.setdefault(r['item_id'], set()).add(r['tag'].lower())
            for iid, ts in shared_tags.items():
                add(iid, min(self.RELATED_TAG * len(ts), self.RELATED_TAG_CAP), 'タグ一致')
        # citations both ways (existing inference: refs text matching / title-DOI backlink)
        refs_text = ' '.join(r['raw'] for r in self.q('select raw from refs where item_id=?', (item_id,)))[:200000]
        for m in self.match_text(refs_text, exclude=item_id):
            add(m, self.RELATED_CITE, 'この論文の参考文献')
        for r in self.cited_by(item_id): add(r['id'], self.RELATED_CITE, 'この論文を引用')
        # shared authors
        own_authors = {a['norm'] for a in self.q('select norm from creators where item_id=? and norm!=""', (item_id,))}
        if own_authors:
            marks = ','.join('?' * len(own_authors))
            for r in self.q(f"select distinct c.item_id,c.norm from creators c join items i on i.id=c.item_id "
                            f"where i.deleted=0 and c.item_id!=? and c.norm in ({marks})", [item_id] + list(own_authors)):
                add(r['item_id'], self.RELATED_AUTHOR, '共通著者')
        out = []
        for iid, score in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]:
            rows = self.q('select id,title,year,venue from items where id=? and deleted=0', (iid,))
            if not rows: continue
            shared = [t for t, _ in sorted(own.items(), key=lambda kv: -kv[1]) if t in
                      {r['term'] for r in self.q('select term from topics where item_id=?', (iid,))}][:5]
            it2 = rows[0]
            it2['score'] = round(score, 3); it2['reasons'] = reasons[iid]; it2['shared_terms'] = shared
            out.append(it2)
        return out

    FIELDS = ('type', 'title', 'year', 'venue', 'doi', 'arxiv', 'url', 'abstract', 'note')

    def update(self, item_id, fields):
        self.item(item_id)
        with self.lock:
            for k, v in fields.items():
                if k in self.FIELDS: self.db.execute(f'update items set {k}=?,modified=? where id=?', (str(v)[:200000], time.time(), item_id))
            if 'authors' in fields: self._set_creators(item_id, [str(a) for a in fields['authors']])
            if 'tags' in fields:
                self.db.execute('delete from tags where item_id=?', (item_id,))
                for t in fields['tags']:
                    t = str(t).strip()[:100]
                    if t: self.db.execute('insert or ignore into tags values(?,?)', (item_id, t))
            if 'collections' in fields:
                self.db.execute('delete from collection_items where item_id=?', (item_id,))
                for c in fields['collections']: self.db.execute('insert or ignore into collection_items values(?,?)', (int(c), item_id))
            if 'deleted' in fields: self.db.execute('update items set deleted=? where id=?', (1 if fields['deleted'] else 0, item_id))
            if 'opened' in fields:
                self.db.execute('update items set opened=? where id=?', (time.time(), item_id))
                reading.add(self, item_id, {'kind': 'opened'}, observed=True)
            self.db.commit()
        return self.item(item_id, True)

    def set_citations(self, item_id, count, source):
        it = self.item(item_id)
        extra = it.get('extra') or {}
        extra['cited_by_src'] = str(source)[:40]
        with self.lock:
            now = time.time()
            self.db.execute('update items set cited_by=?, cited_at=?, extra=?, modified=? where id=?', (int(count), now, json.dumps(extra), now, item_id))
            self.db.commit()
        return self.item(item_id, True)

    ARXIV_VENUES = ('', 'arxiv', 'arxiv (cornell university)')

    def apply_publication(self, item_id, details, *, overwrite_citations=False):
        """Persist high-confidence publication fields. Never changes doi/arxiv; venue only if empty/arXiv placeholder.
        Affiliations and provenance go in extra.publication. Does not invent PI/lab roles."""
        it = self.item(item_id)
        extra = dict(it.get('extra') or {})
        now = time.time()
        status = details.get('status') or ('matched' if details.get('found') else 'no_match')
        pub = {
            'status': status, 'at': now, 'source': str(details.get('source') or 'OpenAlex')[:40],
            'source_url': details.get('source_url') or '', 'published': bool(details.get('published')),
            'venue': details.get('venue') or '', 'citations': details.get('citations'), 'year': details.get('year'),
            'authors': details.get('authors') or [], 'error': details.get('error') or '',
        }
        extra['publication'] = pub
        fields = {}
        venue = (details.get('venue') or '').strip()
        cur = (it.get('venue') or '').strip()
        if details.get('published') and venue and cur.lower() in self.ARXIV_VENUES:
            fields['venue'] = venue
        count = details.get('citations')
        with self.lock:
            if fields:
                for k, v in fields.items():
                    self.db.execute(f'update items set {k}=?,modified=? where id=?', (str(v)[:200000], now, item_id))
            if isinstance(count, int) and (overwrite_citations or it.get('cited_by') is None):
                extra['cited_by_src'] = pub['source']
                self.db.execute('update items set cited_by=?, cited_at=?, modified=? where id=?', (int(count), now, now, item_id))
            self.db.execute('update items set extra=?, modified=? where id=?', (json.dumps(extra, ensure_ascii=False), now, item_id))
            self.db.commit()
        return self.item(item_id, True)

    def purge(self, item_id):
        it = self.item(item_id)
        if not it['deleted']: raise ValueError('ゴミ箱のアイテムだけ完全削除できます。')
        with self.lock:
            for t in ('creators', 'tags', 'collection_items', 'annotations', 'refs', 'page_text', 'chats', 'topics', 'citing_works'):
                self.db.execute(f'delete from {t} where item_id=?', (item_id,))
            # conversations outlive the paper; drop the link so a reused id never points at another paper
            for r in self.db.execute('select c.id, c.messages from conversations c join conversation_items ci on ci.conversation_id=c.id where ci.item_id=?', (item_id,)).fetchall():
                messages = [{**m, 'item_id': None} if m.get('item_id') == item_id else m for m in json.loads(r['messages'])]
                self.db.execute('update conversations set messages=? where id=?', (json.dumps(messages, ensure_ascii=False), r['id']))
            self.db.execute('delete from conversation_items where item_id=?', (item_id,))
            if self.fts: self.db.execute('delete from fts where item_id=?', (item_id,))
            self.db.execute('update vocab set item_id=null where item_id=?', (item_id,))
            self.db.execute('update reading_events set item_id=null where item_id=?', (item_id,))
            self.db.execute('update reading_events set trigger_item_id=null where trigger_item_id=?', (item_id,))
            self.db.execute('delete from items where id=?', (item_id,)); self.db.commit()
        if it['file']: (self.files / it['file']).unlink(missing_ok=True)
        shutil.rmtree(self.cache / str(item_id), ignore_errors=True)

    # ---------- collections / tags / authors
    def collections(self):
        rows = self.q('''with recursive descendants(root,id) as (
            select id,id from collections union select d.root,c.id from descendants d join collections c on c.parent_id=d.id)
            select c.id,c.name,c.parent_id,count(distinct i.id) count from collections c
            left join descendants d on d.root=c.id left join collection_items ci on ci.collection_id=d.id
            left join items i on i.id=ci.item_id and i.deleted=0 group by c.id order by c.name''')
        return rows

    def add_collection(self, name, parent=None):
        name = str(name).strip()[:200]
        if not name: raise ValueError('コレクション名を入力してください。')
        return self.x('insert into collections(name,parent_id) values(?,?)', (name, parent)).lastrowid

    def rename_collection(self, cid, name): self.x('update collections set name=? where id=?', (str(name).strip()[:200], cid))

    def delete_collection(self, cid):
        with self.lock:
            kids = [r['id'] for r in self.q('select id from collections where parent_id=?', (cid,))]
            for k in kids: self.delete_collection(k)
            self.db.execute('delete from collection_items where collection_id=?', (cid,))
            self.db.execute('delete from collections where id=?', (cid,)); self.db.commit()

    def file_into(self, cid, item_ids):
        with self.lock:
            for i in item_ids: self.db.execute('insert or ignore into collection_items values(?,?)', (cid, int(i)))
            self.db.commit()

    def tag_list(self):
        return self.q('select tag,count(*) count from tags join items on items.id=tags.item_id where deleted=0 group by tag order by tag')

    def authors(self, limit=300):
        return self.q('select norm,min(name) name,count(*) count from creators join items on items.id=creators.item_id where deleted=0 and norm!="" group by norm order by count desc,name limit ?', (limit,))

    # ---------- annotations
    def annotations(self, item_id):
        rows = self.q('select * from annotations where item_id=? order by page,id', (item_id,))
        for r in rows: r['rects'] = json.loads(r['rects'])
        return rows

    def add_annotation(self, item_id, a):
        rects = [[float(v) for v in r[:4]] for r in a['rects'][:200]]
        if not rects: raise ValueError('範囲がありません。')
        color = a.get('color') if a.get('color') in COLORS else COLORS[0]
        aid = self.x('insert into annotations(item_id,page,color,rects,text,comment,created) values(?,?,?,?,?,?,?)',
                      (item_id, int(a['page']), color, json.dumps(rects), str(a.get('text', ''))[:5000], str(a.get('comment', ''))[:20000], time.time())).lastrowid
        reading.add(self, item_id, {'kind': 'highlighted'}, observed=True)
        return aid

    def edit_annotation(self, aid, a):
        if 'comment' in a: self.x('update annotations set comment=? where id=?', (str(a['comment'])[:20000], aid))
        if a.get('color') in COLORS: self.x('update annotations set color=? where id=?', (a['color'], aid))

    def delete_annotation(self, aid): self.x('delete from annotations where id=?', (aid,))

    # ---------- references
    def parse_refs(self, item_id, texts):
        entries = split_references(texts)
        with self.lock:
            self.db.execute('delete from refs where item_id=?', (item_id,))
            for i, (label, raw) in enumerate(entries):
                doi = re.search(r'10\.\d{4,9}/[^\s,;]+', raw)
                self.db.execute('insert into refs(item_id,pos,label,raw,doi,norm) values(?,?,?,?,?,?)',
                                (item_id, i, label, raw[:3000], doi.group(0).rstrip('.)]') if doi else '', norm_text(raw)))
            self.db.commit()
        return len(entries)

    def set_refs(self, item_id, entries):
        """Replace references with externally supplied (label, raw, doi) tuples (e.g. Crossref)."""
        with self.lock:
            self.db.execute('delete from refs where item_id=?', (item_id,))
            for i, (label, raw, doi) in enumerate(entries):
                self.db.execute('insert into refs(item_id,pos,label,raw,doi,norm) values(?,?,?,?,?,?)', (item_id, i, label, raw[:3000], doi, norm_text(raw)))
            self.db.commit()

    def _catalog(self):
        rows = self.q("select id,title,doi,arxiv from items where deleted=0")
        # Shared short PDF headings (e.g. six different "Computer Architecture"
        # lectures) cannot identify a specific work. Keep identifier matching.
        counts = {}
        for r in rows:
            r['key'] = match_key(r['title']); counts[r['key']] = counts.get(r['key'], 0) + 1
        return [(r['id'], '' if counts[r['key']] > 1 and len(r['title'].split()) <= 3 else r['key'], (r['doi'] or '').lower(), (r['arxiv'] or '').lower()) for r in rows]

    def _author_index(self):
        """norm -> (name, count, compiled pattern). Bounded pattern: no nested unbounded quantifiers."""
        stamp = self.q('select count(*) n, coalesce(max(rowid),0) m from creators')[0]
        if getattr(self, '_aidx', (None,))[0] == stamp: return self._aidx[1]
        out = {}
        for r in self.authors(5000):
            parts = r['norm'].split(' ')
            if len(parts) != 2 or len(parts[0]) < 2 or not parts[1]: continue
            last, ini = re.escape(parts[0]), re.escape(parts[1].upper())
            pat = re.compile(rf"\b{ini}(?:[a-z]+|\.)?(?:[ -]{{1,2}}[A-Z](?:[a-z]+|\.)?){{0,3}}\s{{1,3}}(?i:{last})\b|\b(?i:{last}),\s{{0,2}}{ini}\b")
            out[r['norm']] = (r['name'], r['count'], parts[0], pat)
        self._aidx = (stamp, out)
        return out

    def match_text(self, text, catalog=None, exclude=None):
        """Library items whose DOI / arXiv id / title appears in a reference-like text."""
        catalog = catalog or self._catalog(); n = norm_text(text); low = (text or '').lower(); hits = []
        for iid, title, doi, arxiv in catalog:
            if iid == exclude: continue
            if (doi and doi in low) or (arxiv and arxiv in low) or (len(title) >= 16 and title_in(title, n)): hits.append(iid)
        return hits

    def authors_in(self, text, index):
        low = text.lower(); found = []
        for key, (name, count, last, pat) in index.items():
            if last in low and pat.search(text): found.append({'norm': key, 'name': name, 'count': count})
        return found[:8]

    def refs(self, item_id):
        rows = self.q('select id,pos,label,raw,doi from refs where item_id=? order by pos', (item_id,))
        catalog = self._catalog(); index = self._author_index(); titles = {}
        for r in rows:
            r['matches'] = self.match_text(r['raw'], catalog, exclude=item_id)
            r['authors'] = self.authors_in(r['raw'], index)
            for m in r['matches']: titles[m] = None
        if titles:
            marks = ','.join('?' * len(titles))
            for t in self.q(f'select id,title,year,file from items where id in ({marks})', list(titles)):
                t['has_file'] = bool(t.pop('file'))
                titles[t['id']] = t
        for r in rows: r['matches'] = [titles[m] for m in r['matches'] if titles.get(m)]
        return rows

    # Later works citing an item (OpenAlex), kept so the panel shows them without searching again.
    def citing_works(self, item_id):
        rows = self.q('select fetched, data from citing_works where item_id=?', (item_id,))
        return {**json.loads(rows[0]['data']), 'fetched': rows[0]['fetched']} if rows else None

    def save_citing_works(self, item_id, data):
        now = time.time()
        self.x('insert or replace into citing_works(item_id, fetched, data) values (?,?,?)', (item_id, now, json.dumps(data)))
        return {**data, 'fetched': now}

    def cited_by(self, item_id):
        it = self.item(item_id); title = match_key(it['title']); doi = (it['doi'] or '').lower()
        clauses, args = [], []
        if len(title) >= 16: clauses.append('r.norm like ?'); args.append('%' + title + '%')
        if doi: clauses.append('lower(r.raw) like ?'); args.append('%' + doi + '%')
        if not clauses: return []
        catalog = [r for r in self._catalog() if r[0] == item_id]
        rows = self.q(f"select i.id,i.title,i.year,r.raw from refs r join items i on i.id=r.item_id where i.deleted=0 and i.id!=? and ({' or '.join(clauses)})", [item_id] + args)
        found = {}
        for row in rows:
            if item_id in self.match_text(row['raw'], catalog):
                found[row['id']] = {k: row[k] for k in ('id', 'title', 'year')}
        return list(found.values())

    def citation_graph(self):
        """Read-only graph of inferred citations between live library items."""
        with self.lock:
            nodes = self.decorate(self.q('select id,title,year,doi,arxiv,file,type from items where deleted=0 order by id'))
            refs = self.q('select r.id,r.item_id,r.label,r.raw,r.doi from refs r join items i on i.id=r.item_id where i.deleted=0 order by r.id')
            memberships = self.q('select ci.item_id,ci.collection_id from collection_items ci join items i on i.id=ci.item_id where i.deleted=0')
            cols = self.collections()
        groups = {}
        for row in memberships: groups.setdefault(row['item_id'], []).append(row['collection_id'])
        catalog = self._catalog()
        arxiv_patterns = {a: re.compile(re.escape(a) + r'(?![0-9])') for _, _, _, a in catalog if a}
        edges = {}; linked = 0
        for ref in refs:
            low = (ref['raw'] or '').lower(); normalized = norm_text(low)
            raw_dois = {m.rstrip('.)]}') for m in re.findall(r'\b10\.\d{4,9}/[^\s,;<>\"]+', low)}
            matches = []
            for iid, title, doi, arxiv in catalog:
                if iid == ref['item_id']: continue
                method = None
                if doi and (doi == (ref['doi'] or '').lower() or doi in raw_dois): method = 'doi'
                elif arxiv and arxiv in low and arxiv_patterns[arxiv].search(low): method = 'arxiv'
                elif len(title) >= 24 and title_in(title, normalized): method = 'title'
                if method: matches.append((iid, method))
            # An explicit identifier is stronger evidence than a shared title.
            identified = [m for m in matches if m[1] != 'title']
            matches = identified or matches
            if matches: linked += 1
            for iid, method in matches:
                key = (ref['item_id'], iid)
                edge = edges.setdefault(key, {'source': key[0], 'target': iid, 'methods': [], 'references': [], 'count': 0})
                edge['count'] += 1
                if method not in edge['methods']: edge['methods'].append(method)
                if len(edge['references']) < 3: edge['references'].append({'id': ref['id'], 'label': ref['label'], 'text': ref['raw'][:1500]})
        for node in nodes:
            node['collections'] = groups.get(node['id'], [])
            node.pop('file', None)
        return {'nodes': nodes, 'edges': list(edges.values()), 'collections': cols,
                'stats': {'references': len(refs), 'linked_references': linked, 'unmatched_references': len(refs) - linked}}

    # ---------- search
    def search(self, query, limit=60):
        query = query.strip()
        if not query: return []
        if self.fts and len(query) >= 3:
            phrase = '"' + query.replace('"', '""') + '"'
            rows = self.q("select item_id,page,snippet(fts,0,'⟦','⟧','…',18) snip from fts join items i on i.id=fts.item_id where fts match ? and i.deleted=0 order by rank limit ?", (phrase, limit))
        else:
            rows = self.q("select item_id,page,substr(body,max(1,instr(lower(body),lower(?))-60),160) snip from page_text join items i on i.id=item_id where body like ? and i.deleted=0 limit ?", (query, '%' + query + '%', limit))
        return rows

    def passages(self, keywords, limit=8):
        """Best pages for any of the keywords (for library-wide AI questions)."""
        scores = {}
        for k in keywords[:12]:
            k = str(k).strip()
            if len(k) < 2: continue
            for rank, r in enumerate(self.search(k, 30)):
                key = (r['item_id'], r['page']); scores[key] = scores.get(key, 0) + 1.0 / (rank + 1)
        best = sorted(scores, key=lambda k: -scores[k])[:limit]; out = []
        for iid, page in best:
            body = self.q('select body from page_text where item_id=? and page=?', (iid, page))
            it = self.q('select title from items where id=?', (iid,))
            if body and it: out.append({'item_id': iid, 'page': page, 'title': it[0]['title'], 'text': body[0]['body'][:2500]})
        return out

    def page_texts(self, item_id):
        return [r['body'] for r in self.q('select body from page_text where item_id=? order by page', (item_id,))]

    # ---------- vocabulary
    def vocab(self, query='', due=False, item_id=None):
        where, args = ['1'], []
        if query: where.append('(term like ? or meaning like ? or context like ?)'); args += ['%' + query + '%'] * 3
        if due: where.append('due<=?'); args.append(time.time())
        if item_id: where.append('item_id=?'); args.append(item_id)
        return self.q(f"select v.*,(select title from items where id=v.item_id) source from vocab v where {' and '.join(where)} order by {'due' if due else 'created desc'} limit 5000", args)

    def add_vocab(self, v):
        term = str(v.get('term', '')).strip()[:300]
        if not term: raise ValueError('単語が空です。')
        n = norm_text(term) or term.lower()
        same = self.q('select id from vocab where norm=?', (n,))
        if same:
            self.edit_vocab(same[0]['id'], {k: v[k] for k in ('meaning', 'detail', 'context', 'color') if v.get(k)})
            return same[0]['id'], False
        vid = self.x('insert into vocab(term,norm,meaning,detail,context,item_id,page,created,due,color) values(?,?,?,?,?,?,?,?,?,?)',
                     (term, n, str(v.get('meaning', ''))[:2000], str(v.get('detail', ''))[:10000], str(v.get('context', ''))[:2000],
                      v.get('item_id'), v.get('page'), time.time(), time.time(), v.get('color') if v.get('color') in COLORS else None)).lastrowid
        return vid, True

    def edit_vocab(self, vid, v):
        if v.get('color') in COLORS:
            self.x('update vocab set color=? where id=?', (v['color'], vid))
        for k in ('term', 'meaning', 'detail', 'context'):
            if k in v: self.x(f'update vocab set {k}=? where id=?', (str(v[k])[:10000], vid))
        if 'term' in v: self.x('update vocab set norm=? where id=?', (norm_text(v['term']) or str(v['term']).lower(), vid))

    def review_vocab(self, vid, grade):
        row = self.q('select level from vocab where id=?', (vid,))
        if not row: raise KeyError('単語が見つかりません。')
        level = {'again': 0, 'hard': max(0, row[0]['level']), 'good': row[0]['level'] + 1}.get(grade)
        if level is None: raise ValueError('評価が不正です。')
        level = min(level, len(INTERVALS) - 1)
        due = time.time() + (INTERVALS[level] * 86400 if grade != 'again' else 600)
        self.x('update vocab set level=?,due=?,reviews=reviews+1 where id=?', (level, due, vid))

    def delete_vocab(self, vid): self.x('delete from vocab where id=?', (vid,))

    # ---------- conversations (independent of papers; each message records the paper it referred to)
    def migrate_chats(self):
        """Copy the old one-chat-per-paper rows into conversations once. The chats rows are left untouched."""
        rows = self.db.execute('select item_id, messages, modified from chats where item_id not in '
                               '(select legacy_item from conversations where legacy_item is not null)').fetchall()
        for r in rows:
            try: messages = json.loads(r['messages'])
            except ValueError: continue
            messages = [{**m, 'item_id': r['item_id']} for m in messages if isinstance(m, dict)]
            if not any(m.get('role') == 'user' for m in messages): continue
            cur = self.db.execute('insert into conversations(title,messages,created,modified,legacy_item) values(?,?,?,?,?)',
                                  (conversation_title(messages), json.dumps(messages, ensure_ascii=False), r['modified'], r['modified'], r['item_id']))
            self.db.execute('insert or ignore into conversation_items values(?,?)', (cur.lastrowid, r['item_id']))

    def conversations(self, item_id=None):
        where = 'where c.id in (select conversation_id from conversation_items where item_id=?)' if item_id is not None else ''
        rows = self.q(f'select c.id, c.title, c.messages, c.modified from conversations c {where} order by c.modified desc', (item_id,) if item_id is not None else ())
        items = {}
        for r in self.q('select ci.conversation_id, i.id, i.title from conversation_items ci join items i on i.id=ci.item_id order by i.title'):
            items.setdefault(r['conversation_id'], []).append({'id': r['id'], 'title': r['title']})
        out = []
        for r in rows:
            questions = [str(m.get('content', '')) for m in json.loads(r['messages']) if m.get('role') == 'user']
            out.append({'id': r['id'], 'title': r['title'], 'questions': questions, 'modified': r['modified'], 'items': items.get(r['id'], [])})
        return out

    def conversation(self, cid):
        r = self.q('select * from conversations where id=?', (cid,))
        if not r: raise KeyError('会話が見つかりません。')
        items = self.q('select i.id, i.title from conversation_items ci join items i on i.id=ci.item_id where ci.conversation_id=? order by i.title', (cid,))
        return {'id': cid, 'title': r[0]['title'], 'messages': json.loads(r[0]['messages']), 'modified': r[0]['modified'], 'items': [dict(i) for i in items]}

    def save_conversation(self, messages, cid=None, modified=None):
        if not isinstance(messages, list): raise ValueError('会話の形式が不正です。')
        # pasted images are not stored, only how many there were (image_count)
        keep = ('role', 'content', 'chips', 'sources', 'item_id', 'item_title', 'image_count')
        messages = [{k: m[k] for k in keep if k in m} for m in messages if isinstance(m, dict) and m.get('role') in ('user', 'assistant')][-60:]
        for m in messages:
            if not isinstance(m.get('item_id'), int): m['item_id'] = None
            if 'image_count' in m and not (type(m['image_count']) is int and 0 < m['image_count'] <= 20): del m['image_count']
        linked = {m['item_id'] for m in messages if m['item_id'] is not None}
        now = time.time(); body = json.dumps(messages, ensure_ascii=False)
        with self.lock:
            if cid is None:
                stamp = min(float(modified), now) if isinstance(modified, (int, float)) and modified > 0 else now
                cid = self.db.execute('insert into conversations(title,messages,created,modified) values(?,?,?,?)', (conversation_title(messages), body, stamp, stamp)).lastrowid
            elif not self.db.execute('update conversations set title=?,messages=?,modified=? where id=?', (conversation_title(messages), body, now, cid)).rowcount:
                raise KeyError('会話が見つかりません。')
            self.db.execute('delete from conversation_items where conversation_id=?', (cid,))
            known = {r[0] for r in self.db.execute(f'select id from items where id in ({",".join("?" * len(linked))})', tuple(linked))} if linked else set()
            self.db.executemany('insert into conversation_items values(?,?)', [(cid, i) for i in known])
            self.db.commit()
        return cid

    def delete_conversation(self, cid):
        with self.lock:
            self.db.execute('delete from conversation_items where conversation_id=?', (cid,))
            self.db.execute('delete from conversations where id=?', (cid,)); self.db.commit()

    # ---------- export
    def bibtex(self, item_ids):
        out, used = [], set()
        for iid in item_ids:
            it = self.item(iid); key = citekey(it, used); used.add(key)
            kind = {'conference': 'inproceedings', 'book': 'book', 'thesis': 'phdthesis', 'preprint': 'misc', 'report': 'techreport'}.get(it['type'], 'article')
            venue_field = {'inproceedings': 'booktitle', 'article': 'journal', 'book': 'publisher', 'techreport': 'institution'}.get(kind, 'howpublished')
            fields = [('author', ' and '.join(it['authors'])), ('year', it['year']), (venue_field, it['venue']),
                      ('doi', it['doi']), ('eprint', it['arxiv']), ('url', it['url'])]
            # title keeps its case via an extra brace pair added after escaping
            body = ',\n'.join([f'  title = {{{{{bib_escape(it["title"])}}}}}'] * bool(it['title']) + [f'  {k} = {{{bib_verbatim(v) if k in ("doi", "eprint", "url") else bib_escape(v)}}}' for k, v in fields if v])
            out.append(f'@{kind}{{{key},\n{body}\n}}')
        return '\n\n'.join(out) + '\n'


def conversation_title(messages):
    first = next((str(m.get('content', '')) for m in messages if m.get('role') == 'user'), '')
    return re.sub(r'\s+', ' ', first).strip()[:200]


def bib_escape(v):
    """Neutralise TeX control characters from imported metadata (e.g. \\input, unbalanced braces)."""
    table = {'\\': r'\textbackslash{}', '{': r'\{', '}': r'\}', '&': r'\&', '%': r'\%', '#': r'\#', '_': r'\_', '$': r'\$', '^': r'\^{}', '~': r'\~{}'}
    return ''.join(table.get(c, c) for c in str(v).replace('\n', ' '))


def bib_verbatim(v):
    """URL/DOI fields are verbatim in biblatex: drop characters that could close the field or start a command."""
    return re.sub(r'[{}\\%\s]', '', str(v))


def citekey(it, used=()):
    last = norm_author(it['authors'][0]).split(' ')[0] if it['authors'] else 'anon'
    last = re.sub(r'[^a-z]', '', last) or 'anon'
    word = next((w for w in re.findall(r'[A-Za-z]+', it['title']) if w.lower() not in {'a', 'an', 'the', 'on', 'of', 'for', 'and', 'in', 'to', 'with'}), '')
    base = f"{last}{re.sub(r'[^0-9]', '', it['year'])[:4]}{word.lower()}"; key = base; n = 0
    while key in used: n += 1; key = base + chr(96 + n)
    return key


# 見出しの行に 1 件目が続く「9. REFERENCES [1] M. Ahn, …」（ACM の 2 段組）も見出しとみなす
HEADING = re.compile(r'^\s*(?:\d+\.?|[IVX]+\.)?\s*(references|bibliography|works cited|literature cited|参考文献|引用文献)(?:\s*:?\s*$|[ \t]*:?[ \t]*(?=\[1\]\s))', re.I | re.M)
STOP = re.compile(r'^\s*(?:[A-Z]\.?|\d+\.?|[IVX]+\.)?\s*(appendix|supplementary material|acknowledg(?:e)?ments?|付録)\b', re.I | re.M)


def split_references(texts):
    """Find the bibliography in page texts and split it into (label, entry) pairs."""
    full = '\n'.join(texts)
    heads = list(HEADING.finditer(full))
    if not heads: return []
    body = full[heads[-1].end():]
    stop = STOP.search(body)
    if stop and stop.start() > 200: body = body[:stop.start()]
    body = body[:300000]
    entries = []
    numbered = list(re.finditer(r'(?:^|\n)\s*\[(\d{1,4})\]\s*', body))
    # 見出しと同じ行の [1] は、番号付きの一覧に分けられたときだけ使う（短い VLSI 論文の「[1] … [2] …」が改行なしで続く形は図の説明ごと 1 件の塊になる）
    if body.startswith('[1]') and len(numbered) < 2: return []
    if len(numbered) >= 2:
        for i, m in enumerate(numbered):
            end = numbered[i + 1].start() if i + 1 < len(numbered) else len(body)
            entries.append((m.group(1), body[m.end():end]))
    else:
        dotted = list(re.finditer(r'(?:^|\n)\s*(\d{1,4})\.\s+(?=[A-Z぀-鿿])', body))
        seq = [m for i, m in enumerate(dotted) if int(m.group(1)) == i + 1] if dotted else []
        if len(seq) >= 2 and len(seq) >= .6 * len(dotted):
            for i, m in enumerate(seq):
                end = seq[i + 1].start() if i + 1 < len(seq) else len(body)
                entries.append((m.group(1), body[m.end():end]))
        else:
            # author-year: a new entry starts on a line beginning with "Surname, X." / "Surname X" after a line ending with "."
            lines = [l.strip() for l in body.split('\n') if l.strip()]
            cur = ''
            for l in lines:
                starts = re.match(r"^[A-ZÀ-ɏ][A-Za-zÀ-ɏ'\-]+,?\s+(?:[A-Z]\.|[A-Z][a-z]+)", l)
                if cur and starts and re.search(r'[.)]$', cur): entries.append(('', cur)); cur = l
                else: cur = (cur + ' ' + l).strip()
            if cur: entries.append(('', cur))
    out = []
    for label, e in entries:
        e = re.sub(r'-\n(?=[a-z])', '', e); e = re.sub(r'\s+', ' ', e).strip()
        if 15 <= len(e) <= 3000: out.append((label, e))
    return out[:1500]


# 参考文献欄の番号。古い IEEE の OCR は [1] を [l] と読む
REF_LABEL = re.compile(r'\s*[\[［]\s*(\d{1,4}|[lI])\s*[\]］]')


def _rows(runs):
    """Text-layer runs grouped into lines (top line first), each line left to right: [center, height, runs]."""
    rows = []
    for r in sorted((r for r in runs if r['b'][3] > r['b'][1] and r['t'].strip()), key=lambda r: -(r['b'][1] + r['b'][3])):
        c, h = (r['b'][1] + r['b'][3]) / 2, r['b'][3] - r['b'][1]
        if rows and rows[-1][0] - c < .4 * min(h, rows[-1][1]): rows[-1][2].append(r)
        else: rows.append([c, h, [r]])
    for row in rows: row[2].sort(key=lambda r: r['b'][0])
    return rows


def _join(runs, h):
    out, end = '', None
    for r in runs:
        if out and not out[-1].isspace() and not r['t'][:1].isspace() and r['b'][0] - end > .15 * h: out += ' '
        out += r['t']; end = r['b'][2]
    return out.strip()


def printed_reference(layer, label):
    """The entry printed as [label] in a reference list on one text-layer page ({'box', 'runs'}), read from positions:
    right of the label, down to the next label of the same column. Text order is not used (scanned IEEE papers put the
    label column after all entries). A label needs another label in its column, so a body line starting "[7]" is not one."""
    runs = layer.get('runs') or []
    labels = []  # (number, x0, center, height) of the label's own runs: a line also holds the other column
    for _, h, rs in _rows(runs):
        part = []
        for r in rs + [None]:
            if part and (r is None or r['b'][0] - max(x['b'][2] for x in part) > .6 * h):
                m = REF_LABEL.match(_join(part, h))
                if m:
                    y0, y1 = min(x['b'][1] for x in part), max(x['b'][3] for x in part)
                    labels.append((str(int(m.group(1))) if m.group(1).isdigit() else '1', part[0]['b'][0], (y0 + y1) / 2, y1 - y0))
                part = []
            if r: part.append(r)
    box = layer.get('box') or [0, 0, 612, 792]; mid = (box[0] + box[2]) / 2
    center = lambda r: (r['b'][1] + r['b'][3]) / 2
    for number, x0, c, h in labels:
        if number != label: continue
        column = [o for o in labels if o[2] != c and abs(o[1] - x0) < 1.2 * h]
        if not column: continue
        below = [o for o in column if o[2] < c - .5 * h]
        stop = max((o[2] + .5 * o[3] for o in below), default=c - 30 * h)
        band = [r for r in runs if r['b'][0] >= x0 - .6 * h and stop < center(r) < c + .5 * h]
        # two columns: nothing in the band crosses the middle of the page
        right = mid if x0 < mid and not any(r['b'][0] < mid - 2 and r['b'][2] > mid + 2 for r in band) else box[2]
        lines, prev = [], None
        for lc, lh, rs in _rows([r for r in band if r['b'][0] < right]):
            line = _join(rs, lh)
            if prev is not None and (prev - lc > 1.8 * lh or REF_LABEL.match(line) or len(lines) >= 25): break
            lines.append(line); prev = lc
        text = ''
        for line in lines:
            if text.endswith('-'): text = text[:-1] + line if line[:1].islower() else text + line
            else: text = f'{text} {line}' if text else line
        m = REF_LABEL.match(text)
        text = re.sub(r'\s+', ' ', text[m.end():] if m else text).strip()
        if len(text) >= 4: return {'label': label, 'text': text[:3000], 'top': round(c + .5 * h, 2)}
    return None


def same_entry(a, b):
    """Whether two reference strings name the same work: most words of the shorter one appear in the other."""
    wa, wb = (set(re.findall(r'[a-z]{3,}', unicodedata.normalize('NFKC', s or '').lower())) for s in (a, b))
    small = min(len(wa), len(wb))
    return small >= 3 and len(wa & wb) >= .6 * small
