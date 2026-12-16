"""Resumable publication enrichment CLI: conservative match, empty-only writes, private checkpoint."""
import importlib.util, json, os, sqlite3, tempfile, unittest
from pathlib import Path
from unittest import mock

sys_path = str(Path(__file__).resolve().parents[1])
import sys
sys.path.insert(0, sys_path)
import library, metadata

spec = importlib.util.spec_from_file_location('enrich_publication', Path(sys_path) / 'enrich-publication.py')
enrich = importlib.util.module_from_spec(spec); spec.loader.exec_module(enrich)


class EnrichPublicationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='enrich-pub-')
        self.lib = library.Library(Path(self.tmp))

    def tearDown(self):
        self.lib.db.close()

    def test_would_save_never_overwrites_manual_venue_or_citations(self):
        details = {'found': True, 'published': True, 'venue': 'Example Conf', 'citations': 9,
                   'authors': [{'name': 'A', 'institutions': ['U'], 'affiliations': []}]}
        it = {'venue': 'Manually Chosen', 'cited_by': 3}
        plan = enrich.would_save(it, details)
        self.assertFalse(plan['venue']); self.assertFalse(plan['citations']); self.assertTrue(plan['affiliations'])
        empty = {'venue': 'arXiv', 'cited_by': None}
        plan2 = enrich.would_save(empty, details)
        self.assertTrue(plan2['venue']); self.assertTrue(plan2['citations'])

    def test_lookup_prefers_doi_and_records_statuses(self):
        hit = {'found': True, 'status': 'matched', 'published': True, 'venue': 'J', 'citations': 1, 'authors': []}
        with mock.patch.object(metadata, 'publication_details', return_value=hit) as fn:
            out = enrich.lookup({'title': 'T', 'doi': '10.1/x'})
        self.assertEqual(out['status'], 'matched')
        fn.assert_called_once_with('T', '10.1/x')
        with mock.patch.object(metadata, 'publication_details', side_effect=ValueError('タイトルが短い')):
            out = enrich.lookup({'title': 'x', 'doi': ''})
        self.assertEqual(out['status'], 'no_match')

    def test_apply_publication_via_cli_helpers_writes_backup_and_checkpoint(self):
        iid, _ = self.lib.create({'title': 'Synthetic Exact Enrichment Title', 'venue': '', 'doi': '10.1234/enrich'})
        details = {'found': True, 'status': 'matched', 'source': 'OpenAlex', 'published': True,
                   'venue': 'Synthetic Journal', 'citations': 4, 'source_url': 'https://openalex.org/W1',
                   'authors': [{'name': 'Pat', 'institutions': ['Synth U'], 'affiliations': ['Synth Lab']}]}
        state = Path(self.tmp) / 'state'; state.mkdir()
        ckpt = enrich.load_checkpoint(state / enrich.CHECKPOINT)
        with mock.patch.object(enrich, 'lookup', return_value=details):
            entry, _, backed, rate = enrich.process_one(
                self.lib, self.lib.item(iid), apply=True, state_dir=state, ckpt=ckpt, backed_up=False)
        self.assertFalse(rate); self.assertTrue(backed)
        self.assertTrue((state / enrich.BACKUP).exists())
        it = self.lib.item(iid)
        self.assertEqual(it['venue'], 'Synthetic Journal')
        self.assertEqual(it['cited_by'], 4)
        self.assertEqual(it['extra']['publication']['authors'][0]['affiliations'], ['Synth Lab'])
        self.assertTrue(entry['venue'] and entry['citations'] and entry['affiliations'])
        # Second apply must not clobber a manual venue.
        self.lib.update(iid, {'venue': 'Kept Venue'})
        with mock.patch.object(enrich, 'lookup', return_value=details):
            enrich.process_one(self.lib, self.lib.item(iid), apply=True, state_dir=state, ckpt=ckpt, backed_up=True)
        self.assertEqual(self.lib.item(iid)['venue'], 'Kept Venue')

    def test_checkpoint_omits_titles_and_is_private_modeled(self):
        path = Path(self.tmp) / 'checkpoint.json'
        data = {'version': 1, 'processed': {'12': {'status': 'matched', 'venue': True, 'citations': False, 'affiliations': True, 'at': 1.0}},
                'stats': enrich._empty_stats(), 'backup': None, 'stopped': None}
        enrich.save_checkpoint(path, data)
        raw = path.read_text()
        self.assertNotIn('title', raw.lower())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        loaded = enrich.load_checkpoint(path)
        self.assertEqual(loaded['processed']['12']['status'], 'matched')


if __name__ == '__main__':
    unittest.main()
