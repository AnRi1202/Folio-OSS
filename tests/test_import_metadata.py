"""自動取り込みの書誌（題名の推定・仮の DOI・Crossref の副題・照会の再試行と代替経路）と、参考文献の題名照合。合成 PDF と合成応答のみ。"""
import io, json, os, sys, tempfile, unittest, urllib.error
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('PDF_WORKBENCH_DATA', tempfile.mkdtemp(prefix='wb-test-'))
from reportlab.pdfgen import canvas
import app, library, metadata, worker


def analyze(draw):
    b = io.BytesIO(); c = canvas.Canvas(b, pagesize=(612, 792)); draw(c); c.showPage(); c.save()
    return worker.analyze(b.getvalue())


def http_error(code):
    return urllib.error.HTTPError('https://api.example/x', code, 'synthetic', {}, None)


class TitleGuessTest(unittest.TestCase):
    def test_text_scaled_from_a_one_point_font_is_still_a_title(self):
        def draw(c):
            c.saveState(); c.scale(18, 18); c.setFont('Helvetica', 1)
            c.drawString(60 / 18, 700 / 18, 'Synthetic Modulo Graph Embedding for Arrays'); c.restoreState()
            c.setFont('Helvetica', 10); c.drawString(60, 660, 'A. Author, B. Author')
        self.assertEqual(analyze(draw)['title'], 'Synthetic Modulo Graph Embedding for Arrays')

    def test_figure_labels_and_a_page_watermark_are_not_the_title(self):
        def draw(c):
            c.setFont('Helvetica', 120); c.drawString(150, 400, '2026')  # watermark across the page
            c.setFont('Helvetica', 20); c.drawString(60, 720, 'Synthetic Hierarchical Mapping on Arrays')
            c.setFont('Helvetica', 26)
            for i in range(4): c.drawString(60, 560 - 30 * i, 'PE PE PE RF PE PE')  # figure on page 1, larger than the title
        self.assertEqual(analyze(draw)['title'], 'Synthetic Hierarchical Mapping on Arrays')

    def test_template_doi_is_skipped_for_the_real_one(self):
        def draw(c):
            c.setFont('Helvetica', 9)
            c.drawString(60, 100, 'https://doi.org/10.1145/nnnnnnn.nnnnnnn arXiv:2508.02167v1')
        a = analyze(draw); self.assertEqual((a['doi'], a['arxiv']), ('', '2508.02167'))
        a = analyze(lambda c: c.drawString(60, 100, 'doi 10.1145/1122445.1122456 then 10.5555/real.123'))
        self.assertEqual(a['doi'], '10.5555/real.123')


class LookupTest(unittest.TestCase):
    def test_crossref_subtitle_completes_a_short_title(self):
        msg = {'DOI': '10.1145/3195970.3196101', 'title': ['RAMP'], 'subtitle': ['Resource-aware mapping for CGRAs']}
        with patch('metadata.fetch', lambda url, **kw: (json.dumps({'message': msg}).encode(), 'application/json', url)):
            self.assertEqual(metadata.crossref(msg['DOI'])[0]['title'], 'RAMP: Resource-aware mapping for CGRAs')
            msg['title'] = ['RAMP: Resource-aware mapping for CGRAs']  # already joined: not doubled
            self.assertEqual(metadata.crossref(msg['DOI'])[0]['title'], 'RAMP: Resource-aware mapping for CGRAs')

    def test_rate_limit_is_waited_out(self):
        found = {'title': 'Synthetic arXiv paper', 'arxiv': '2512.02884', 'year': '2025'}
        arxiv = patch('metadata.arxiv', side_effect=[http_error(429), found])
        with arxiv as call, patch('time.sleep') as sleep:
            m, _, msg = app.lookup_meta({'title': 'x', 'arxiv': '2512.02884'})
        self.assertEqual((m['year'], msg, call.call_count, sleep.call_count), ('2025', '', 2, 1))
        with patch('metadata.arxiv', side_effect=http_error(404)) as call, patch('time.sleep') as sleep, \
             patch('metadata.openalex_by_title', return_value=None):
            m, _, msg = app.lookup_meta({'title': 'x', 'arxiv': '2512.02884'})
        self.assertEqual((call.call_count, sleep.call_count), (1, 0)); self.assertIn('404', msg)

    def test_failed_doi_falls_back_to_the_arxiv_id(self):
        found = {'title': 'An MLIR-Based Synthetic Framework', 'arxiv': '2508.02167', 'doi': '', 'year': '2025'}
        with patch('metadata.crossref', side_effect=http_error(404)), patch('metadata.arxiv', return_value=found):
            m, _, msg = app.lookup_meta({'title': 'x', 'doi': '10.1145/bogus', 'arxiv': '2508.02167'})
        self.assertEqual((m['title'], m['year'], msg), (found['title'], '2025', ''))

    def test_doi_of_a_cited_work_is_dropped(self):
        page1 = 'Synthetic Context Cache for Arrays\nA. Author\n[1] B. Other, Survey of synthetic arrays, doi:10.5555/cited'
        cited = {'title': 'Survey of synthetic arrays', 'doi': '10.5555/cited', 'year': '2009'}
        with patch('metadata.crossref', return_value=(cited, [])), patch('metadata.openalex_by_title', return_value=None), \
             patch('metadata.openalex_by_first_lines', return_value=None):
            m, refs, msg = app.lookup_meta({'title': 'Synthetic Context Cache for Arrays', 'doi': '10.5555/cited'}, page1.split('[1]')[0])
        self.assertEqual((m['doi'], m['title'], refs), ('', 'Synthetic Context Cache for Arrays', [])); self.assertIn('別の文献', msg)
        own = {'title': 'Synthetic context cache for arrays', 'doi': '10.5555/own', 'year': '2017'}
        with patch('metadata.crossref', return_value=(own, [])):  # its own record: the title is printed on page 1
            self.assertEqual(app.lookup_meta({'title': 'x', 'doi': '10.5555/own'}, page1)[0]['year'], '2017')
        # a reference list on page 1 (short letters): the cited title is printed, but far below the top
        letter = 'Synthetic Context Cache for Arrays\nA. Author\n' + 'Body text of the letter. ' * 60 + '\n[1] B. Other, Survey of synthetic arrays'
        with patch('metadata.crossref', return_value=(cited, [])), patch('metadata.openalex_by_title', return_value=None), \
             patch('metadata.openalex_by_first_lines', return_value=None):
            self.assertEqual(app.lookup_meta({'title': 'Synthetic Context Cache for Arrays', 'doi': '10.5555/cited'}, letter)[0]['doi'], '')

    def test_first_lines_of_page_one_find_the_paper_only_when_its_title_is_printed(self):
        page1 = '1\nSynthetic HiMap: Fast and Scalable Mapping\non Arrays via Hierarchical Abstraction\nA. Author, B. Author\nAbstract—'
        works = [{'title': 'Unrelated Survey of Arrays', 'doi': 'https://doi.org/10.5555/other'},
                 {'title': 'Synthetic HiMap: Fast and Scalable Mapping on Arrays via Hierarchical Abstraction', 'doi': 'https://doi.org/10.5555/himap'}]
        asked = []
        def fetch(url, **kw):
            asked.append(url); return json.dumps({'results': works}).encode(), 'application/json', url
        with patch('metadata.fetch', fetch):
            hit = metadata.openalex_by_first_lines(page1)
        self.assertEqual((hit['doi'], len(asked)), ('10.5555/himap', 1))
        self.assertIn('title.search', asked[0]); self.assertNotIn('Author', asked[0])  # the two title lines, not the author line
        with patch('metadata.fetch', lambda url, **kw: (json.dumps({'results': works[:1]}).encode(), '', url)):
            self.assertIsNone(metadata.openalex_by_first_lines(page1))
        found = {'title': works[1]['title'], 'doi': '10.5555/himap', 'year': '2022'}
        with patch('metadata.openalex_by_title', return_value=None), \
             patch('metadata.openalex_by_first_lines', return_value={**metadata._openalex_hit(works[1])}), \
             patch('metadata.resolve', return_value=(found, [('1', 'ref', '')], None)):
            m, refs, msg = app.lookup_meta({'title': 'PE PE PE PE PE PE', 'year': ''}, page1)
        self.assertEqual((m['title'], m['doi'], len(refs), msg), (found['title'], '10.5555/himap', 1, ''))
        with patch('metadata.openalex_by_title', return_value=None), \
             patch('metadata.openalex_by_first_lines', return_value={'title': 'Synthetic Thesis Title Without DOI', 'doi': '', 'arxiv': ''}):
            self.assertEqual(app.lookup_meta({'title': 'thesis2009'}, page1)[0]['title'], 'Synthetic Thesis Title Without DOI')


class ReferenceTitleTest(unittest.TestCase):
    def test_trailing_parenthetical_is_not_required_in_references(self):
        lib = library.Library(Path(tempfile.mkdtemp(prefix='wb-test-')))
        a, _ = lib.create({'title': 'REGIMap: Register-Aware Application Mapping on Coarse-Grained Reconfigurable Architectures (CGRAs)'})
        b, _ = lib.create({'title': 'Networks on chips: a new SoC paradigm（Benini & De Micheli, IEEE Computer 2002）'})
        c, _ = lib.create({'title': 'Coarse Grained Reconfigurable Array (CGRA)'})  # a generic phrase without it
        self.assertIn(a, lib.match_text('M. Hamzeh et al. Regimap: register-aware application mapping on coarse-grained reconfigurable architectures. In DAC 13.'))
        self.assertIn(a, lib.match_text('M. Hamzeh. REGIMap: Register-aware application mapping on coarse-grained reconfigurable architectures (CGRAs). DAC 2013.'))
        self.assertIn(b, lib.match_text('L. Benini, G. De Micheli: Networks on chips: a new SoC paradigm. IEEE Computer 35(1), 2002'))
        self.assertNotIn(c, lib.match_text('F. Bouwens. Architectural exploration of the ADRES coarse-grained reconfigurable array. ARC 2007.'))
        self.assertIn(c, lib.match_text('Lecture notes: Coarse Grained Reconfigurable Array (CGRA), 2020.'))
        citing, _ = lib.create({'title': 'Citing paper'})
        lib.set_refs(citing, [('1', 'M. Hamzeh et al. Regimap: register-aware application mapping on coarse-grained reconfigurable architectures. In DAC.', '')])
        self.assertEqual([x['id'] for x in lib.cited_by(a)], [citing])


if __name__ == '__main__': unittest.main()
