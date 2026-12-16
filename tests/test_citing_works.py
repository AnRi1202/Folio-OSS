import json
import unittest
from unittest.mock import patch
import metadata


class CitingWorksTest(unittest.TestCase):
    def test_ranked_results_and_safe_links(self):
        match = {'found': True, 'status': 'matched', 'source_url': 'https://openalex.org/W123', 'title': 'Original'}
        payload = {'meta': {'count': 12}, 'results': [
            {'id': 'https://openalex.org/W456', 'title': 'Follow-up', 'cited_by_count': 42, 'publication_year': 2020},
            {'id': 'https://evil.example/W1', 'title': 'Bad link'}]}
        with patch.object(metadata, 'publication_details', return_value=match), patch.object(metadata, 'fetch', return_value=(json.dumps(payload).encode(), '', '')) as fetch:
            result = metadata.citing_works('Original')
        self.assertIn('filter=cites:W123', fetch.call_args.args[0])
        self.assertIn('sort=cited_by_count:desc', fetch.call_args.args[0])
        self.assertEqual(result['total'], 12)
        self.assertEqual([x['citations'] for x in result['items']], [42])

    def test_ambiguous_match_does_not_search_citations(self):
        with patch.object(metadata, 'publication_details', return_value={'status': 'ambiguous'}), patch.object(metadata, 'fetch') as fetch:
            self.assertEqual(metadata.citing_works('Title')['status'], 'ambiguous')
            fetch.assert_not_called()

    def test_selected_candidate_uses_validated_id(self):
        work = {'id': 'https://openalex.org/W123', 'title': 'Chosen paper'}
        listing = {'meta': {'count': 0}, 'results': []}
        replies = [(json.dumps(x).encode(), '', '') for x in (work, listing)]
        with patch.object(metadata, 'fetch', side_effect=replies) as fetch:
            result = metadata.citing_works('', work_id='W123')
        self.assertEqual(result['matched']['title'], 'Chosen paper')
        self.assertIn('filter=cites:W123', fetch.call_args.args[0])
        with self.assertRaises(ValueError): metadata.citing_works('', work_id='../other')
