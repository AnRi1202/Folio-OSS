"""合成データでの「PDFを取得」候補生成（ネットワークなし。metadata.fetch は差し替え）。"""
import json, unittest
import metadata


class PublisherPdf(unittest.TestCase):
    def test_springer_and_nature(self):
        self.assertEqual(metadata.publisher_pdf('10.1007/978-3-032-29365-7_5'),
                         'https://link.springer.com/content/pdf/10.1007/978-3-032-29365-7_5.pdf')
        self.assertEqual(metadata.publisher_pdf('https://doi.org/10.1038/nature08160'),
                         'https://www.nature.com/articles/nature08160.pdf')

    def test_unknown_prefix_returns_empty(self):
        self.assertEqual(metadata.publisher_pdf('10.1109/ICCAD.2026.123456'), '')
        self.assertEqual(metadata.publisher_pdf(''), '')


class OpenAlexByTitle(unittest.TestCase):
    def _patch(self, responses):
        calls = []
        def fake_fetch(url, **kw):
            calls.append(url)
            return json.dumps(responses[len(calls) - 1] if len(calls) <= len(responses) else {}), 200, 'application/json'
        orig = metadata.fetch
        metadata.fetch = fake_fetch
        self.addCleanup(setattr, metadata, 'fetch', orig)
        return calls

    def test_title_search_match(self):
        work = {'doi': 'https://doi.org/10.1007/s11265-023-00001-2',
                'title': 'NUKE: An Automatic Pattern Fusion Framework for CGRAs Using E-graphs',
                'best_oa_location': {'pdf_url': 'https://example.org/nuke.pdf'},
                'locations': [{'landing_page_url': 'https://arxiv.org/abs/2601.01234'}]}
        self._patch([{'results': [work]}])
        got = metadata.openalex_by_title('NUKE: An Automatic Pattern Fusion Framework for CGRAs using E-graphs')
        self.assertEqual(got['doi'], '10.1007/s11265-023-00001-2')
        self.assertEqual(got['pdf_url'], 'https://example.org/nuke.pdf')
        self.assertEqual(got['arxiv'], '2601.01234')

    def test_fuzzy_search_requires_all_words(self):
        unrelated = {'doi': 'https://doi.org/10.1007/x', 'title': 'Totally Different Paper', 'best_oa_location': None, 'locations': []}
        self._patch([{'results': []}, {'results': [unrelated]}])
        self.assertIsNone(metadata.openalex_by_title('NUKE: An Automatic Pattern Fusion Framework for CGRAs'))

    def test_no_results_returns_none(self):
        self._patch([{'results': []}, {'results': []}])
        self.assertIsNone(metadata.openalex_by_title('NUKE: An Automatic Pattern Fusion Framework for CGRAs'))

    def test_short_title_skips_network(self):
        self._patch([])
        self.assertIsNone(metadata.openalex_by_title('NUKE'))


if __name__ == '__main__':
    unittest.main()
