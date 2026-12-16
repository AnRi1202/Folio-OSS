"""OpenAlex API key: read from env or the config file, sent only to api.openalex.org and never across redirects."""
import os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import metadata


class OpenAlexKeyTest(unittest.TestCase):
    def sent_request(self, url):
        opener = mock.Mock(); opener.open.side_effect = RuntimeError('stop')
        with mock.patch.object(metadata, 'public_host'), mock.patch('urllib.request.build_opener', return_value=opener):
            with self.assertRaises(RuntimeError): metadata.fetch(url)
        return opener.open.call_args.args[0]

    def test_key_from_env_or_config_file(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': d, 'PDF_WORKBENCH_OPENALEX_KEY': ''}):
            self.assertEqual(metadata.openalex_key(), '')
            (Path(d) / 'folio').mkdir(); (Path(d) / 'folio' / 'openalex.key').write_text('filekey\n')
            self.assertEqual(metadata.openalex_key(), 'filekey')
            with mock.patch.dict(os.environ, {'PDF_WORKBENCH_OPENALEX_KEY': 'envkey'}):
                self.assertEqual(metadata.openalex_key(), 'envkey')

    def test_key_only_to_openalex_and_not_redirected(self):
        with mock.patch.dict(os.environ, {'PDF_WORKBENCH_OPENALEX_KEY': 'k'}):
            req = self.sent_request('https://api.openalex.org/works?search=x')
            self.assertEqual(req.unredirected_hdrs.get('Authorization'), 'Bearer k')
            self.assertNotIn('Authorization', req.headers)
            self.assertFalse(self.sent_request('https://api.crossref.org/works/10.1/x').has_header('Authorization'))


if __name__ == '__main__':
    unittest.main()
