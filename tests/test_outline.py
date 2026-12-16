import unittest
from app import infer_outline


class OutlineTest(unittest.TestCase):
    def test_numbered_and_named_headings(self):
        entries = infer_outline(['Abstract\nI. INTRODUCTION\nordinary prose.', '2.1 Circuit Design\nReferences'])
        self.assertEqual([(x['title'], x['page'], x['level']) for x in entries],
                         [('Abstract', 0, 0), ('I. INTRODUCTION', 0, 0), ('2.1 Circuit Design', 1, 1), ('References', 1, 0)])
