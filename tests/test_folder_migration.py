"""Folder migration must preserve annotated variants and every source location."""
import hashlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.annotations import Text
import app
from library import Library

spec = importlib.util.spec_from_file_location('folder_migration', Path(__file__).resolve().parents[1] / 'migrate-folders.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class FolderMigrationTest(unittest.TestCase):
    def test_variants_annotations_hierarchy_and_rerun(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'hardware'
            (root / 'sensor_projects' / 'BGR').mkdir(parents=True)
            (root / 'PROCESSOR').mkdir()
            writer = PdfWriter()
            writer.add_blank_page(612, 792)
            out = io.BytesIO(); writer.write(out); plain = out.getvalue()
            writer.add_annotation(0, Text(rect=(10, 10, 40, 40), text='Adobe memo 日本語'))
            out = io.BytesIO(); writer.write(out); annotated = out.getvalue()
            (root / 'sensor_projects' / 'BGR' / 'memo.PDF').write_bytes(annotated)
            (root / 'PROCESSOR' / 'copy.pdf').write_bytes(annotated)
            (root / 'PROCESSOR' / 'plain.pdf').write_bytes(plain)
            lib = Library(Path(tmp) / 'library')
            analysis = {'pages': [{}], 'texts': [''], 'doi': '10.1234/same'}
            with patch.object(app, 'process', return_value=analysis):
                rows = migration.inventory(root)
                results = migration.migrate(root, rows, lib)
                self.assertTrue(all(r.get('verified') for r in results), results)
                self.assertEqual(len(lib.items()), 2)
                self.assertEqual(sum(r['comments'] for r in rows), 2)
                hashes = {hashlib.sha256((lib.files / i['file']).read_bytes()).hexdigest() for i in lib.items()}
                self.assertEqual(hashes, {hashlib.sha256(x).hexdigest() for x in (plain, annotated)})
                def labels(item_id):
                    by_id = {r['id']: r for r in lib.q('select id,name,parent_id from collections')}
                    out = []
                    for r in lib.q('select collection_id from collection_items where item_id=?', (item_id,)):
                        parts = []; cid = r['collection_id']
                        while cid is not None:
                            parts.insert(0, by_id[cid]['name']); cid = by_id[cid]['parent_id']
                        out.append('/'.join(parts))
                    return out
                all_labels = [l for i in lib.items() for l in labels(i['id'])]
                # Original folder memberships (3) are kept, and auto-detection adds browse-root entries.
                self.assertIn('hardware/sensor_projects/BGR', all_labels)
                self.assertIn('hardware/PROCESSOR', all_labels)
                self.assertTrue(any(l.startswith('分野から探す/アナログ・電源回路/基準電圧・電流') for l in all_labels))
                self.assertTrue(any(l.startswith('分野から探す/計算機・アーキテクチャ/CPU・GPU') for l in all_labels))  # PROCESSOR/plain.pdf
                before_rows = lib.q('select * from collection_items order by collection_id,item_id')
                repeated = migration.migrate(root, rows, lib)
                self.assertEqual(lib.q('select * from collection_items order by collection_id,item_id'), before_rows)
                self.assertTrue(all(r.get('verified') and not r['created'] for r in repeated))
                self.assertEqual(len(lib.items()), 2)
                self.assertEqual((root / 'sensor_projects' / 'BGR' / 'memo.PDF').read_bytes(), annotated)
            lib.db.close()


if __name__ == '__main__': unittest.main()
