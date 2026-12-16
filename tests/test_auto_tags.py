"""auto-tags.py suggest() against a temp library with a stubbed AI gateway."""
import importlib.util, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ['PDF_WORKBENCH_DATA'] = tempfile.mkdtemp(prefix='wb-tags-')
import app
spec = importlib.util.spec_from_file_location('auto_tags', Path(__file__).resolve().parents[1] / 'auto-tags.py')
auto_tags = importlib.util.module_from_spec(spec); spec.loader.exec_module(auto_tags)


class AutoTagsTest(unittest.TestCase):
    def test_suggest_skips_tagged_and_empty(self):
        lib = app.library()
        a, _ = lib.create({'title': 'CGRA Mapping for Low Power SoCs', 'abstract': 'A heuristic mapper.'})
        b, _ = lib.create({'title': 'No Reply Paper'})
        c, _ = lib.create({'title': 'Already Tagged Paper'})
        lib.update(c, {'tags': ['既存']})
        def fake(msgs, n=800):
            return '{"tags": ["CGRA", "マッピング", "低電力", "余分"]}' if 'CGRA Mapping' in msgs[0]['content'] else '{"tags": []}'
        with patch('ai.config', lambda: {'enabled': True}), patch('ai.complete', fake):
            plan = auto_tags.suggest(lib)
        self.assertEqual([s['id'] for s in plan], [a])
        self.assertEqual(plan[0]['tags'], ['CGRA', 'マッピング', '低電力'])
        with patch('ai.config', lambda: {'enabled': True}), patch('ai.complete', lambda msgs, n=800: '{"tags": ["追記"]}'):
            ids = {s['id'] for s in auto_tags.suggest(lib, all_items=True)}
        self.assertEqual(ids, {a, b, c})


if __name__ == '__main__': unittest.main()
