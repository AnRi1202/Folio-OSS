"""Library features on synthetic PDFs: import, references/author linking, search, vocab, export, Zotero migration, HTTP API."""
import io, json, os, sqlite3, sys, tempfile, threading, unittest, base64
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reportlab.pdfgen import canvas
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link
from pypdf.generic import RectangleObject

TMP = tempfile.mkdtemp(prefix='wb-test-')
os.environ['PDF_WORKBENCH_DATA'] = TMP
import app, library, metadata, worker


class PdfCandidateTest(unittest.TestCase):
    def test_manual_publisher_urls_never_fetch(self):
        for url in ('https://ieeexplore.ieee.org/stamp/stamp.jsp?arnumber=123',
                    'https://DL.ACM.ORG./doi/pdf/10.1145/sample'):
            with patch('metadata.public_host') as dns:
                with self.assertRaisesRegex(ValueError, 'ご自身で保存'): metadata.resolve(url)
                with self.assertRaisesRegex(ValueError, 'ご自身で保存'): metadata.fetch(url)
                with self.assertRaisesRegex(ValueError, 'ご自身で保存'):
                    metadata.CheckedRedirect().redirect_request(None, None, 302, '', {}, url)
                dns.assert_not_called()
        self.assertFalse(metadata.publisher_host('https://dl.acm.org.example.org/'))
        self.assertEqual(metadata.canonical_publisher_url('https://ieeexplore.ieee.org/document/1?arnumber=1&tracking=remove#x'),
                         'https://ieeexplore.ieee.org/document/1?arnumber=1')

    def test_publication_details_exact_match_and_no_pi_inference(self):
        preprint = {'title': 'An Exact Synthetic Paper Title', 'type': 'preprint', 'doi': 'https://doi.org/10.48550/arxiv.2401.00001', 'cited_by_count': 80}
        article = {'title': 'An Exact Synthetic Paper Title', 'type': 'article', 'doi': 'https://doi.org/10.1234/example', 'id': 'https://openalex.org/W123', 'publication_year': 2025, 'cited_by_count': 7, 'primary_location': {'source': {'display_name': 'Example Journal', 'type': 'journal'}}, 'authorships': [{'author': {'display_name': 'Jane Doe'}, 'institutions': [{'display_name': 'Example University'}], 'raw_affiliation_strings': ['Example Lab, Example University']}]}
        other = {'title': 'An Unrelated Synthetic Paper Title', 'type': 'article', 'cited_by_count': 999}
        with patch('metadata.fetch', return_value=(json.dumps({'results': [preprint, other, article]}).encode(), '', '')):
            result = metadata.publication_details('An Exact Synthetic Paper Title')
        self.assertEqual(result['venue'], 'Example Journal')
        self.assertEqual(result['citations'], 7)
        self.assertEqual(result['authors'][0]['affiliations'], ['Example Lab, Example University'])
        self.assertNotIn('pi', result)
        with patch('metadata.fetch', return_value=(json.dumps({'results': [other]}).encode(), '', '')):
            self.assertFalse(metadata.publication_details('An Exact Synthetic Paper Title')['found'])

    def test_venue_candidates_require_exact_published_title(self):
        cross = {'message': {'items': [{'title': ['A Real Published Paper Title'], 'type': 'proceedings-article', 'container-title': ['Example Conference'], 'DOI': '10.1/example'}, {'title': ['A Different Published Paper Title'], 'type': 'journal-article', 'container-title': ['Wrong']} ]}}
        alex = {'results': [{'title': 'A Real Published Paper Title', 'type': 'article', 'doi': 'https://doi.org/10.48550/arxiv.1234', 'primary_location': {'source': {'display_name': 'arXiv'}}}]}
        def fake(url, **kw): return (json.dumps(cross if 'crossref' in url else alex).encode(), '', url)
        with patch('metadata.fetch', fake):
            result = metadata.venue_candidates('A Real Published Paper Title')
        self.assertEqual([x['venue'] for x in result['candidates']], ['Example Conference'])
        self.assertEqual(result['errors'], [])
    def test_offline_candidates(self):
        self.assertEqual(metadata.pdf_candidates({'arxiv': '2401.01234v2'}), ['https://arxiv.org/pdf/2401.01234'])
        self.assertEqual(metadata.pdf_candidates({'doi': '10.48550/arXiv.2401.01234'}), ['https://arxiv.org/pdf/2401.01234'])
        self.assertEqual(metadata.pdf_candidates({'url': 'https://example.org/a/b.pdf?x=1'}), ['https://example.org/a/b.pdf?x=1'])
        self.assertEqual(metadata.pdf_candidates({'url': 'https://arxiv.org/abs/2401.01234'}), ['https://arxiv.org/pdf/2401.01234'])
        self.assertEqual(metadata.pdf_candidates({'doi': '10.1109/x', 'url': 'https://ieeexplore.ieee.org/document/1'}), [])
    def test_openalex_contact_uses_query_separator(self):
        body = json.dumps({'locations': []}).encode()
        with patch.dict(os.environ, {'PDF_WORKBENCH_MAILTO': 'person@example.com'}), patch('metadata.fetch', return_value=(body, 'application/json', '')) as fetch:
            metadata.openalex_pdf('10.1109/synthetic.2024')
        self.assertIn('?mailto=person%40example.com', fetch.call_args.args[0])

    def test_openalex_prefers_best_oa_location(self):
        body = json.dumps({'best_oa_location': None, 'locations': [{'pdf_url': 'https://oa.example/p.pdf'}]}).encode()
        with patch('metadata.fetch', lambda url, **kw: (body, 'application/json', url)):
            self.assertEqual(metadata.openalex_pdf('10.1109/synthetic.2024'), 'https://oa.example/p.pdf')

TITLE_B = 'Ultra Low Power Bandgap Reference Circuits for Passive Tags'


def paper(title, authors, body, refs=(), doi='', pages=2):
    b = io.BytesIO(); c = canvas.Canvas(b, pagesize=(612, 792))
    c.setFont('Helvetica-Bold', 18); c.drawString(60, 720, title)
    c.setFont('Helvetica', 11); c.drawString(60, 695, ', '.join(authors))
    if doi: c.drawString(60, 680, 'doi:' + doi)
    y = 640
    for line in body: c.drawString(60, y, line); y -= 14
    c.showPage()
    if pages > 1:
        c.setFont('Helvetica-Bold', 12); c.drawString(60, 740, 'References'); c.setFont('Helvetica', 10); y = 720
        for i, r in enumerate(refs): c.drawString(60, y, f'[{i + 1}] {r}'); y -= 14
        c.showPage()
    c.save(); return b.getvalue()


def with_link(data):
    """Internal link on page 1 pointing at page 2 (like hyperref citations)."""
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    w.add_annotation(0, Link(rect=(60, 630, 200, 645), target_page_index=1))
    o = io.BytesIO(); w.write(o); return o.getvalue()


class LibraryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = app.library()
        cls.b, _, _ = app.import_pdf(paper(TITLE_B, ['Jane Smith', 'Taro Yamada'], ['A bandgap reference with tiny current.'], doi='10.1234/abc.5678'), 'b.pdf')
        a_pdf = with_link(paper('A Survey of Energy Harvesting Front Ends', ['Alice Brown'], ['Prior work [1] shows bandgap designs; see also [2].', 'The rectifier efficiency is discussed.'],
                                refs=[f'J. Smith and T. Yamada, "{TITLE_B}," IEEE JSSC, 2020.', 'B. Unknown, "Something Else Entirely Not In Library," 2019. doi:10.9999/zzz']))
        cls.a, _, _ = app.import_pdf(a_pdf, 'a.pdf')

    def test_metadata_guess(self):
        it = self.lib.item(self.b)
        self.assertEqual(it['title'], TITLE_B)
        self.assertEqual(it['doi'], '10.1234/abc.5678')
        self.assertEqual(it['pages'], 2)
        self.assertEqual(len(it['geometry']), 2)

    def test_duplicate_import(self):
        data = paper(TITLE_B, ['Jane Smith', 'Taro Yamada'], ['A bandgap reference with tiny current.'], doi='10.1234/abc.5678')
        item_id, created, _ = app.import_pdf(data, 'dup.pdf')
        self.assertFalse(created); self.assertEqual(item_id, self.b)

    def test_references_link_to_library(self):
        self.lib.update(self.b, {'authors': ['Jane Smith', 'Taro Yamada']})
        refs = self.lib.refs(self.a)
        self.assertEqual([r['label'] for r in refs], ['1', '2'])
        self.assertEqual([m['id'] for m in refs[0]['matches']], [self.b])
        self.assertEqual({a['name'] for a in refs[0]['authors']}, {'Jane Smith', 'Taro Yamada'})
        self.assertEqual(refs[1]['matches'], []); self.assertEqual(refs[1]['doi'], '10.9999/zzz')
        self.assertEqual([x['id'] for x in self.lib.cited_by(self.b)], [self.a])

    def test_citing_works_are_saved_and_failures_retried(self):
        data = {'status': 'matched', 'matched': {'title': TITLE_B}, 'items': [{'title': 'Later work', 'source_url': 'https://openalex.org/W1'}], 'total': 1}
        with patch.object(metadata, 'citing_works', return_value=data) as look:
            saved = app.fetch_citing_works(self.lib, self.b)
        look.assert_called_once()
        self.assertIn('fetched', saved); self.assertEqual(self.lib.citing_works(self.b)['items'], data['items'])
        with patch.object(metadata, 'citing_works', return_value={'status': 'api_error', 'items': []}):
            app.fetch_citing_works(self.lib, self.a)
        self.assertIsNone(self.lib.citing_works(self.a))  # a failed request is looked up again next time
        with patch.object(metadata, 'citing_works', side_effect=ValueError('タイトルが短いため照合できません。')):
            self.assertEqual(app.fetch_citing_works(self.lib, self.a)['status'], 'no_match')
        self.assertEqual(self.lib.citing_works(self.a)['status'], 'no_match')
        self.assertFalse(app.PREFETCH_CITING)  # only the running service looks up on import
        self.lib.x('delete from citing_works')

    def test_title_inside_venue_name_does_not_match(self):
        n = library.norm_text
        self.assertFalse(library.title_in(n('Computer Architecture'), n('In Proc. 44th Int. Symposium on Computer Architecture, 2017.')))
        self.assertFalse(library.title_in(n('Computer Architecture'), n('IEEE Computer Architecture Letters 12(1), 2013.')))
        self.assertFalse(library.title_in(n('Parallel Processing'), n('Int. Conference on Parallel Processing (ICPP), 2010.')))
        self.assertTrue(library.title_in(n('Design Compiler User Guide'), n('Synopsys. Design Compiler User Guide, 2019.')))
        # one venue occurrence does not hide a real citation of the same words elsewhere in the text
        self.assertTrue(library.title_in(n('Computer Architecture'), n('J. Hennessy. Computer Architecture: A Quantitative Approach. In Symposium on Computer Architecture.')))

    def test_shared_lecture_heading_does_not_identify_a_reference(self):
        a, _ = self.lib.create({'title': 'Computer Architecture'})
        b, _ = self.lib.create({'title': 'Computer Architecture', 'doi': '10.1234/lecture'})
        raw = 'Hennessy and Patterson. Computer Architecture: A Quantitative Approach.'
        self.assertNotIn(a, self.lib.match_text(raw))
        self.assertNotIn(b, self.lib.match_text(raw))
        self.assertIn(b, self.lib.match_text('Lecture, doi:10.1234/lecture'))
        self.lib.x('insert into refs(item_id,pos,label,raw,doi,norm) values(?,?,?,?,?,?)',
                   (self.a, 90, '90', raw, '', library.norm_text(raw)))
        self.assertEqual(self.lib.cited_by(a), [])
        self.assertFalse(any(e['target'] in (a, b) for e in self.lib.citation_graph()['edges']))

    def test_text_layer_and_links(self):
        out = worker.main({'op': 'textlayer', 'path': str(self.lib.path(self.lib.item(self.a))), 'page': 0})
        texts = [r['t'] for r in out['runs']]
        self.assertTrue(any('Prior work [1]' in t for t in texts))
        run = next(r for r in out['runs'] if r['t'].startswith('Prior'))
        self.assertAlmostEqual(run['b'][0], 60, delta=2)
        self.assertEqual(out['links'][0]['dest']['page'], 1)

    def test_rotated_geometry(self):
        w = PdfWriter(clone_from=PdfReader(io.BytesIO(paper('Rotated', ['X Y'], ['hello rotated'], pages=1))))
        w.pages[0].rotate(90); o = io.BytesIO(); w.write(o)
        a = worker.main({'op': 'analyze', 'pdf': base64.b64encode(o.getvalue()).decode()})
        self.assertEqual(a['pages'][0]['rot'], 90)
        self.assertEqual(a['pages'][0]['box'], [0, 0, 612, 792])

    def test_search(self):
        hits = self.lib.search('rectifier efficiency')
        self.assertEqual(hits[0]['item_id'], self.a); self.assertEqual(hits[0]['page'], 0)
        self.assertEqual([i['id'] for i in self.lib.items(query='Yamada')], [self.b])
        self.assertTrue(self.lib.passages(['bandgap']))

    def test_collections_tags_trash(self):
        cid = self.lib.add_collection('Analog')
        self.lib.file_into(cid, [self.a]); self.lib.update(self.a, {'tags': ['survey', 'RFID']})
        self.assertEqual([i['id'] for i in self.lib.items(collection=cid)], [self.a])
        self.assertEqual([i['id'] for i in self.lib.items(tag='RFID')], [self.a])
        tmp, _, _ = app.import_pdf(paper('Temporary Paper To Delete', ['Q R'], ['x'], pages=1), 't.pdf')
        with self.assertRaises(ValueError): self.lib.purge(tmp)
        self.lib.update(tmp, {'deleted': True})
        self.assertIn(tmp, [i['id'] for i in self.lib.items(view='trash')])
        f = self.lib.path(self.lib.item(tmp)); self.lib.purge(tmp)
        self.assertFalse(f.exists())

    def test_conversations_are_independent_of_papers(self):
        tmp, _, _ = app.import_pdf(paper('Conversation Purge Paper', ['Q R'], ['x'], pages=1), 'conv.pdf')
        cid = self.lib.save_conversation([
            {'role': 'user', 'content': '  手法は？ ', 'item_id': self.a, 'item_title': 'A', 'display': 'x'},
            {'role': 'assistant', 'content': '回答 (p.1)', 'item_id': self.a},
            {'role': 'user', 'content': '比較して', 'item_id': tmp},
            {'role': 'assistant', 'content': '比較', 'item_id': tmp, 'working': True},
            {'role': 'system', 'content': 'dropped'}])
        conv = self.lib.conversation(cid)
        self.assertEqual(conv['title'], '手法は？')
        self.assertEqual(len(conv['messages']), 4)
        self.assertNotIn('display', conv['messages'][0]); self.assertNotIn('working', conv['messages'][3])
        self.assertEqual({i['id'] for i in conv['items']}, {self.a, tmp})
        self.assertIn(cid, [c['id'] for c in self.lib.conversations(self.a)])
        self.assertNotIn(cid, [c['id'] for c in self.lib.conversations(self.b)])
        # purging a paper keeps the conversation but forgets which paper it was
        self.lib.update(tmp, {'deleted': True}); self.lib.purge(tmp)
        conv = self.lib.conversation(cid)
        self.assertEqual([i['id'] for i in conv['items']], [self.a])
        self.assertEqual([m['item_id'] for m in conv['messages']], [self.a, self.a, None, None])
        self.lib.save_conversation([{'role': 'user', 'content': 'ライブラリ全体で', 'item_id': None}], cid)
        self.assertEqual(self.lib.conversation(cid)['items'], [])
        self.lib.delete_conversation(cid)
        with self.assertRaises(KeyError): self.lib.conversation(cid)
        with self.assertRaises(KeyError): self.lib.save_conversation([], cid)

    def test_legacy_chats_migrate_once(self):
        with tempfile.TemporaryDirectory() as root:
            lib = library.Library(root)
            lib.x("insert into items(key,title) values('k1','Legacy Paper')")
            iid = lib.q("select id from items where key='k1'")[0]['id']
            lib.x("insert into items(key,title) values('k2','Empty Chat Paper')")
            empty = lib.q("select id from items where key='k2'")[0]['id']
            old = [{'role': 'user', 'content': '要約して'}, {'role': 'assistant', 'content': '要約 (p.2)', 'sources': []}]
            lib.x('insert into chats values(?,?,?)', (iid, json.dumps(old), 1700000000.0))
            lib.x('insert into chats values(?,?,?)', (empty, '[]', 1700000001.0))
            lib.db.close()
            for _ in range(2): lib = library.Library(root)  # second start must not duplicate
            rows = lib.conversations()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['questions'], ['要約して']); self.assertEqual(rows[0]['modified'], 1700000000.0)
            self.assertEqual(rows[0]['items'], [{'id': iid, 'title': 'Legacy Paper'}])
            self.assertEqual([m['item_id'] for m in lib.conversation(rows[0]['id'])['messages']], [iid, iid])
            self.assertEqual(json.loads(lib.q('select messages from chats where item_id=?', (iid,))[0]['messages']), old)
            lib.db.close()

    def test_annotations_export(self):
        aid = self.lib.add_annotation(self.a, {'page': 0, 'rects': [[60, 630, 200, 645]], 'text': 'Prior work', 'comment': 'check', 'color': '#ff6666'})
        out = worker.annotated(self.lib.path(self.lib.item(self.a)).read_bytes(), self.lib.annotations(self.a))
        annots = [a.get_object() for a in PdfReader(io.BytesIO(out)).pages[0]['/Annots']]
        hl = [a for a in annots if a['/Subtype'] == '/Highlight']
        self.assertEqual(len(hl), 1); self.assertEqual(hl[0]['/Contents'], 'check')
        self.lib.delete_annotation(aid)

    def test_vocab_srs(self):
        vid, created = self.lib.add_vocab({'term': 'Bandgap', 'context': 'A bandgap reference', 'item_id': self.b, 'page': 0})
        self.assertTrue(created)
        self.assertFalse(self.lib.add_vocab({'term': 'bandgap', 'meaning': '禁制帯'})[1])
        self.assertEqual(self.lib.vocab(query='禁制帯')[0]['id'], vid)
        self.lib.review_vocab(vid, 'good'); self.lib.review_vocab(vid, 'good')
        v = self.lib.vocab(query='Bandgap')[0]
        self.assertEqual(v['level'], 2); self.assertGreater(v['due'], __import__('time').time() + 2 * 86400)
        self.assertFalse(self.lib.vocab(due=True, query='Bandgap'))

    def test_bibtex(self):
        self.lib.update(self.b, {'authors': ['Jane Smith', 'Taro Yamada'], 'year': '2020'})
        bib = self.lib.bibtex([self.b])
        self.assertIn('@article{smith2020ultra,', bib)
        self.assertIn('author = {Jane Smith and Taro Yamada}', bib)

    def test_split_references_styles(self):
        dotted = library.split_references(['body\nReferences\n1. A. Author, Paper one. 2001.\n2. B. Author, Paper two. 2002.\n3. C. Author, Paper three. 2003.\nAppendix\nignored'])
        self.assertEqual([l for l, _ in dotted], ['1', '2', '3'])
        apa = library.split_references(['Bibliography\nSmith, J. (2020). A title.\nJones, K. (2019). Another title\ncontinued here.\n'])
        self.assertEqual(len(apa), 2); self.assertIn('continued', apa[1][1])
        # 見出しの行に 1 件目が続く ACM の形（Edge-centric Modulo Scheduling, PACT'08）
        same_line = library.split_references(['body\n9. REFERENCES [1] M. Ahn and K. Choi. A spatial mapping\nalgorithm. In DATE, 2006.\n[2] K. Coons et al. A spatial path scheduling algorithm. In ASPLOS, 2006.\n'])
        self.assertEqual([l for l, _ in same_line], ['1', '2']); self.assertTrue(same_line[0][1].startswith('M. Ahn'))
        # 改行なしで続く短い VLSI 論文の参考文献は、図の説明ごとの塊にせず 0 件のまま
        self.assertEqual(library.split_references(["References: [1] P. N. Whatmough et al., VLSI'19. [2] A. Rovinski\net al., VLSI'19.\nFig. 1: Amber SoC with a CGRA."]), [])

    def test_zotero_migration(self):
        z = Path(tempfile.mkdtemp()); (z / 'storage' / 'ATT1').mkdir(parents=True)
        (z / 'storage' / 'ATT1' / 'paper.pdf').write_bytes(paper('Zotero Migrated Paper Title Here', ['Ken Ito'], ['zotero body'], pages=1))
        db = sqlite3.connect(z / 'zotero.sqlite')
        db.executescript('''
        create table itemTypes(itemTypeID integer, typeName text); insert into itemTypes values(1,'journalArticle'),(2,'attachment'),(3,'annotation');
        create table items(itemID integer, itemTypeID integer, dateAdded text, key text);
        insert into items values(1,1,'2024-01-01','PARENT1'),(2,2,'2024-01-01','ATT1'),(3,3,'2024-01-01','ANN1');
        create table fields(fieldID integer, fieldName text); insert into fields values(1,'title'),(2,'date'),(3,'DOI');
        create table itemDataValues(valueID integer, value text); insert into itemDataValues values(1,'Zotero Migrated Paper Title Here'),(2,'2021-05-01'),(3,'10.5555/zot');
        create table itemData(itemID integer, fieldID integer, valueID integer); insert into itemData values(1,1,1),(1,2,2),(1,3,3);
        create table creators(creatorID integer, firstName text, lastName text); insert into creators values(1,'Ken','Ito');
        create table itemCreators(itemID integer, creatorID integer, orderIndex integer); insert into itemCreators values(1,1,0);
        create table tags(tagID integer, name text); insert into tags values(1,'zt');
        create table itemTags(itemID integer, tagID integer); insert into itemTags values(1,1);
        create table collections(collectionID integer, collectionName text, parentCollectionID integer); insert into collections values(1,'Top',null),(2,'Sub',1);
        create table collectionItems(collectionID integer, itemID integer); insert into collectionItems values(2,1);
        create table itemNotes(itemID integer, parentItemID integer, note text);
        create table deletedItems(itemID integer);
        create table itemAttachments(itemID integer, parentItemID integer, contentType text, path text); insert into itemAttachments values(2,1,'application/pdf','storage:paper.pdf');
        create table itemAnnotations(itemID integer, parentItemID integer, type integer, text text, comment text, color text, position text);
        insert into itemAnnotations values(3,2,1,'zotero body','note!','#5fb236','{"pageIndex":0,"rects":[[60,630,140,645]]}');
        '''); db.commit(); db.close()
        self.assertEqual(app.import_zotero(z, log=lambda *_: None), 1)
        self.assertEqual(app.import_zotero(z, log=lambda *_: None), 0)  # idempotent
        it = self.lib.items(query='Zotero Migrated')[0]
        self.assertEqual(it['authors'], ['Ken Ito']); self.assertEqual(it['year'], '2021'); self.assertEqual(it['tags'], ['zt'])
        self.assertTrue(it['has_file'])
        self.assertEqual(self.lib.annotations(it['id'])[0]['comment'], 'note!')
        sub = self.lib.q("select c.id from collections c join collections p on p.id=c.parent_id where c.name='Sub' and p.name='Top'")
        self.assertEqual([i['id'] for i in self.lib.items(collection=sub[0]['id'])], [it['id']])


class ServerTest(unittest.TestCase):
    """Real HTTP on an ephemeral loopback port."""
    @classmethod
    def setUpClass(cls):
        app.library()
        cls.srv = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.port = cls.srv.server_port
        cls.item, _, _ = app.import_pdf(paper('Server Test Paper About Comparators', ['Mia Chen'], ['comparator offset'], pages=1), 's.pdf')

    @classmethod
    def tearDownClass(cls): cls.srv.shutdown(); cls.srv.server_close()

    def call(self, path, body=None, token=None, headers=None):
        import urllib.request, urllib.error
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode()),
                                     headers={'X-Session-Token': token or app.TOKEN, 'Content-Type': 'application/pdf' if isinstance(body, bytes) else 'application/json', **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r: return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e: return e.code, e.read(), e.headers

    def test_auth_and_static(self):
        self.assertEqual(self.call('/api/items', token='bad')[0], 403)
        self.assertEqual(self.call('/api/items', headers={'Origin': 'https://evil.example'})[0], 403)
        code, body, h = self.call('/js/main.js'); self.assertEqual(code, 200); self.assertIn('javascript', h['Content-Type'])
        self.assertEqual(self.call('/js/../app.py')[0], 404)
        self.assertEqual(self.call('/static/../library.py')[0], 404)

    def test_direct_web_search(self):
        path = '/api/web-search'
        with patch('metadata.fetch') as fetch:
            self.assertEqual(self.call(path, {'query': 'test'}, token='bad')[0], 403)
            self.assertEqual(self.call(path, {'query': 'test'}, headers={'Origin': 'https://other.example'})[0], 403)
            self.assertEqual(self.call(path)[0], 404)
            for body in ({}, [], {'query': 123}, {'query': '  '}, {'query': 'a' * 241}):
                self.assertEqual(self.call(path, body)[0], 400)
            fetch.assert_not_called()
            fetch.return_value = (b'<a class="result-link" href="javascript:void(0)">bad</a>'
                                  b'<a class="result-link" href="https://example.org/">A &amp; B</a>'
                                  b'<td class="result-snippet">An <b>example</b></td>', '', '')
            code, data, _ = self.call(path, {'query': '  C++  &  PDF ', 'context': 'private'})
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(data), [{'title': 'A & B', 'snippet': 'An example', 'url': 'https://example.org/'}])
            self.assertEqual(fetch.call_args.args[0], 'https://lite.duckduckgo.com/lite/?q=C%2B%2B+%26+PDF')
            fetch.return_value = (b'<div class="no-results"></div>', '', '')
            self.assertEqual(json.loads(self.call(path, {'query': 'test'})[1]), [])
            fetch.side_effect = OSError('network error')
            self.assertEqual(self.call(path, {'query': 'test'})[0], 502)

    def test_removed_extension_has_no_upload_route(self):
        self.assertEqual(self.call('/api/connector', b'')[0], 404)
        self.assertEqual(self.call('/api/connector', b'', token='bad')[0], 403)

    def test_apply_publication_preserves_existing_venue_and_saves_count(self):
        lib = app.library()
        iid, _ = lib.create({'title': 'Synthetic Publication Metadata Test', 'venue': 'arXiv', 'arxiv': '2401.00001'})
        result = {'found': True, 'status': 'matched', 'published': True, 'venue': 'Example Conference', 'citations': 0,
                  'source': 'OpenAlex', 'authors': [{'name': 'Ada', 'institutions': ['Example U'], 'affiliations': ['Example Lab']}]}
        with patch('metadata.publication_details', return_value=result):
            status, body, _ = self.call(f'/api/items/{iid}/apply-publication', {})
        self.assertEqual(status, 200)
        saved = json.loads(body)
        self.assertEqual(saved['venue'], 'Example Conference')
        self.assertEqual(saved['arxiv'], '2401.00001')
        self.assertEqual(saved['cited_by'], 0)
        self.assertEqual(saved['extra']['cited_by_src'], 'OpenAlex')
        self.assertEqual(saved['extra']['publication']['authors'][0]['affiliations'], ['Example Lab'])
        lib.update(iid, {'venue': 'Manually Chosen Journal'})
        with patch('metadata.publication_details', return_value=result):
            self.assertEqual(self.call(f'/api/items/{iid}/apply-publication', {})[0], 200)
        self.assertEqual(lib.item(iid)['venue'], 'Manually Chosen Journal')

    def test_graph_api(self):
        self.assertEqual(self.call('/api/graph', token='bad')[0], 403)
        code, body, _ = self.call('/api/graph')
        self.assertEqual(code, 200)
        graph = json.loads(body)
        self.assertIn(self.item, {n['id'] for n in graph['nodes']})
        self.assertTrue(all(e['source'] != e['target'] for e in graph['edges']))
        self.assertEqual(self.call('/js/graph.js')[0], 200)

    def test_people_api(self):
        self.assertEqual(self.call('/api/people', token='bad')[0], 403)
        self.assertEqual(self.call('/api/people', {'name': 'Test Professor'}, token='bad')[0], 403)
        code, body, _ = self.call('/api/people', {'name': 'HTTP Synthetic Professor', 'university': 'Synthetic University'})
        self.assertEqual(code, 200); pid = json.loads(body)['id']
        self.assertEqual(self.call(f'/api/people/{pid}')[0], 200)
        self.assertEqual(self.call(f'/api/people/{pid}/image/portrait')[0], 404)
        self.assertEqual(self.call(f'/api/people/{pid}/image', {'role': 'portrait', 'data': 'invalid base64'})[0], 400)
        self.assertEqual(self.call('/api/people/import', {'sheet_url': 'http://127.0.0.1/spreadsheets/d/x/edit'})[0], 400)
        self.assertEqual(self.call('/js/people.js')[0], 200)
        code, body, _ = self.call(f'/api/items/{self.item}/people')
        self.assertEqual(code, 200); self.assertEqual(json.loads(body), [])

    def test_render_text_and_upload(self):
        code, png, _ = self.call(f'/api/items/{self.item}/page/0?scale=1.5'); self.assertEqual(code, 200); self.assertTrue(png.startswith(b'\x89PNG'))
        code, body, _ = self.call(f'/api/items/{self.item}/text/0'); self.assertIn('comparator', body.decode())
        code, body, _ = self.call('/api/import?name=u.pdf', paper('Uploaded Through HTTP Endpoint', ['Lee Park'], ['upload'], pages=1))
        self.assertEqual(code, 200); self.assertTrue(json.loads(body)['created'])
        self.assertEqual(self.call('/api/import?name=x.pdf', b'not a pdf at all')[0], 400)

    def test_file_download_japanese_title(self):
        item, _, _ = app.import_pdf(paper('DRC検証結果レポート', ['山田太郎'], ['drc verification'], pages=1), 'drc.pdf')
        code, body, h = self.call(f'/api/items/{item}/file')
        self.assertEqual(code, 200); self.assertTrue(body.startswith(b'%PDF')); self.assertGreater(len(body), 1000)
        self.assertIn('filename*=UTF-8', h['Content-Disposition'])

    def test_chat_stream_requires_consent(self):
        code, body, _ = self.call('/api/ai/chat', {'item_id': self.item, 'messages': [{'role': 'user', 'content': 'hi'}]})
        self.assertEqual(code, 400)
        sent, thinking = [], []
        def fake(messages, max_tokens=4000, think=None):
            sent.append(messages); thinking.append(think); yield 'reasoning', 'thinking'; yield 'text', '回答 (p.1)'
        with patch('app.ai.stream', fake), patch.dict(os.environ, {'PDF_AI_URL': 'http://127.0.0.1:9/v1', 'PDF_AI_MODEL': 'm'}):
            code, body, h = self.call('/api/ai/chat', {'item_id': self.item, 'consent': True, 'selections': [{'text': 'comparator offset', 'page': 0}], 'messages': [{'role': 'user', 'content': '説明して'}]})
        events = [json.loads(l) for l in body.decode().splitlines()]
        self.assertEqual(code, 200); self.assertIn('ndjson', h['Content-Type'])
        self.assertEqual(''.join(e.get('text', '') for e in events), '回答 (p.1)'); self.assertTrue(events[-1]['done'])
        user = sent[0][-1]['content']
        self.assertIn('<selection page="1">comparator offset</selection>', user); self.assertNotIn('[Page 1]', user)
        # the paper rides in the system prompt, identical on the next turn, so the gateway's prompt cache is reused
        self.assertIn('[Page 1]', sent[0][0]['content']); self.assertIsNone(thinking[0])
        with patch('app.ai.stream', fake), patch.dict(os.environ, {'PDF_AI_URL': 'http://127.0.0.1:9/v1', 'PDF_AI_MODEL': 'm'}):
            self.call('/api/ai/chat', {'item_id': self.item, 'consent': True, 'thinking': False, 'messages': [
                {'role': 'user', 'content': '説明して'}, {'role': 'assistant', 'content': '回答'}, {'role': 'user', 'content': '続けて'}]})
        self.assertEqual(sent[1][0], sent[0][0]); self.assertEqual([m['content'] for m in sent[1][1:]], ['説明して', '回答', '続けて'])
        self.assertIs(thinking[1], False)

    def test_chat_web_search_only_with_claude(self):
        code, body, _ = self.call('/api/ai/chat', {'item_id': self.item, 'consent': True, 'provider': 'local', 'web': True, 'messages': [{'role': 'user', 'content': '調べて'}]})
        self.assertEqual(code, 400); self.assertIn('Claude Code', json.loads(body)['error'])
        calls = []
        def fake(messages, web=False):
            calls.append((messages, web)); yield 'text', '答え [出典](https://example.org/)'
        with patch('app.ai._claude_stream', fake):
            for web in (True, False):
                code, body, _ = self.call('/api/ai/chat', {'item_id': self.item, 'consent': True, 'provider': 'claude', 'web': web, 'include_doc': False,
                                                            'selections': [{'text': 'comparator offset', 'page': 0}], 'messages': [{'role': 'user', 'content': '調べて'}]})
                self.assertEqual(code, 200)
        self.assertIs(calls[0][1], True); self.assertTrue(calls[0][0][-1]['content'].endswith(app.ai.WEB_NOTE))
        self.assertIs(calls[1][1], False); self.assertNotIn('Web検索', calls[1][0][-1]['content'])

    def test_agent_chooses_web_and_library_search_then_answers(self):
        turns = []
        responses = [
            ['FOL', 'IO_TOOL {"name":"web_search","query":"comparator offset"}'],
            ['FOLIO_TOOL {"name":"library_search","query":"comparator"}'],
            ['[公開資料](https://example.org/paper) と [S1]'],
        ]
        html = b"""<a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fpaper">Reference</a>
                   <td class="result-snippet">Synthetic <b>search result</b></td>"""

        def fake(provider, messages, thinking, web):
            turns.append((provider, list(messages), web))
            for chunk in responses[len(turns) - 1]:
                yield 'text', chunk

        with patch('app.ai.provider_stream', fake), patch('app.metadata.fetch', return_value=(html, 'text/html', '')) as fetch:
            code, body, _ = self.call('/api/ai/chat', {
                'consent': True, 'agent': True, 'provider': 'codex', 'library': True, 'web_search': True,
                'include_doc': False, 'messages': [{'role': 'user', 'content': '公開資料と所蔵論文を照合して'}],
            })
        self.assertEqual(code, 200)
        self.assertEqual([(provider, web) for provider, _, web in turns], [('codex', False)] * 3)
        self.assertIn('https://example.org/paper', turns[1][1][-1]['content'])
        self.assertIn('Synthetic search result', turns[1][1][-1]['content'])
        self.assertIn('[S1]', turns[2][1][-1]['content'])
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[0], 'https://lite.duckduckgo.com/lite/?q=comparator+offset')
        events = [json.loads(line) for line in body.splitlines()]
        self.assertEqual([e['status'] for e in events if 'status' in e], [
            'Web検索中', '検索結果を確認中', 'ライブラリ検索中', '検索結果を確認中',
        ])
        self.assertIn(self.item, [s['item_id'] for e in events for s in e.get('sources', [])])
        self.assertEqual(''.join(e.get('text', '') for e in events), responses[-1][0])
        self.assertEqual(events[-1], {'done': True})

    def test_agent_answers_without_search_and_respects_web_off(self):
        with patch('app.ai.provider_stream', side_effect=lambda *args: iter([('text', '答え')])) as model, \
             patch('app.chat_tools.web_search') as search:
            for enabled in (True, False):
                code, body, _ = self.call('/api/ai/chat', {
                    'consent': True, 'agent': True, 'web_search': enabled,
                    'messages': [{'role': 'user', 'content': 'この文を翻訳して'}],
                })
                self.assertEqual(code, 200)
                self.assertEqual([json.loads(line) for line in body.splitlines()], [{'text': '答え'}, {'done': True}])
        self.assertEqual(model.call_count, 2)
        self.assertIn('web_search', model.call_args_list[0].args[1][0]['content'])
        self.assertNotIn('web_search', model.call_args_list[1].args[1][0]['content'])
        search.assert_not_called()

    def test_agent_cannot_repeat_search_or_call_disabled_tool(self):
        commands = [
            '{"name":"web_search","query":"test"}',
            '{"name":"library_search","query":"private"}',
            '{"name":"library_search","query":"PRIVATE"}',
        ]
        def model(messages):
            yield 'text', app.chat_tools.PREFIX + commands.pop(0) if commands else ('上限までの結果で回答')
        with patch('app.chat_tools.web_search') as web, patch.object(app.chat_tools, 'MAX_SEARCHES', 3):
            with patch('app.ai.provider_stream', side_effect=lambda provider, messages, *_: model(messages)):
                code, body, _ = self.call('/api/ai/chat', {
                    'consent': True, 'agent': True, 'web_search': False, 'library': True,
                    'messages': [{'role': 'user', 'content': '所蔵論文を調べて'}],
                })
        self.assertEqual(code, 200)
        events = [json.loads(line) for line in body.splitlines()]
        web.assert_not_called()
        self.assertEqual(sum(e.get('status') == 'ライブラリ検索中' for e in events), 1)
        self.assertEqual(events[-2:], [{'text': '上限までの結果で回答'}, {'done': True}])

    def test_ai_request_thinking_switch(self):
        payloads = []
        class Opener:
            def open(self, req, timeout=None): payloads.append(json.loads(req.data)); raise OSError('stop')
        with patch('app.ai.urllib.request.build_opener', lambda *a: Opener()), patch.dict(os.environ, {'PDF_AI_URL': 'http://127.0.0.1:9/v1', 'PDF_AI_MODEL': 'm', 'PDF_AI_THINKING': ''}):
            for thinking in (None, True, False):
                with self.assertRaises(OSError): app.ai._request([], True, 10, thinking)
            with self.assertRaises(OSError): app.ai.complete([{'role': 'user', 'content': 'x'}])
        self.assertEqual([p.get('chat_template_kwargs') for p in payloads], [None, None, {'enable_thinking': False}, {'enable_thinking': False}])

    def test_conversations_api(self):
        code, body, _ = self.call('/api/conversations', {'messages': [{'role': 'user', 'content': '質問', 'item_id': self.item}], 'modified': 1700000000})
        self.assertEqual(code, 200); cid = json.loads(body)['id']
        rows = json.loads(self.call(f'/api/conversations?item={self.item}')[1])
        row = next(r for r in rows if r['id'] == cid)
        self.assertEqual(row['modified'], 1700000000); self.assertEqual(row['items'][0]['id'], self.item)
        code, _, _ = self.call(f'/api/conversations/{cid}', {'messages': [{'role': 'user', 'content': '質問'}, {'role': 'assistant', 'content': '答え'}]})
        self.assertEqual(code, 200)
        conv = json.loads(self.call(f'/api/conversations/{cid}')[1])
        self.assertEqual([m['content'] for m in conv['messages']], ['質問', '答え']); self.assertEqual(conv['items'], [])
        self.assertEqual(self.call(f'/api/conversations/{cid}/delete', {})[0], 200)
        self.assertEqual(self.call(f'/api/conversations/{cid}')[0], 404)
        self.assertEqual(self.call(f'/api/items/{self.item}/chat')[0], 404)  # old per-paper endpoint is gone

    def test_download_pdf(self):
        lib = app.library()
        no_id, _ = lib.create({'title': 'Missing PDF No Identifiers'})
        arx, _ = lib.create({'title': 'Missing PDF Arxiv', 'arxiv': '2401.00001'})
        paywalled, _ = lib.create({'title': 'Missing PDF Doi Only', 'doi': '10.5555/synthetic.2024'})
        data = paper('Fetched Open Access Copy', ['Ada Lovelace'], ['fetched body'], pages=1)
        with patch('metadata.openalex_by_title', return_value=None):
            self.assertEqual(self.call(f'/api/items/{no_id}/download-pdf', {})[0], 400)
        calls = []
        def fake(url, **kw): calls.append(url); return data, 'application/pdf', url
        with patch('metadata.fetch', fake):
            code, body, _ = self.call(f'/api/items/{arx}/download-pdf', {})
        self.assertEqual(code, 200); self.assertTrue(json.loads(body)['has_file'])
        self.assertEqual(calls, ['https://arxiv.org/pdf/2401.00001'])
        self.assertEqual(self.call(f'/api/items/{arx}/download-pdf', {})[0], 400)  # 既にPDFあり
        with patch('metadata.fetch', lambda url, **kw: (b'<!doctype html>', 'text/html', url)), \
             patch('metadata.openalex_pdf', lambda doi: 'https://oa.example/paywalled'):
            self.assertEqual(self.call(f'/api/items/{paywalled}/download-pdf', {})[0], 400)
        with patch('metadata.fetch', fake), patch('metadata.openalex_pdf', lambda doi: 'https://oa.example/open.pdf'):
            code, body, _ = self.call(f'/api/items/{paywalled}/download-pdf', {})
        self.assertEqual(code, 200); self.assertTrue(json.loads(body)['has_file'])

    def test_summary_only_import_keeps_no_pdf(self):
        lib = app.library()
        data = paper('Summarized Remote Synthetic Paper', ['Ada Lovelace'], ['resonant coupling body text'], refs=['[1] A. Turing, Computing machinery, 1950.'], pages=2)
        url = 'https://example.org/remote-summary.pdf'
        files_before = sorted(p.name for p in lib.files.iterdir())
        prompts = []
        def fake_complete(messages, max_tokens=800, thinking=False): prompts.append(messages[-1]['content']); return '目的\n合成の要約。\nキーワード: coupling'
        req = {'id': url, 'summary_only': True}
        self.assertEqual(self.call('/api/import/identifier', req)[0], 400)  # AI 送信の同意なし
        with patch('metadata.fetch', lambda u, **kw: (data, 'application/pdf', u)), patch('ai.complete', fake_complete), \
             patch('ai.config', lambda: {'model': 'synthetic-model', 'context_chars': 120000}):
            code, body, _ = self.call('/api/import/identifier', {**req, 'consent': True})
            self.assertEqual(code, 200, body); r = json.loads(body); self.assertTrue(r['created'])
            again = json.loads(self.call('/api/import/identifier', {**req, 'consent': True})[1])
        self.assertEqual(again, {'id': r['id'], 'created': False}); self.assertEqual(len(prompts), 1)
        self.assertIn('resonant coupling body text', prompts[0])
        it = lib.item(r['id'])
        self.assertFalse(it['file']); self.assertEqual(it['url'], url); self.assertEqual(it['title'], 'Summarized Remote Synthetic Paper')
        self.assertIn('合成の要約', it['note']); self.assertIn('PDFは保存していません', it['note'])
        self.assertEqual(lib.page_texts(r['id']), [])  # 本文は残さない
        self.assertTrue(lib.item_topics(r['id']))
        self.assertEqual(sorted(p.name for p in lib.files.iterdir()), files_before)
        self.assertFalse(list(lib.cache.glob('tmp*.pdf')))

    def test_summary_only_upload_keeps_no_pdf(self):
        lib = app.library()
        data = paper('Dropped Summary Synthetic Paper', ['Grace Hopper'], ['dropped compiler body text'], pages=1)
        files_before = sorted(p.name for p in lib.files.iterdir())
        self.assertEqual(self.call('/api/import?name=dropped.pdf&summary=1', data)[0], 400)  # 同意なし
        with patch('ai.complete', lambda messages, max_tokens=800, thinking=False: '目的\nドロップの要約。'), \
             patch('ai.config', lambda: {'model': 'synthetic-model', 'context_chars': 120000}):
            code, body, _ = self.call('/api/import?name=dropped.pdf&summary=1&consent=1', data)
        self.assertEqual(code, 200, body); r = json.loads(body); self.assertTrue(r['created'])
        it = lib.item(r['id'])
        self.assertFalse(it['file']); self.assertEqual(it['title'], 'Dropped Summary Synthetic Paper')
        self.assertIn('ドロップの要約', it['note']); self.assertIn('元: dropped.pdf', it['note'])
        self.assertEqual(lib.page_texts(r['id']), [])
        self.assertEqual(sorted(p.name for p in lib.files.iterdir()), files_before)

    def test_wanted_list_and_drop_with_doi(self):
        lib = app.library()
        known, _ = lib.create({'title': 'Already Here Wanted', 'doi': '10.5555/wanted.known'})
        with tempfile.TemporaryDirectory() as root:
            topic = Path(root, 'noc'); topic.mkdir()
            rows = [{'doi': '10.5555/wanted.known', 'url': 'https://doi.org/10.5555/wanted.known', 'title': 'Already Here Wanted'},
                    {'doi': '10.5555/wanted.new', 'url': 'javascript:alert(1)', 'title': '<img src=x onerror=alert(1)>', 'why': 'NoC の基礎'},
                    {'url': 'https://ieeexplore.ieee.org/document/1234567', 'title': 'IEEE only'}, 'not a dict', {'title': 'no link'}]
            (topic / 'wanted.jsonl').write_text('\n'.join(json.dumps(r) for r in rows) + '\nnot json\n')
            with patch.object(app, 'RESEARCH', Path(root)):
                got = json.loads(self.call('/api/wanted')[1])
                self.assertEqual([(r['title'], r['url'], r['item_id']) for r in got], [
                    ('Already Here Wanted', 'https://doi.org/10.5555/wanted.known', known),
                    ('<img src=x onerror=alert(1)>', 'https://doi.org/10.5555/wanted.new', None),  # http(s) 以外のリンクは DOI に置き換える
                    ('IEEE only', 'https://ieeexplore.ieee.org/document/1234567', None)])
                data = paper('Dropped Wanted Paper', ['Ada Lovelace'], ['no doi printed'], pages=1)
                code, body, _ = self.call('/api/import?name=w.pdf&doi=10.5555/wanted.new&url=javascript:x', data)
                self.assertEqual(code, 200, body)
                it = lib.item(json.loads(body)['id'])
                self.assertEqual(it['doi'], '10.5555/wanted.new'); self.assertEqual(it['url'], ''); self.assertTrue(it['file'])
                self.assertEqual(json.loads(self.call('/api/wanted')[1])[1]['item_id'], it['id'])

    def test_publisher_identifiers_require_manual_pdf(self):
        with patch('metadata.fetch') as fetch, patch('ai.complete') as complete:
            for identifier in ('https://dl.acm.org/doi/10.1145/synthetic', 'https://ieeexplore.ieee.org/document/123',
                               '10.1109/synthetic', 'doi:10.1145/synthetic', 'https://doi.org/10.1109/synthetic'):
                for summary in (True, False):
                    code, body, _ = self.call('/api/import/identifier', {'id': identifier, 'summary_only': summary, 'consent': True})
                    self.assertEqual(code, 400, body)
                    self.assertIn('ご自身で保存', json.loads(body)['error'])
                it = {'title': 'Mock ' + identifier, 'url' if identifier.startswith('https:') else 'doi': identifier}
                iid, _ = app.library().create(it)
                self.assertEqual(self.call(f'/api/items/{iid}/download-pdf', {})[0], 400)
            fetch.assert_not_called()
            complete.assert_not_called()

    def test_manual_upload_keeps_doi_and_clean_source(self):
        pdf = paper('Synthetic Manual Article', ['Grace Hopper'], ['manual upload'], pages=1)
        with patch('metadata.fetch') as fetch:
            code, body, _ = self.call('/api/import?name=sample.pdf&lookup=0&doi=10.1145/manual&url=https%3A%2F%2Fdl.acm.org%2Fdoi%2F10.1145%2Fmanual%3Ftracking%3Dremove', pdf)
            self.assertEqual(code, 200, body)
            item = app.library().item(json.loads(body)['id'])
            self.assertTrue(item['file'])
            self.assertEqual(item['doi'], '10.1145/manual')
            self.assertEqual(item['url'], 'https://dl.acm.org/doi/10.1145/manual')
            fetch.assert_not_called()

    def test_url_import_refuses_private_hosts(self):
        import metadata
        for url in ['http://127.0.0.1:8765/x.pdf', 'http://localhost/x.pdf', 'http://10.0.0.1/x.pdf']:
            with self.assertRaises(ValueError): metadata.fetch(url)


class ImportMetadataTest(unittest.TestCase):
    def test_ieee_docinfo_title_keeps_venue_apart(self):
        a = {'title': '', 'info': {'Title': 'Incremental Reconfiguration for Pipelined Applications - Field-Programmable Custom Computing Machines, 1997. Proceedings., The 5th Annual IEEE Symposium on', 'CreationDate': "D:20040101"}}
        m = app.meta_from_analysis(a, 'x.pdf')
        self.assertEqual(m['title'], 'Incremental Reconfiguration for Pipelined Applications')
        self.assertTrue(m['venue'].startswith('Field-Programmable Custom Computing Machines')); self.assertEqual(m['year'], '1997')
        plain = app.meta_from_analysis({'title': '', 'info': {'Title': 'Pipelines - a gentle introduction to streaming'}}, 'y.pdf')
        self.assertEqual(plain['title'], 'Pipelines - a gentle introduction to streaming'); self.assertEqual(plain['venue'], '')

    def test_crossref_year_of_old_ieee_proceedings_from_doi(self):
        msg = {'DOI': '10.1109/FPGA.1997.624604', 'title': ['Incremental reconfiguration'], 'published-print': {'date-parts': [[2002, 11, 22]]}}
        with patch('metadata.fetch', lambda url, **kw: (json.dumps({'message': msg}).encode(), 'application/json', url)):
            self.assertEqual(metadata.crossref('10.1109/FPGA.1997.624604')[0]['year'], '1997')
            msg['DOI'] = '10.1109/4.760378'; msg['published-print'] = {'date-parts': [[1999, 5]]}
            self.assertEqual(metadata.crossref('10.1109/4.760378')[0]['year'], '1999')

    def test_lookup_without_identifier_uses_matching_title_only(self):
        found = {'title': 'Incremental reconfiguration for pipelined applications', 'authors': ['H. Schmit'], 'year': '1997', 'doi': '10.5555/fccm.1997'}
        with patch('metadata.openalex_by_title', lambda t: {'doi': '10.5555/fccm.1997', 'arxiv': '', 'pdf_url': ''}), \
             patch('metadata.resolve', lambda ident: (found, [('1', 'ref', '')], None)):
            m, refs, msg = app.lookup_meta({'title': 'Incremental Reconfiguration for Pipelined Applications', 'year': '2004'})
            self.assertEqual((m['doi'], m['year'], m['authors'], len(refs), msg), ('10.5555/fccm.1997', '1997', ['H. Schmit'], 1, ''))
            m, refs, _ = app.lookup_meta({'title': 'A completely different synthetic paper title', 'year': '2004'})
            self.assertEqual((m.get('doi'), m['year'], refs), (None, '2004', []))


class SecurityTest(unittest.TestCase):
    def test_ssrf_peer_check_defeats_dns_rebinding(self):
        import metadata, socket
        self.assertFalse(metadata.is_public('::ffff:127.0.0.1')); self.assertFalse(metadata.is_public('100.64.0.1'))
        self.assertFalse(metadata.is_public('169.254.169.254')); self.assertTrue(metadata.is_public('8.8.8.8'))
        # name check passes (public), but the socket actually connects to loopback
        srv = socket.socket(); srv.bind(('127.0.0.1', 0)); srv.listen(1)
        port = srv.getsockname()[1]
        real = socket.getaddrinfo
        fake = lambda host, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 0))] if host == 'rebind.example' else real(host, *a, **k)
        conn = metadata._HTTPConnection('127.0.0.1', port, timeout=5)
        with patch('socket.getaddrinfo', fake):
            with self.assertRaisesRegex(ValueError, 'プライベート'): conn.connect()
        srv.close()

    def test_legacy_endpoint_ignores_server_paths(self):
        handler = object.__new__(app.Handler); sent = {}
        handler.send = lambda code, data, *a, **k: sent.update(code=code, data=data)
        with patch('app.process', side_effect=lambda j: j) as proc:
            handler.dispatch('POST', '/api/pdf', {}, {'op': 'text', 'path': '/etc/passwd', 'pdf': 'eA=='})
        self.assertNotIn('path', proc.call_args[0][0])

    def test_bibtex_neutralises_tex(self):
        lib = app.library()
        iid, _ = lib.create({'title': r'Evil}} \input{/etc/passwd} 100%', 'authors': ['A_B'], 'url': 'https://x.org/a_b}{\\x', 'doi': '10.1/a_b'})
        bib = lib.bibtex([iid])
        self.assertNotIn(r'\input', bib); self.assertIn(r'\textbackslash{}input\{', bib)
        self.assertIn('url = {https://x.org/a_bx}', bib); self.assertIn('doi = {10.1/a_b}', bib)
        self.assertEqual(bib.count('{') - bib.count(r'\{'), bib.count('}') - bib.count(r'\}'))

    def test_vocab_tsv_is_html_escaped(self):
        lib = app.library(); vid, _ = lib.add_vocab({'term': 'xsstest', 'meaning': '<img src=x onerror=alert(1)>', 'context': 'line1\nline2'})
        handler = object.__new__(app.Handler); out = {}
        handler.send = lambda code, data, *a, **k: out.update(data=data)
        handler.get_vocab(['export'], {}, None)
        row = next(l for l in out['data'].decode().splitlines() if l.startswith('xsstest'))
        self.assertIn('&lt;img', row); self.assertIn('line1<br>line2', row); self.assertNotIn('<img', row)
        lib.delete_vocab(vid)

    def test_zotero_storage_path_cannot_escape(self):
        import metadata
        z = Path(tempfile.mkdtemp()); (z / 'storage' / 'K1').mkdir(parents=True)
        (z / 'outside.pdf').write_bytes(paper('Outside File', ['A B'], ['x'], pages=1))
        db = sqlite3.connect(z / 'zotero.sqlite')
        db.executescript('''
        create table itemTypes(itemTypeID integer, typeName text); insert into itemTypes values(1,'journalArticle'),(2,'attachment');
        create table items(itemID integer, itemTypeID integer, dateAdded text, key text); insert into items values(1,1,'',"P1"),(2,2,'',"K1");
        create table fields(fieldID integer, fieldName text); create table itemDataValues(valueID integer, value text); create table itemData(itemID integer, fieldID integer, valueID integer);
        create table creators(creatorID integer, firstName text, lastName text); create table itemCreators(itemID integer, creatorID integer, orderIndex integer);
        create table tags(tagID integer, name text); create table itemTags(itemID integer, tagID integer);
        create table collections(collectionID integer, collectionName text, parentCollectionID integer); create table collectionItems(collectionID integer, itemID integer);
        create table itemNotes(itemID integer, parentItemID integer, note text); create table deletedItems(itemID integer);
        create table itemAttachments(itemID integer, parentItemID integer, contentType text, path text); insert into itemAttachments values(2,1,'application/pdf','storage:../../outside.pdf');
        create table itemAnnotations(itemID integer, parentItemID integer, type integer, text text, comment text, color text, position text);
        '''); db.commit(); db.close()
        [(meta, pdf, annots, key)] = list(metadata.zotero_records(z))
        self.assertIsNone(pdf)

    def test_security_headers(self):
        handler = object.__new__(app.Handler); headers = {}
        handler.send_response = lambda code: None; handler.end_headers = lambda: None
        handler.send_header = lambda k, v: headers.__setitem__(k, v); handler.wfile = io.BytesIO()
        handler.send(200, {'ok': True})
        self.assertIn("require-trusted-types-for 'script'", headers['Content-Security-Policy'])
        self.assertEqual(headers['X-Frame-Options'], 'DENY'); self.assertEqual(headers['Cache-Control'], 'no-store')


if __name__ == '__main__': unittest.main(verbosity=2)
