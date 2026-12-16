"""Citation graph is inferred, directed, read-only, and excludes deleted items."""
import tempfile
import unittest
from pathlib import Path
from library import Library


class CitationGraphTest(unittest.TestCase):
    def test_identifiers_title_variants_and_deletion(self):
        with tempfile.TemporaryDirectory() as temp:
            lib = Library(Path(temp))
            try:
                a, _ = lib.create({'title': 'Source architecture survey article', 'year': '2025', 'tags': ['未読']})
                b, _ = lib.create({'title': 'A long target architecture title', 'doi': '10.1234/test'})
                variant, _ = lib.create({'title': 'A long target architecture title', 'doi': '10.1234/test'}, deduplicate_doi=False)
                other, _ = lib.create({'title': 'Another paper with a sufficiently long title', 'arxiv': '2401.12345'})
                gone, _ = lib.create({'title': 'Deleted architecture paper title', 'doi': '10.9999/deleted'})
                lib.update(gone, {'deleted': True})
                lib.set_refs(a, [(str(i), r['raw'], r.get('doi', '')) for i, r in enumerate([{'raw': 'Target doi:10.1234/test', 'doi': '10.1234/test'},
                                 {'raw': 'Duplicate citation doi:10.1234/test'},
                                 {'raw': 'Another paper with a sufficiently long title'},
                                 {'raw': 'arXiv:2401.12345v2'},
                                 {'raw': 'Unrelated doi:10.1234/testing'},
                                 {'raw': 'Unrelated doi:10.1234/test-other'},
                                 {'raw': 'Unrelated doi:10.1234/test.123'},
                                 {'raw': 'Deleted doi:10.9999/deleted'},
                                 {'raw': 'Source architecture survey article'}])])
                lib.set_refs(gone, [('1', 'doi:10.1234/test', '')])
                col = lib.add_collection('Test'); lib.file_into(col, [a])
                before = lib.db.total_changes
                graph = lib.citation_graph()
                self.assertEqual(before, lib.db.total_changes)
                self.assertEqual({n['id'] for n in graph['nodes']}, {a, b, variant, other})
                edges = {(e['source'], e['target']): e for e in graph['edges']}
                self.assertEqual(set(edges), {(a, b), (a, variant), (a, other)})
                self.assertEqual(edges[a, b]['count'], 2)
                self.assertEqual(edges[a, other]['methods'], ['title', 'arxiv'])
                self.assertEqual(graph['stats'], {'references': 9, 'linked_references': 4, 'unmatched_references': 5})
                node = next(n for n in graph['nodes'] if n['id'] == a)
                self.assertEqual(node['collections'], [col]); self.assertEqual(node['tags'], ['未読'])
                self.assertNotIn('file', node)
            finally:
                lib.db.close()
