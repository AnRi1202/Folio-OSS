"""Professor directory preserves source rows, privacy boundaries, and uncertain author matches."""
import io
import json
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from library import Library
from people import Directory,ImageCandidates,portrait_matches,sheet_csv_url,safe_url


class PeopleTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.lib=Library(self.temp.name);self.directory=Directory(self.lib)
    def tearDown(self):self.lib.db.close();self.temp.cleanup()
    def test_import_merge_source_and_matching(self):
        text='f,Professor,Lab URL,個人web,主分類,関連キーワード,志望度,個人的メモ\nExample U,Jane Smith,https://example.edu/lab,https://example.edu/jane,CGRA,CGRA; Mixed Precision,高,private note\nExample U,Jane Smith,,https://example.edu/wrong,,,,\n'
        report=self.directory.import_csv(text,'https://docs.google.com/spreadsheets/d/example/edit')
        self.assertEqual((report['created'],report['merged']),(1,1));pid=report['ids'][0]
        p=self.directory.get(pid);self.assertEqual(p['personal_url'],'https://example.edu/jane');self.assertEqual(len(p['source_rows']),2)
        again=self.directory.import_csv(text);self.assertEqual(again['created'],0);self.assertEqual(len(self.directory.get(pid)['source_rows']),2)
        exact,_=self.lib.create({'title':'An exact author example','authors':['Jane Smith']})
        ambiguous,_=self.lib.create({'title':'An ambiguous author example','authors':['J. Smith']})
        unrelated,_=self.lib.create({'title':'Different person','authors':['John Doe']})
        matched={r['id']:r['match'] for r in self.directory.get(pid)['papers']}
        self.assertEqual(matched,{exact:'full_name',ambiguous:'initials'})
        self.directory.link(pid,unrelated)
        self.assertEqual(next(r['match'] for r in self.directory.get(pid)['papers'] if r['id']==unrelated),'confirmed')
        self.directory.link(pid,unrelated,False)
        self.assertNotIn(unrelated,{r['id'] for r in self.directory.get(pid)['papers']})
        found={p['id']:p['match'] for p in self.directory.for_item(exact)};self.assertEqual(found,{pid:'full_name'})
        self.assertEqual(self.directory.for_item(exact)[0]['authors'],['Jane Smith'])
        self.assertEqual(self.directory.for_item(ambiguous)[0]['match'],'initials');self.assertEqual(self.directory.for_item(ambiguous)[0]['authors'],['J. Smith'])
        self.assertEqual(self.directory.for_item(unrelated),[])
        self.directory.link(pid,ambiguous);self.assertEqual(self.directory.for_item(ambiguous)[0]['match'],'confirmed');self.directory.link(pid,ambiguous,False)
        self.lib.update(exact,{'deleted':True})
        self.assertNotIn(exact,{r['id'] for r in self.directory.get(pid)['papers']})
    def test_images_are_validated_local_and_attributed(self):
        pid=self.directory.save({'name':'Jane Smith','homepage':'https://example.edu/lab','personal_url':'https://example.edu/jane'})
        raw=io.BytesIO();Image.new('RGB',(20,30),'red').save(raw,format='PNG')
        self.directory.store_image(pid,'portrait',raw.getvalue(),'https://example.edu/jane-smith.jpg','https://example.edu/jane')
        photo=self.directory.image(pid,'portrait');self.assertEqual(photo['mime'],'image/jpeg');self.assertTrue(photo['data'].startswith(b'\xff\xd8'))
        self.assertEqual(self.directory.get(pid)['images'][0]['source_url'],'https://example.edu/jane-smith.jpg')
        with self.assertRaises(ValueError):self.directory.store_image(pid,'other',raw.getvalue())
        with self.assertRaises(Exception):self.directory.store_image(pid,'portrait',b'<svg onload="alert(1)"></svg>')
        # Listing and displaying saved images must not trigger any network request.
        with patch('metadata.fetch',side_effect=AssertionError('unexpected network')):
            self.directory.list();self.directory.get(pid);self.directory.image(pid,'portrait')
    def test_photo_identity_and_ssrf(self):
        parser=ImageCandidates('https://example.edu/jane-smith/')
        parser.feed('<img src="logo.png"><img alt="Other Person" src="other.jpg"><img alt="Jane Smith" src="jane.jpg"><meta property="og:image" content="lab.jpg">')
        matched=[p for p in parser.portraits if portrait_matches('Jane Smith',p)]
        self.assertEqual(len(matched),1);self.assertEqual(matched[0]['label'].strip(),'Jane Smith')
        self.assertFalse(portrait_matches('Smith',{'label':'Smith','url':'https://example.edu/Smith.jpg'}))
        pid=self.directory.save({'name':'Jane Smith','homepage':'http://127.0.0.1:8765'})
        result=self.directory.fetch_images(pid);self.assertEqual(result['saved'],[]);self.assertTrue(result['errors'])
        self.assertIn('gid=123',sheet_csv_url('https://docs.google.com/spreadsheets/d/abc/edit#gid=123'))
        with self.assertRaises(ValueError):sheet_csv_url('https://evil.example/spreadsheets/d/abc/edit')
        with self.assertRaises(ValueError):safe_url('javascript:alert(1)')
    def test_research_extraction_source_and_failure_preserves_existing(self):
        pid=self.directory.save({'name':'Jane Smith','homepage':'https://example.edu/lab','keywords':['manual']})
        page=b'<html><nav>robotics</nav><main>We study computer architecture and machine learning accelerators.</main><script>wireless</script></html>'
        with patch('metadata.fetch',return_value=(page,'text/html','https://example.edu/lab')):
            result=self.directory.fetch_research(pid)
        self.assertIn('コンピュータアーキテクチャ',result['terms'])
        self.assertIn('AIアクセラレータ',result['terms'])
        self.assertNotIn('ロボティクス',result['terms'])
        self.assertNotIn('通信・無線',result['terms'])
        self.assertEqual(self.directory.get(pid)['research'][0]['source_url'],'https://example.edu/lab')
        self.assertEqual(self.directory.get(pid)['keywords'],['manual'])
        with patch('metadata.fetch',side_effect=OSError('unavailable')):
            with self.assertRaises(ValueError): self.directory.fetch_research(pid)
        self.assertEqual(self.directory.get(pid)['research'][0]['terms'],result['terms'])
    def test_existing_manual_edits_survive_import(self):
        pid=self.directory.save({'name':'Jane Smith','university':'Example U','notes':'my note','aliases':['J. Smith']})
        self.directory.import_csv('f,Professor,個人的メモ\nExample U,Jane Smith,other note\n')
        self.assertEqual(self.directory.get(pid)['notes'],'my note')
        self.assertEqual(self.directory.get(pid)['aliases'],['J. Smith'])
