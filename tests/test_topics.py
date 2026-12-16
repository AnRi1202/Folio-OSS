"""テーマ語抽出（純粋関数）と関連検索 related()・API route のテスト。"""
import io, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TMP = tempfile.mkdtemp(prefix='wb-topics-')
os.environ['PDF_WORKBENCH_DATA'] = TMP
import app, topics


def paper(title, authors, body):
    from reportlab.pdfgen import canvas
    b = io.BytesIO(); c = canvas.Canvas(b, pagesize=(612, 792))
    c.setFont('Helvetica-Bold', 18); c.drawString(60, 720, title)
    c.setFont('Helvetica', 11); c.drawString(60, 695, ', '.join(authors))
    y = 640
    for line in body: c.drawString(60, y, line); y -= 14
    c.showPage(); c.save(); return b.getvalue()


class ExtractTest(unittest.TestCase):
    def test_english_frequency_stopwords_and_title_boost(self):
        body = ['scheduling cgra mapping is hard. scheduling cgra mapping. scheduling cgra mapping.']
        scored = topics.extract(body, 'CGRA Mapping under Scheduling Constraints', '')
        self.assertIn('cgra', scored); self.assertIn('scheduling', scored)
        self.assertNotIn('the', scored); self.assertNotIn('system', scored)
        self.assertGreater(scored['cgra'], scored['hard'])
        self.assertEqual(scored['constraints'], 6)  # タイトルのみの語は boost 6

    def test_japanese_katakana_and_kanji_terms(self):
        scored = topics.extract(['アナログ回路の浮動小数点の設計とアナログ比較器'], '', '')
        self.assertIn('アナログ', scored); self.assertIn('浮動小数点', scored); self.assertIn('比較器', scored)
        self.assertNotIn('設計', scored)  # 汎用漢字語は停止語

    def test_pdf_ligatures_do_not_split_words(self):
        scored = topics.extract(['The Reconﬁgurable Array uses ﬂoating point.'], '', '')
        self.assertIn('reconfigurable', scored); self.assertIn('floating', scored)
        self.assertNotIn('recon', scored); self.assertNotIn('gurable', scored)

    def test_limit_and_stable_order(self):
        body = [' '.join(f'alpha{i} beta{i}' for i in range(50))]
        scored = topics.extract(body, '', '', limit=3)
        self.assertEqual(len(scored), 3)
        self.assertEqual(list(topics.extract(['x y z'], '', '', limit=15)), [])  # 2文字英字語は対象外


class RelatedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = app.library()
        cls.x, _, _ = app.import_pdf(paper('CGRA Mapping Exploration Tool', ['Ann Lee'], ['cgra mapping scheduling ' * 30]), 'x.pdf')
        cls.y, _, _ = app.import_pdf(paper('Scheduling for Coarse Grained Arrays', ['Bob Chen'], ['scheduling cgra ' * 20 + ' cooking ' * 5]), 'y.pdf')
        cls.z, _, _ = app.import_pdf(paper('Pastry Baking Traditions', ['Cara Diaz'], ['flour sugar butter baking ' * 20]), 'z.pdf')

    def test_topics_indexed_on_import(self):
        terms = [t for t, _ in self.lib.item_topics(self.x)]
        self.assertIn('cgra', terms); self.assertIn('mapping', terms)

    def test_related_by_shared_topics_excludes_self_and_unrelated(self):
        rel = self.lib.related(self.x)
        ids = [r['id'] for r in rel]
        self.assertEqual(ids[0], self.y)
        self.assertNotIn(self.x, ids); self.assertNotIn(self.z, ids)
        top = rel[0]
        self.assertIn('テーマ語', top['reasons'])
        self.assertIn('cgra', top['shared_terms'])

    def test_related_by_shared_tag_and_deleted_excluded(self):
        self.lib.update(self.x, {'tags': ['survey']}); self.lib.update(self.z, {'tags': ['survey']})
        rel = self.lib.related(self.x)
        z = next(r for r in rel if r['id'] == self.z)
        self.assertIn('タグ一致', z['reasons'])
        self.lib.update(self.z, {'deleted': True})
        self.assertNotIn(self.z, [r['id'] for r in self.lib.related(self.x)])
        self.lib.update(self.z, {'deleted': False})
        self.lib.update(self.x, {'tags': []}); self.lib.update(self.z, {'tags': []})

    def test_related_unknown_item_raises(self):
        with self.assertRaises(KeyError): self.lib.related(999999)

    def test_purge_removes_topics(self):
        tmp, _, _ = app.import_pdf(paper('Temp Topics Deletion', ['E F'], ['temporary cgra body ' * 5]), 't.pdf')
        self.assertTrue(self.lib.item_topics(tmp))
        self.lib.update(tmp, {'deleted': True}); self.lib.purge(tmp)
        self.assertEqual(self.lib.item_topics(tmp), [])

    def test_api_route_returns_topics_and_items(self):
        handler = object.__new__(app.Handler)
        out = handler.get_items([str(self.x), 'related'], {}, None)
        self.assertIn('topics', out); self.assertIn('items', out)
        self.assertTrue(any(r['id'] == self.y for r in out['items']))


if __name__ == '__main__': unittest.main(verbosity=2)
