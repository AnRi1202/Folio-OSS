"""Auto-detection at import time: rule-based filing must be additive, idempotent, and offline."""
import tempfile
import unittest
from classifier import assign, classify, ROOT
from library import Library


def labels_of(lib, item_id):
    rows = lib.q('''select c.id, c.name, c.parent_id from collection_items ci join collections c on c.id=ci.collection_id
        where ci.item_id=?''', (item_id,))
    by_id = {r['id']: r for r in lib.q('select id,name,parent_id from collections')}
    out = []
    for r in rows:
        parts = []; cid = r['id']
        while cid is not None:
            parts.insert(0, by_id[cid]['name']); cid = by_id[cid]['parent_id']
        out.append(' / '.join(parts))
    return sorted(out)


class AutoClassifyTest(unittest.TestCase):
    def test_assign_files_fields_and_kind_tag(self):
        with tempfile.TemporaryDirectory() as temp:
            lib = Library(temp)
            try:
                item, _ = lib.create({'title': 'A mixed-precision CGRA with floating point units',
                                      'type': 'conference', 'doi': '10.5555/x'})
                labels = assign(lib, lib.item(item), ['hardware/fp/mixed_precision/paper.pdf'])
                self.assertIn('分野から探す / 計算機・アーキテクチャ / CGRA', labels)
                self.assertIn('分野から探す / 数値演算 / 混合精度・可変精度', labels)
                self.assertEqual(labels_of(lib, item), sorted(labels))  # an ordinary paper gets no 種類 tag
                self.assertEqual(lib.item(item)['tags'], [])
                # Idempotent and additive: rerun keeps membership, tags, and pre-existing collections intact.
                keep = lib.add_collection('手動'); lib.file_into(keep, [item])
                before = sorted(set(labels_of(lib, item)))
                assign(lib, lib.item(item), ['hardware/fp/mixed_precision/paper.pdf'])
                self.assertEqual(labels_of(lib, item), before)
                self.assertIn('手動', labels_of(lib, item))
                # 種類 is one tag per item: a later different guess does not add a second one.
                slides, _ = lib.create({'title': 'Computer Architecture Lecture 18b: Prefetching'})
                self.assertIn('講義', assign(lib, lib.item(slides)))
                assign(lib, lib.item(slides), ['hardware/figures/x.pdf'])
                self.assertEqual(lib.item(slides)['tags'], ['講義'])
            finally: lib.db.close()

    def test_unmatched_goes_to_other(self):
        with tempfile.TemporaryDirectory() as temp:
            lib = Library(temp)
            try:
                item, _ = lib.create({'title': '完全な無関係資料'})
                labels = assign(lib, lib.item(item))
                self.assertIn('分野から探す / その他', labels)
                # Filing it into a real 分野 (here by a later rule match) moves it out of その他.
                lib.update(item, {'title': 'Chip placement with diffusion models'})
                assign(lib, lib.item(item))
                labels = labels_of(lib, item)
                self.assertIn('分野から探す / コンパイラ・設計ツール / 配置配線・物理設計', labels)
                self.assertNotIn('分野から探す / その他', labels)
            finally: lib.db.close()

    def test_fallbacks_only_without_a_field(self):
        # Venue first, then project folder; never on top of a rule match or an existing 分野.
        venue, _ = classify({'title': 'Interstellar', 'venue': 'Architectural Support for Programming Languages'}, ['hardware/sensor_projects/'])
        self.assertEqual(venue, [('計算機・アーキテクチャ', '並列処理・システム')])
        folder, _ = classify({'title': 'Sample notes'}, ['hardware/sensor_projects/'])
        self.assertEqual(folder, [('システム', '電池不要SoC・センサネットワーク')])
        self.assertEqual(classify({'title': 'Sample notes'}, ['hardware/sensor_projects/'], has_field=True)[0], [])
        self.assertEqual(classify({'title': 'Ten Lessons That Shaped TPUv4i'}, [])[0], [('その他',)])

    def test_noc_titles_fall_in_memory_interconnect(self):
        # NoC の講義・解説は表題に "NoC"・「ネットワークオンチップ」・"Networks on chips" と書かれることが多く、英語の綴りが複数形でも拾う。
        for title in ('Network-on-Chip topology and routing', 'Networks on chips: a new SoC paradigm',
                      '知識の森 4章「IP 間接続」', '計算機アーキテクチャ特論 第6回 NoC', 'ネットワークオンチップの基礎'):
            self.assertEqual(classify({'title': title}, [])[0], [('計算機・アーキテクチャ', 'メモリ・インターコネクト')], title)

    def test_app_auto_classify_never_raises(self):
        import app
        with tempfile.TemporaryDirectory() as temp:
            lib = Library(temp)
            try:
                item, _ = lib.create({'title': 'RFID tag antenna design'})
                self.assertEqual(app.auto_classify(lib, item + 999), [])  # 存在しない id でも例外にしない
                labels = app.auto_classify(lib, item, ['rfid.pdf'])
                self.assertTrue(any('RFID' in l for l in labels))
            finally: lib.db.close()


if __name__ == '__main__': unittest.main()
