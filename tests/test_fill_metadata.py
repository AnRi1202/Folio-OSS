import importlib.util, json, sys, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import metadata
spec = importlib.util.spec_from_file_location('fill_metadata', Path(__file__).resolve().parents[1] / 'fill-metadata.py')
fill = importlib.util.module_from_spec(spec); spec.loader.exec_module(fill)


def item(**kw):
    return {'id': 1, 'title': 'Synthetic Reconfigurable Array Paper', 'year': '', 'venue': '', 'doi': '', 'arxiv': '', 'url': '', 'abstract': '', 'authors': [], **kw}


class FillMetadataTest(unittest.TestCase):
    def test_only_empty_fields_are_filled(self):
        found = {'title': 'Other', 'year': '2020', 'venue': 'Synthetic Conf', 'authors': ['A B'], 'doi': '10.1/x'}
        self.assertEqual(fill.changes(item(venue='Kept'), found), {'year': '2020', 'doi': '10.1/x', 'authors': ['A B']})
        self.assertNotIn('authors', fill.changes(item(authors=['Kept']), found))

    def test_identifier_first_then_title_with_match_check(self):
        resolve = mock.Mock(return_value=({'title': 'x', 'year': '2021'}, [], None))
        self.assertEqual(fill.lookup(item(doi='10.1/x'), resolve, mock.Mock())[1], 'id')
        by_title = mock.Mock(return_value={'doi': '10.1/y', 'arxiv': ''})
        resolve = mock.Mock(return_value=({'title': 'Synthetic reconfigurable array paper', 'year': '2022'}, [], None))
        found, how = fill.lookup(item(), resolve, by_title)
        self.assertEqual((found['year'], how), ('2022', 'title'))
        resolve = mock.Mock(return_value=({'title': 'An unrelated survey of memory', 'year': '2022'}, [], None))
        found, why = fill.lookup(item(), resolve, by_title)
        self.assertIsNone(found); self.assertIn('タイトル不一致', why)

    def test_failed_identifier_falls_back_to_title(self):
        resolve = mock.Mock(side_effect=[ValueError('404'), ({'title': 'Synthetic Reconfigurable Array Paper', 'year': '2019'}, [], None)])
        found, how = fill.lookup(item(doi='10.1/broken'), resolve, mock.Mock(return_value={'doi': '10.1/ok', 'arxiv': ''}))
        self.assertEqual((found['year'], how), ('2019', 'title'))

    def test_crossref_prefers_proceedings_year_over_registration_date(self):
        msg = {'title': ['T'], 'issued': {'date-parts': [[None]]}, 'created': {'date-parts': [[2003, 1, 20]]},
               'event': {'name': '1999 IEEE Synthetic Conference'}, 'container-title': ['Synthetic &amp;amp; Proceedings']}
        with mock.patch.object(metadata, 'fetch', return_value=(json.dumps({'message': msg}).encode(), 'application/json', '')):
            meta, _ = metadata.crossref('10.1/synthetic')
        self.assertEqual((meta['year'], meta['venue']), ('1999', 'Synthetic & Proceedings'))


if __name__ == '__main__': unittest.main()
