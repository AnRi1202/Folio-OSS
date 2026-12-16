"""import-research.py: imozuru の sources/*.pdf を一度だけ取り込み、レポートでは書き込まない。合成PDFと一時ライブラリのみ。"""
import importlib.util, io, json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ['PDF_WORKBENCH_DATA'] = tempfile.mkdtemp(prefix='wb-research-')
import app
from reportlab.pdfgen import canvas
spec = importlib.util.spec_from_file_location('import_research', Path(__file__).resolve().parents[1] / 'import-research.py')
import_research = importlib.util.module_from_spec(spec); spec.loader.exec_module(import_research)


def paper(title):
    b = io.BytesIO(); c = canvas.Canvas(b, pagesize=(612, 792))
    c.setFont('Helvetica-Bold', 18); c.drawString(60, 720, title)
    c.setFont('Helvetica', 11); c.drawString(60, 690, 'A modulo scheduling heuristic for coarse-grained reconfigurable arrays.')
    c.showPage(); c.save(); return b.getvalue()


class ImportResearchTest(unittest.TestCase):
    def test_imports_once_with_source_note_and_report_writes_nothing(self):
        lib = app.library()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); src = root / 'cgra-mapping/sources'; src.mkdir(parents=True)
            (src / 'HiMap.pdf').write_bytes(paper('HiMap Fast and Scalable CGRA Mapping'))
            (src / 'HiMap.txt').write_text('text layer')
            (src / 'broken.pdf').write_bytes(b'not a pdf at all')
            (root / '.hidden/sources').mkdir(parents=True); (root / '.hidden/sources/x.pdf').write_bytes(paper('Hidden Topic Paper'))
            (src.parent / 'fetch-log.jsonl').write_text('\n'.join(json.dumps(e) for e in [
                {'url': 'https://example.org/old.pdf', 'name': 'HiMap', 'status': 'FAIL'},
                {'url': 'https://example.org/himap.pdf', 'name': 'HiMap', 'status': 'OK', 'file': 'HiMap.txt'}]) + '\nnot json\n')
            before = len(lib.q('select id from items'))
            state, out = {}, []
            counts = import_research.run([root], lib, state, apply=False, log=out.append)
            self.assertEqual((counts['new'], len(lib.q('select id from items'))), (2, before))  # report only
            self.assertEqual(state, {'files': {}})
            counts = import_research.run([root], lib, state, apply=True, log=out.append)
            self.assertEqual(counts, {'new': 1, 'known': 0, 'error': 1})
            item = lib.item(state['files'][str(src / 'HiMap.pdf')]['item_id'])
            self.assertEqual(item['url'], 'https://example.org/himap.pdf')
            self.assertIn('imozuru「cgra-mapping」', item['note'])
            self.assertIn('error', state['files'][str(src / 'broken.pdf')])
            # Second pass reads nothing; a deleted item is not brought back.
            lib.db.execute('update items set deleted=1 where id=?', (item['id'],)); lib.db.commit()
            self.assertEqual(import_research.run([root], lib, state, apply=True, log=out.append), {'new': 0, 'known': 0, 'error': 0})
            # The same bytes under another topic (or a topic dir given as root) map to the existing item.
            lib.db.execute('update items set deleted=0 where id=?', (item['id'],)); lib.db.commit()
            other = root / 'other/sources'; other.mkdir(parents=True); (other / 'copy.pdf').write_bytes((src / 'HiMap.pdf').read_bytes())
            self.assertEqual(import_research.run([root / 'other'], lib, state, apply=True, log=out.append), {'new': 0, 'known': 1, 'error': 0})
            self.assertEqual(state['files'][str(other / 'copy.pdf')]['item_id'], item['id'])

    def test_logged_doi_deduplicates_publisher_pdf_without_printed_doi(self):
        lib = app.library()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); src = root / 'ieee/sources'; src.mkdir(parents=True)
            known, _ = lib.create({'title': 'Known IEEE Paper', 'doi': '10.1109/TEST.2017.123'})
            (src / 'A.pdf').write_bytes(paper('Institutional Copy Of A Known IEEE Paper'))
            (src / 'B.pdf').write_bytes(paper('A Different Paper Fetched By DOI URL'))
            (root / 'ieee/fetch-log.jsonl').write_text('\n'.join(json.dumps(e) for e in [
                {'url': 'https://ieeexplore.ieee.org/document/123/', 'name': 'A', 'status': 'OK', 'file': 'A.txt', 'doi': '10.1109/TEST.2017.123'},
                {'url': 'https://doi.org/10.1145/9999.8888', 'name': 'B', 'status': 'OK', 'file': 'B.txt'},
                {'url': 'https://example.org/x', 'name': 'C', 'status': 'OK', 'doi': 'not a doi'}]) + '\n')
            self.assertEqual(import_research.fetched(root / 'ieee')['C']['doi'], '')
            state = {}
            self.assertEqual(import_research.run([root], lib, state, apply=True, log=lambda s: None), {'new': 1, 'known': 1, 'error': 0})
            self.assertEqual(state['files'][str(src / 'A.pdf')]['item_id'], known)
            self.assertEqual(lib.item(state['files'][str(src / 'B.pdf')]['item_id'])['doi'], '10.1145/9999.8888')


if __name__ == '__main__': unittest.main()
