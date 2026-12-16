"""Organization must be additive, repeatable, and leave originals and tags intact."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from library import Library
spec = importlib.util.spec_from_file_location('organize', Path(__file__).resolve().parents[1]/'organize-library.py')
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)


class OrganizationTest(unittest.TestCase):
    def test_preserve_and_repeat(self):
        with tempfile.TemporaryDirectory() as temp:
            lib = Library(temp)
            try:
                mine = lib.add_collection('CGRA')  # the user's own shelf stays where it is and is not evidence
                item, _ = lib.create({'title': 'Mixed precision CGRA design', 'tags': ['important']})
                lib.file_into(mine, [item])
                before = lib.db.total_changes
                report = module.organize(lib)
                self.assertEqual(before, lib.db.total_changes)
                self.assertEqual(report['items'], 1)
                module.organize(lib, apply=True)
                snapshot = lib.q('select * from collection_items order by collection_id,item_id')
                module.organize(lib, apply=True)
                self.assertEqual(lib.q('select * from collection_items order by collection_id,item_id'), snapshot)
                self.assertEqual(lib.item(item)['tags'], ['important'])
                self.assertIsNone(lib.q('select parent_id from collections where id=?', (mine,))[0]['parent_id'])
                # Parent browsing must include children, without duplicating shared memberships.
                cid = lib.q('select id from collections where name=? and parent_id is null', (module.ROOT,))[0]['id']
                self.assertEqual([i['id'] for i in lib.items(collection=cid)], [item])
                self.assertEqual(next(c['count'] for c in lib.collections() if c['id'] == cid), 1)
                self.assertEqual(len(lib.q('select * from items')), 1)
            finally: lib.db.close()

    def test_legacy_review_bucket(self):
        with tempfile.TemporaryDirectory() as temp:
            lib = Library(temp)
            try:
                item, _ = lib.create({'title': 'An Asymmetry-Aware Work-Stealing Runtime'})
                root = lib.add_collection(module.ROOT)
                legacy = lib.add_collection(module.LEGACY_OTHER, root); lib.file_into(legacy, [item])
                module.organize(lib, apply=True)
                self.assertFalse(lib.q('select 1 from collections where id=?', (legacy,)))
                labels = [r['name'] for r in lib.q('select c.name from collection_items ci join collections c on c.id=ci.collection_id where ci.item_id=?', (item,))]
                self.assertEqual(labels, ['並列処理・システム'])
            finally: lib.db.close()

    def test_figures_and_no_reading_status_inference(self):
        fields, kind = module.classify({'title':'reference_bgr', 'type':'article'}, ['hardware/sensor_projects/presentation/figures/reference_bgr.pdf'])
        self.assertEqual(kind, '図版')
        self.assertIn(('アナログ・電源回路','基準電圧・電流'), fields)
        self.assertIn(kind, module.KIND_TAGS)
