"""Explicit, user-triggered metadata lookups (Crossref / arXiv / PDF URL) and Zotero migration."""
import html, http.client, ipaddress, json, os, re, socket, sqlite3, unicodedata, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

UA = 'folio/1.0 (local reference manager)'
DOI_RE = re.compile(r'(10\.\d{4,9}/[^\s"<>]+)', re.I)
ARXIV_RE = re.compile(r'(?:arxiv\.org/(?:abs|pdf)/|arxiv:\s*)?(\d{4}\.\d{4,5})(?:v\d+)?', re.I)
TYPES = {'journal-article': 'article', 'proceedings-article': 'conference', 'book': 'book', 'book-chapter': 'book',
         'posted-content': 'preprint', 'dissertation': 'thesis', 'report': 'report'}


def is_public(addr):
    ip = ipaddress.ip_address(addr.split('%')[0])
    if ip.version == 6 and ip.ipv4_mapped: ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def public_host(host):
    """Refuse loopback / private / link-local targets so URL import cannot reach local services."""
    try: infos = socket.getaddrinfo(host, None)
    except socket.gaierror: raise ValueError('ホスト名を解決できません。')
    if not infos or not all(is_public(info[4][0]) for info in infos): raise ValueError('ローカル・プライベートアドレスへの取得は許可されません。')


class _PeerCheck:
    """Re-check the address actually connected to (defeats DNS rebinding between check and connect)."""
    def connect(self):
        super().connect()
        if not is_public(self.sock.getpeername()[0]):
            self.sock.close(); raise ValueError('ローカル・プライベートアドレスへの取得は許可されません。')


class _HTTPConnection(_PeerCheck, http.client.HTTPConnection): pass
class _HTTPSConnection(_PeerCheck, http.client.HTTPSConnection): pass


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req): return self.do_open(_HTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req): return self.do_open(_HTTPSConnection, req, context=self._context)


class CheckedRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 5
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        if u.scheme not in ('http', 'https') or u.username or u.password: raise ValueError('リダイレクト先が不正です。')
        if publisher_host(newurl): raise ValueError(MANUAL_PDF_MESSAGE)
        public_host(u.hostname)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit=5 * 1024 * 1024, accept='*/*', timeout=30):
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password: raise ValueError('URLが不正です。')
    if publisher_host(url): raise ValueError(MANUAL_PDF_MESSAGE)
    public_host(u.hostname)
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': accept})
    # Unredirected: the key never follows a redirect to another host.
    if u.hostname == 'api.openalex.org' and (key := openalex_key()): req.add_unredirected_header('Authorization', 'Bearer ' + key)
    # No environment proxies: the peer check must see the real destination.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _HTTPHandler(), _HTTPSHandler(), CheckedRedirect())
    with opener.open(req, timeout=timeout) as r:
        data = r.read(limit + 1)
        if len(data) > limit: raise ValueError('取得サイズの上限を超えました。')
        return data, r.headers.get('Content-Type', ''), r.geturl()


def clean_doi(s):
    m = DOI_RE.search(urllib.parse.unquote(s or ''))
    return m.group(1).rstrip('.,;)]') if m else ''


def crossref(doi):
    data, _, _ = fetch('https://api.crossref.org/works/' + urllib.parse.quote(doi, safe='/'), accept='application/json')
    m = json.loads(data)['message']
    authors = [' '.join(x for x in (a.get('given'), a.get('family')) if x) or a.get('name', '') for a in m.get('author', [])]
    year = ''
    for k in ('published-print', 'published-online', 'issued'):
        parts = (m.get(k) or {}).get('date-parts') or [[None]]
        if parts[0] and parts[0][0]: year = str(parts[0][0]); break
    if not year:  # 'created' is the DOI registration date (often years later); a year in the proceedings name is closer
        named = re.search(r'\b(?:19|20)\d{2}\b', ' '.join([(m.get('event') or {}).get('name', '')] + (m.get('container-title') or [])))
        parts = (m.get('created') or {}).get('date-parts') or [[None]]
        year = named.group(0) if named else str(parts[0][0]) if parts[0] and parts[0][0] else ''
    # IEEE conference DOIs carry the meeting year (10.1109/fpga.1997.624604); Crossref dates many 1990s proceedings to their 2002 digitization
    ieee = re.match(r'10\.1109/[a-z0-9-]+\.((?:19|20)\d{2})\.', (m.get('DOI') or doi).lower())
    if ieee and (not year or ieee.group(1) < year): year = ieee.group(1)
    abstract = re.sub(r'<[^>]+>', ' ', m.get('abstract', '')); abstract = re.sub(r'\s+', ' ', html.unescape(abstract)).strip()
    refs = []
    for i, r in enumerate(m.get('reference', [])[:1500]):
        raw = r.get('unstructured') or ', '.join(str(r[k]) for k in ('author', 'article-title', 'volume-title', 'journal-title', 'year') if r.get(k))
        if r.get('DOI') and r['DOI'] not in raw: raw += ' doi:' + r['DOI']
        if raw: refs.append((str(i + 1), raw, r.get('DOI', '')))
    # ACM records split "RAMP: Resource-aware mapping for CGRAs" into title "RAMP" and a subtitle
    title = html.unescape(' '.join(m.get('title') or [''])); subtitle = html.unescape(' '.join(m.get('subtitle') or []))
    if subtitle and title_key(subtitle) not in title_key(title): title = f'{title}: {subtitle}' if title else subtitle
    return {'title': title, 'authors': authors, 'year': year,
            'venue': html.unescape(html.unescape((m.get('container-title') or [''])[0])), 'doi': m.get('DOI', doi), 'url': m.get('URL', ''),
            'abstract': abstract, 'type': TYPES.get(m.get('type'), 'article')}, refs


def arxiv(aid):
    data, _, _ = fetch('https://export.arxiv.org/api/query?id_list=' + urllib.parse.quote(aid), accept='application/atom+xml')
    ns = {'a': 'http://www.w3.org/2005/Atom', 'x': 'http://arxiv.org/schemas/atom'}
    e = ET.fromstring(data).find('a:entry', ns)
    if e is None or e.find('a:title', ns) is None: raise ValueError('arXivに該当がありません。')
    t = lambda p: re.sub(r'\s+', ' ', (e.findtext(p, '', ns) or '')).strip()
    doi = t('x:doi')
    venue = t('x:journal_ref')
    if doi:
        try:
            published, _ = crossref(doi)
            venue = published.get('venue') or venue
        except Exception:
            pass  # arXiv and its PDF remain usable if Crossref is unavailable.
    return {'title': t('a:title'), 'authors': [re.sub(r'\s+', ' ', a.findtext('a:name', '', ns)).strip() for a in e.findall('a:author', ns)],
            'year': t('a:published')[:4], 'venue': venue or 'arXiv', 'arxiv': aid, 'doi': doi, 'abstract': t('a:summary'),
            'url': 'https://arxiv.org/abs/' + aid, 'type': 'preprint'}


def title_key(value):
    return re.sub(r'[^a-z0-9]', '', (value or '').lower())


def is_arxiv_doi(doi):
    return '10.48550/arxiv.' in (doi or '').lower()


def is_published_work(work):
    """True only for journal/proceedings records that are not arXiv/repository deposits."""
    doi = (work.get('doi') or '').lower()
    source = ((work.get('primary_location') or {}).get('source') or {})
    return work.get('type') in ('article', 'proceedings-article') and not is_arxiv_doi(doi) and source.get('type') != 'repository'


def _authors_from_openalex(work):
    authors = []
    for entry in work.get('authorships') or []:
        name = (entry.get('author') or {}).get('display_name') or ''
        institutions = list(dict.fromkeys(i.get('display_name') for i in entry.get('institutions') or [] if i.get('display_name')))
        raw_affiliations = list(dict.fromkeys(a for a in entry.get('raw_affiliation_strings') or [] if isinstance(a, str) and a))
        if name: authors.append({'name': name, 'institutions': institutions, 'affiliations': raw_affiliations})
    return authors


def _from_openalex_work(work, status='matched', source='OpenAlex'):
    loc = ((work.get('primary_location') or {}).get('source') or {})
    source_url = work.get('id') or ''
    if not re.fullmatch(r'https://openalex\.org/W[0-9]+', source_url): source_url = ''
    venue = loc.get('display_name') or ''
    if venue.lower() in ('arxiv', 'arxiv (cornell university)'): venue = ''
    published = bool(is_published_work(work))
    if not published: venue = ''  # never treat a preprint/repository as the published venue
    n = work.get('cited_by_count')
    return {'found': status == 'matched', 'status': status, 'source': source,
            'title': work.get('title') or '', 'published': published, 'venue': venue,
            'year': work.get('publication_year'), 'doi': clean_doi(work.get('doi') or ''),
            'citations': n if isinstance(n, int) else None, 'source_url': source_url,
            'authors': _authors_from_openalex(work)}


def _pick_unambiguous(matches):
    """Keep one work only when exact matches do not conflict on published DOI/venue."""
    if not matches: return None, 'no_match'
    published = [w for w in matches if is_published_work(w)]
    pool = published or matches
    venues, dois = set(), set()
    for w in published:
        v = (((w.get('primary_location') or {}).get('source') or {}).get('display_name') or '').strip().lower()
        d = clean_doi(w.get('doi') or '').lower()
        if v and v not in ('arxiv', 'arxiv (cornell university)'): venues.add(v)
        if d and not is_arxiv_doi(d): dois.add(d)
    if len(venues) > 1 or len(dois) > 1: return None, 'ambiguous'
    w = max(pool, key=lambda work: (bool(is_published_work(work)), bool(work.get('authorships')), work.get('cited_by_count') or 0))
    return w, 'matched'


def publication_by_doi(doi):
    """OpenAlex work for a DOI. No arXiv API. status: matched|no_match|api_error."""
    doi = clean_doi(doi)
    if not doi: return {'found': False, 'status': 'no_match', 'source': 'OpenAlex', 'authors': []}
    try:
        raw, _, _ = fetch('https://api.openalex.org/works/doi:' + urllib.parse.quote(doi, safe='/') + _mailto('?'),
                          accept='application/json', timeout=20)
        work = json.loads(raw)
        if not isinstance(work, dict) or not work.get('id'): return {'found': False, 'status': 'no_match', 'source': 'OpenAlex', 'authors': []}
        out = _from_openalex_work(work)
        # Crossref venue fills gaps when OpenAlex only has a repository/preprint shell.
        if not out['venue'] and not is_arxiv_doi(doi):
            try:
                cr, _ = crossref(doi)
                if (cr.get('venue') or '').strip() and cr['venue'].lower() not in ('arxiv', 'arxiv (cornell university)'):
                    out['venue'] = cr['venue']; out['published'] = True; out['source'] = 'OpenAlex+Crossref'
            except Exception:
                pass
        return out
    except Exception as e:
        msg = str(e)
        return {'found': False, 'status': 'api_error', 'source': 'OpenAlex', 'authors': [],
                'error': 'rate_limited' if '429' in msg else msg[:160]}


def publication_details(title, doi=''):
    """Conservative bibliographic match via DOI (preferred) or exact normalized title.
    Never assigns PI/lab roles. status: matched|no_match|ambiguous|api_error. No arXiv API."""
    doi = clean_doi(doi)
    if doi:
        hit = publication_by_doi(doi)
        if hit.get('status') == 'matched': return hit
        if hit.get('status') == 'api_error': return hit
        # Fall through to title when the DOI is unknown to OpenAlex.
    key = title_key(title)
    if len(key) < 20:
        if doi: return {'found': False, 'status': 'no_match', 'source': 'OpenAlex', 'authors': []}
        raise ValueError('タイトルが短いため照合できません。')
    try:
        url = 'https://api.openalex.org/works?filter=title.search:' + urllib.parse.quote(title) + '&per-page=10' + _mailto()
        raw, _, _ = fetch(url, accept='application/json', timeout=20)
        matches = [w for w in json.loads(raw).get('results', []) if title_key(w.get('title')) == key]
    except Exception as e:
        msg = str(e)
        return {'found': False, 'status': 'api_error', 'source': 'OpenAlex', 'authors': [],
                'error': 'rate_limited' if '429' in msg else msg[:160]}
    w, status = _pick_unambiguous(matches)
    if status != 'matched': return {'found': False, 'status': status, 'source': 'OpenAlex', 'authors': []}
    return _from_openalex_work(w)


def citing_candidates(query):
    query = (query or '').strip()[:300]
    if len(query) < 5: raise ValueError('タイトルを5文字以上入力してください。')
    doi = clean_doi(query)
    if doi and (query.lower().startswith('10.') or 'doi.org/' in query.lower()):
        raw, _, _ = fetch('https://api.openalex.org/works/doi:' + urllib.parse.quote(doi, safe='/') + _mailto('?'), accept='application/json', timeout=20)
        item = _from_openalex_work(json.loads(raw))
        return [item] if item['source_url'] and item['title'] else []
    url = 'https://api.openalex.org/works?search=' + urllib.parse.quote(query) + '&per-page=8' + _mailto()
    raw, _, _ = fetch(url, accept='application/json', timeout=20)
    return [_from_openalex_work(w) for w in json.loads(raw).get('results', []) if re.fullmatch(r'https://openalex\.org/W[0-9]+', w.get('id') or '') and w.get('title')]


def citing_works(title, doi='', work_id=''):
    """Find subsequent works, ranked by their OpenAlex citation counts."""
    if work_id:
        if not re.fullmatch(r'W[0-9]+', work_id): raise ValueError('論文IDが不正です。')
        raw, _, _ = fetch('https://api.openalex.org/works/' + work_id + _mailto('?'), accept='application/json', timeout=20)
        match = _from_openalex_work(json.loads(raw))
    else:
        match = publication_details(title, doi)
    if not match.get('found') or not match.get('source_url'):
        return {'status': match.get('status', 'no_match'), 'items': [], 'matched': match}
    wid = match['source_url'].rsplit('/', 1)[-1]
    url = ('https://api.openalex.org/works?filter=cites:' + wid +
           '&sort=cited_by_count:desc&per-page=10' + _mailto())
    try:
        raw, _, _ = fetch(url, accept='application/json', timeout=20)
        data = json.loads(raw)
        items = []
        for work in data.get('results', []):
            item = _from_openalex_work(work)
            if item['source_url'] and item['title']: items.append(item)
        return {'status': 'matched', 'matched': match, 'items': items,
                'total': (data.get('meta') or {}).get('count')}
    except Exception as e:
        return {'status': 'api_error', 'error': 'rate_limited' if '429' in str(e) else '取得に失敗しました', 'items': [], 'matched': match}


def venue_candidates(title):
    """Find exact-title published venue candidates; no writes or arXiv requests."""
    norm = lambda s: re.sub(r'[^a-z0-9]', '', (s or '').lower())
    key = norm(title)
    if len(key) < 20: raise ValueError('タイトルが短いため照合できません。タイトルを確認してください。')
    results, errors = [], []
    urls = [('Crossref', 'https://api.crossref.org/works?rows=5&query.title=' + urllib.parse.quote(title)),
            ('OpenAlex', 'https://api.openalex.org/works?per-page=5&search=' + urllib.parse.quote(title))]
    for source, url in urls:
        try:
            raw, _, _ = fetch(url, accept='application/json', timeout=12)
            doc = json.loads(raw)
            works = doc['message']['items'] if source == 'Crossref' else doc['results']
            for work in works:
                candidate_title = (work.get('title') or [''])[0] if source == 'Crossref' else work.get('title', '')
                if norm(candidate_title) != key: continue
                if source == 'Crossref':
                    if work.get('type') not in ('journal-article', 'proceedings-article'): continue
                    venue = (work.get('container-title') or [''])[0]; doi = work.get('DOI', '')
                    link = 'https://doi.org/' + doi if doi else ''
                else:
                    if work.get('type') not in ('article', 'proceedings-article'): continue
                    doi = work.get('doi') or ''
                    if '10.48550/arxiv.' in doi.lower(): continue
                    venue = (((work.get('primary_location') or {}).get('source') or {}).get('display_name') or '')
                    link = work.get('id') or ''
                if venue and venue.lower() not in ('arxiv', 'arxiv (cornell university)'):
                    results.append({'venue': venue, 'source': source, 'url': link, 'title': candidate_title})
        except Exception as exc:
            errors.append(source + ': ' + ('アクセス制限または通信エラー' if '429' in str(exc) else '取得できませんでした'))
    return {'candidates': results, 'errors': errors}


ARXIV_ID_RE = re.compile(r'^(?:arxiv:\s*)?(\d{4}\.\d{4,5})(?:v\d+)?$', re.I)


def pdf_candidates(meta):
    """Offline candidate PDF URLs from an item's own arXiv ID / DOI / URL (best first)."""
    out = []
    for raw in ((meta.get('arxiv') or '').strip(), (meta.get('doi') or '').lower().replace('10.48550/arxiv.', '')):
        m = ARXIV_ID_RE.match(raw) if raw else None
        if m and ('https://arxiv.org/pdf/' + m.group(1)) not in out: out.append('https://arxiv.org/pdf/' + m.group(1))
    url = (meta.get('url') or '').strip()
    if re.match(r'^https?://', url):
        am = ARXIV_RE.search(url)
        if am and 'arxiv' in url.lower():
            cand = 'https://arxiv.org/pdf/' + am.group(1)
            if cand not in out: out.append(cand)
        elif url.split('?')[0].lower().endswith('.pdf'): out.append(url)
    return out


def citations(doi):
    """Citation count for a DOI as (count, source). Crossref first, OpenAlex fallback. Network, user-triggered only."""
    doi = clean_doi(doi)
    if not doi: raise ValueError('DOIがないと被引用数を取得できません。先に書誌を取得してください。')
    last = ''
    try:
        data, _, _ = fetch('https://api.crossref.org/works/' + urllib.parse.quote(doi, safe='/'), accept='application/json')
        m = json.loads(data).get('message', {})
        if isinstance(m.get('is-referenced-by-count'), int): return m['is-referenced-by-count'], 'Crossref'
    except Exception as e: last = str(e)[:120]
    try:
        data, _, _ = fetch('https://api.openalex.org/works/doi:' + urllib.parse.quote(doi, safe='/') + _mailto('?'), accept='application/json')
        n = json.loads(data).get('cited_by_count')
        if isinstance(n, int): return n, 'OpenAlex'
    except Exception as e: last = str(e)[:120]
    raise ValueError('被引用数を取得できませんでした（DOIが登録されていない可能性があります）。' + (f' {last}' if last else ''))


def openalex_key():
    """Free OpenAlex API key ($1/day budget instead of $0.10): env PDF_WORKBENCH_OPENALEX_KEY or ~/.config/folio/openalex.key."""
    key = (os.environ.get('PDF_WORKBENCH_OPENALEX_KEY') or '').strip()
    if key: return key
    try: return (Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'folio' / 'openalex.key').read_text().strip()
    except OSError: return ''


def _mailto(separator="&"):
    """Optional contact address for OpenAlex (env PDF_WORKBENCH_MAILTO)."""
    mail = (os.environ.get('PDF_WORKBENCH_MAILTO') or '').strip()
    return separator + 'mailto=' + urllib.parse.quote(mail) if mail else ''


def _openalex_pdf_urls(w):
    for loc in [w.get('best_oa_location')] + list(w.get('locations') or []):
        u = (loc or {}).get('pdf_url') or ''
        if u.startswith('http'): yield u


def openalex_pdf(doi):
    """Best open-access PDF URL from OpenAlex for a DOI ('' when none). Network, user-triggered only."""
    data, _, _ = fetch('https://api.openalex.org/works/doi:' + urllib.parse.quote(doi, safe='/') + _mailto('?'), accept='application/json')
    for u in _openalex_pdf_urls(json.loads(data)): return u
    return ''


def openalex_by_title(title):
    """Best OpenAlex match for a title as {doi, pdf_url, arxiv} (None when no confident match).
    Title search only; fuzzy search results must contain every long query word. Network, user-triggered only."""
    t = (title or '').strip()
    if len(t) < 8: return None
    q = urllib.parse.quote(t)
    words = [w for w in re.findall(r'[a-z0-9-]{4,}', t.lower())]
    for endpoint in ('filter=title.search:', 'search='):
        try:
            data, _, _ = fetch('https://api.openalex.org/works?' + endpoint + q + '&per-page=1' + _mailto(), accept='application/json')
            results = json.loads(data).get('results') or []
        except Exception: continue
        if not results: continue
        w = results[0]
        if endpoint == 'search=' and words:
            rt = (w.get('title') or '').lower()
            if not all(word in rt for word in words): continue
        return _openalex_hit(w)
    return None


def _openalex_hit(w):
    arxiv = ''
    for loc in list(w.get('locations') or []) + [w.get('best_oa_location')]:
        l = (loc or {}).get('landing_page_url') or ''
        m = ARXIV_RE.search(l)
        if m and 'arxiv' in l.lower(): arxiv = m.group(1); break
    return {'doi': (w.get('doi') or '').lower().replace('https://doi.org/', ''), 'pdf_url': next(_openalex_pdf_urls(w), ''), 'arxiv': arxiv,
            'title': (w.get('title') or '').strip().rstrip('.')}


def openalex_by_first_lines(text):
    """For a PDF whose title was not read right: the first lines of page 1 (2, 1, then 3 joined) as OpenAlex title searches.
    A work is accepted only when its whole title is printed in that page text. {doi, pdf_url, arxiv, title} or None.
    Network, only when the import asked for a lookup."""
    printed = re.sub(r'[^a-z0-9]', '', unicodedata.normalize('NFKC', text or '').lower())
    lines = [l.strip() for l in (text or '').split('\n') if l.strip() and not re.fullmatch(r'[\d\s]+', l.strip())][:4]
    asked = set()
    for k in (2, 1, 3):
        q = re.sub(r'[,:;|!()\[\]{}"]', ' ', ' '.join(lines[:k])).strip()
        if len(q) < 20 or q in asked: continue
        asked.add(q)
        try:
            data, _, _ = fetch('https://api.openalex.org/works?filter=title.search:' + urllib.parse.quote(q[:300]) + '&per-page=5' + _mailto(), accept='application/json')
            results = json.loads(data).get('results') or []
        except Exception: continue
        for w in results:
            t = re.sub(r'[^a-z0-9]', '', unicodedata.normalize('NFKC', w.get('title') or '').lower())
            if len(t) >= 16 and t in printed: return _openalex_hit(w)
    return None


def same_title(a, b):
    """Word overlap of at least 80% (of the longer title): a title-search hit is accepted only when it is the same paper."""
    x, y = (set(re.findall(r'[a-z0-9]+', unicodedata.normalize('NFKC', s or '').lower())) for s in (a, b))
    return bool(x and y) and len(x & y) / max(len(x), len(y)) >= 0.8


def publisher_pdf(doi):
    """Direct publisher PDF URL derived from a DOI prefix (relies on institutional/campus IP access; '' when no pattern)."""
    doi = clean_doi(doi)
    if not doi: return ''
    if doi.lower().startswith('10.1007/'): return 'https://link.springer.com/content/pdf/' + doi + '.pdf'
    if doi.lower().startswith('10.1038/'): return 'https://www.nature.com/articles/' + doi.split('/', 1)[1] + '.pdf'
    return ''


def publisher_host(url):
    """Only the actual publisher hosts, never suffix lookalikes."""
    host = (urllib.parse.urlsplit(url).hostname or '').lower().rstrip('.')
    return any(host == site or host.endswith('.' + site) for site in ('ieeexplore.ieee.org', 'dl.acm.org'))


def canonical_publisher_url(url):
    if not publisher_host(url): return url
    u = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(u.query)
    clean = urllib.parse.urlencode({k: query[k][0] for k in ('arnumber', 'tp') if k in query})
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, clean, ''))


MANUAL_PDF_MESSAGE = 'IEEE・ACM の論文は出版社のページからご自身で保存した PDF を追加してください。'


def manual_pdf(identifier):
    s = (identifier or '').strip()
    return publisher_host(s) or clean_doi(s).lower().startswith(('10.1109/', '10.1145/'))


def resolve(identifier):
    """DOI / arXiv id / URL -> (metadata, refs, pdf_url or None)."""
    s = identifier.strip()
    if publisher_host(s): raise ValueError(MANUAL_PDF_MESSAGE)
    doi = clean_doi(s)
    if doi and 'arxiv' not in doi.lower():
        meta, refs = crossref(doi); return meta, refs, None
    m = ARXIV_RE.search(s)
    if m and ('arxiv' in s.lower() or re.fullmatch(r'\d{4}\.\d{4,5}(v\d+)?', s)):
        aid = m.group(1); return arxiv(aid), [], f'https://arxiv.org/pdf/{aid}'
    if re.match(r'^https?://', s):
        return {'url': s}, [], s
    raise ValueError('DOI・arXiv ID・PDFのURLを入力してください。')


# ---------- Zotero migration (read-only on a copy of zotero.sqlite)
ZOTERO_TYPES = {'journalArticle': 'article', 'conferencePaper': 'conference', 'book': 'book', 'bookSection': 'book',
                'preprint': 'preprint', 'thesis': 'thesis', 'report': 'report'}


def zotero_records(zotero_dir):
    """Yield (meta, pdf_path or None, annotations, zotero_key) from a Zotero data directory."""
    root = Path(zotero_dir).expanduser()
    src = root / 'zotero.sqlite'
    if not src.exists(): raise ValueError(f'{src} がありません。')
    db = sqlite3.connect(f'file:{src}?mode=ro&immutable=1', uri=True); db.row_factory = sqlite3.Row
    q = lambda s, a=(): db.execute(s, a).fetchall()
    skip = {'attachment', 'note', 'annotation'}
    cols = {r['collectionID']: (r['collectionName'], r['parentCollectionID']) for r in q('select * from collections')}
    def path_of(cid):
        names = []
        while cid in cols and len(names) < 20: names.append(cols[cid][0]); cid = cols[cid][1]
        return ' / '.join(reversed(names))
    deleted = {r[0] for r in q('select itemID from deletedItems')}
    rows = q('select i.itemID,i.key,i.dateAdded,t.typeName from items i join itemTypes t using(itemTypeID)')
    for it in rows:
        if it['typeName'] in skip or it['itemID'] in deleted: continue
        iid = it['itemID']
        fields = {r['fieldName']: r['value'] for r in q('select f.fieldName,v.value from itemData d join fields f using(fieldID) join itemDataValues v using(valueID) where d.itemID=?', (iid,))}
        authors = [' '.join(x for x in (r['firstName'], r['lastName']) if x) for r in q('select c.firstName,c.lastName from itemCreators ic join creators c using(creatorID) where ic.itemID=? order by ic.orderIndex', (iid,))]
        tags = [r['name'] for r in q('select t.name from itemTags it join tags t using(tagID) where it.itemID=?', (iid,))]
        collections = [path_of(r['collectionID']) for r in q('select collectionID from collectionItems where itemID=?', (iid,))]
        notes = [re.sub(r'<[^>]+>', '', html.unescape(r['note'])).strip() for r in q('select note from itemNotes where parentItemID=?', (iid,))]
        year = re.search(r'\d{4}', fields.get('date', ''));
        meta = {'title': fields.get('title', ''), 'authors': authors, 'year': year.group(0) if year else '',
                'venue': fields.get('publicationTitle') or fields.get('proceedingsTitle') or fields.get('conferenceName') or fields.get('publisher', ''),
                'doi': fields.get('DOI', ''), 'url': fields.get('url', ''), 'abstract': fields.get('abstractNote', ''),
                'type': ZOTERO_TYPES.get(it['typeName'], 'article'), 'tags': tags, 'collections': collections, 'note': '\n\n'.join(n for n in notes if n),
                'extra': {'zotero_key': it['key']}}
        arx = re.search(r'(\d{4}\.\d{4,5})', fields.get('archiveID', '') + ' ' + (fields.get('url', '') if 'arxiv' in fields.get('url', '') else ''))
        if arx: meta['arxiv'] = arx.group(1)
        pdf, annots = None, []
        for a in q("select a.itemID,i.key,a.path from itemAttachments a join items i using(itemID) where a.parentItemID=? and a.contentType='application/pdf'", (iid,)):
            if a['itemID'] in deleted or not a['path']: continue
            if a['path'].startswith('storage:'):
                base = (root / 'storage' / a['key']).resolve(); p = (base / a['path'][8:]).resolve()
                if not p.is_relative_to(base): continue  # path escaping the attachment folder
            else: p = Path(a['path'])  # linked file chosen by the user in Zotero
            if p.is_file() and p.suffix.lower() == '.pdf':
                pdf = p
                for n in q('select type,text,comment,color,position from itemAnnotations where parentItemID=?', (a['itemID'],)):
                    try: pos = json.loads(n['position'])
                    except (TypeError, ValueError): continue
                    if n['type'] in (1, 2, 3) and pos.get('rects'):  # highlight / note / underline
                        annots.append({'page': pos.get('pageIndex', 0), 'rects': pos['rects'], 'text': n['text'] or '', 'comment': n['comment'] or '', 'color': n['color'] or '#ffd400'})
                break
        yield meta, pdf, annots, it['key']
    db.close()
