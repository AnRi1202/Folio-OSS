import base64, io, json, os, subprocess, sys, threading, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
from ocr_support import require_ocr, OCRUnavailable
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.request import Request, urlopen
from urllib.error import HTTPError

def fixture():
    b=io.BytesIO();c=canvas.Canvas(b,pagesize=(400,500))
    for s in ['Alpha secret 123','Beta results']: c.drawString(40,400,s);c.showPage()
    c.save();return base64.b64encode(b.getvalue()).decode()
def decode(v): return PdfReader(io.BytesIO(base64.b64decode(v['pdf'])))
class WorkbenchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.pdf=fixture()
    def request(self,path,body=None,headers=None,method='POST'):
        raw=json.dumps(body or {}).encode()
        handler=object.__new__(app.Handler)
        handler.server=type('Server',(),{'server_port':8765})()
        handler.path=path
        handler.headers={'Host':'127.0.0.1:8765','Content-Length':str(len(raw)),**(headers or {})}
        handler.rfile=io.BytesIO(raw)
        response={}
        handler.send=lambda code,data,kind='application/json':response.update(code=code,data=data,kind=kind)
        (handler.do_POST if method=='POST' else handler.do_GET)()
        return response
    def api(self,body,path='/api/pdf',headers=None):
        r=self.request(path,body,headers or {'X-Session-Token':app.TOKEN,'Content-Type':'application/json'})
        if r['code']!=200:raise HTTPError(path,r['code'],str(r['data']),{},None)
        return r['data']
    def test_page_operations(self):
        self.assertEqual(self.api({'op':'info','pdf':self.pdf})['pages'],2)
        selected=decode(self.api({'op':'select','pdf':self.pdf,'pages':[1,0,1]}))
        self.assertEqual(len(selected.pages),3);self.assertIn('Beta',selected.pages[0].extract_text())
        merged=decode(self.api({'op':'merge','pdf':self.pdf,'extra':[self.pdf]}));self.assertEqual(len(merged.pages),4)
        rotated=decode(self.api({'op':'rotate','pdf':self.pdf,'page':0}));self.assertEqual(rotated.pages[0].rotation,90)
    def test_annotations_render_and_text(self):
        note=self.api({'op':'note','pdf':self.pdf,'page':0,'rect':[.1,.3,0,0],'text':'日本語 Test'})
        self.assertIn('日本語',decode(note).pages[0].extract_text())
        mark=self.api({'op':'highlight','pdf':note['pdf'],'page':0,'rect':[.1,.1,.4,.1]})
        self.assertTrue(base64.b64decode(self.api({'op':'render','pdf':mark['pdf']})['image']).startswith(b'\x89PNG'))
        self.assertIn('[Page 2]',self.api({'op':'text','pdf':self.pdf})['text'])
        rotated=self.api({'op':'rotate','pdf':self.pdf})
        added=self.api({'op':'note','pdf':rotated['pdf'],'rect':[.1,.1,0,0],'text':'rotated'})
        self.assertEqual(decode(added).pages[0].rotation,0)
    def test_flatten_removes_text(self):
        v=self.api({'op':'flatten','pdf':self.pdf});r=decode(v)
        self.assertEqual(len(r.pages),2);self.assertEqual(r.pages[0].extract_text(),'')
        self.assertNotIn(b'secret',base64.b64decode(v['pdf']))
    def test_ocr(self):
        try:
            require_ocr()
        except OCRUnavailable as e:
            self.skipTest(str(e))
        self.assertIn('Alpha',self.api({'op':'ocr','pdf':self.pdf})['text'])

    def test_ocr_dependency_errors(self):
        from unittest.mock import patch
        with patch('ocr_support.shutil.which', return_value=None):
            with self.assertRaisesRegex(OCRUnavailable, 'sudo apt install'):
                require_ocr()
        with patch('ocr_support.shutil.which', return_value='/test/tesseract'):
            with patch('ocr_support.subprocess.run', return_value=subprocess.CompletedProcess([], 0, 'List of available languages (1):\neng\n')):
                with self.assertRaisesRegex(OCRUnavailable, 'jpn'):
                    require_ocr()
            with patch('ocr_support.subprocess.run', side_effect=subprocess.CalledProcessError(1, 'tesseract')):
                with self.assertRaises(subprocess.CalledProcessError):
                    require_ocr()
    def test_rejects_bad_inputs(self):
        for body in [{'op':'select','pdf':self.pdf,'pages':[-1]},{'op':'info','pdf':'invalid'},{'op':'highlight','pdf':self.pdf,'rect':[0,0,9,1]},{'op':'info','pdf':base64.b64encode(b'not a pdf').decode()}]:
            with self.assertRaises(HTTPError) as e:self.api(body)
            self.assertEqual(e.exception.code,400)
    def test_security(self):
        for h in [{'X-Session-Token':'bad'},{'X-Session-Token':app.TOKEN,'Origin':'https://evil.example'},{'X-Session-Token':app.TOKEN,'Host':'evil.example'}]:
            with self.assertRaises(HTTPError) as e:self.api({'op':'info','pdf':self.pdf},headers=h)
            self.assertEqual(e.exception.code,403)
        self.assertEqual(self.request('/../app.py',method='GET')['code'],404)
        self.assertEqual(self.request('/',method='GET')['code'],200)
if __name__=='__main__':unittest.main(verbosity=2)
