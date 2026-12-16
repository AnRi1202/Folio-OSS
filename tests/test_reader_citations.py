import io, unittest
from reportlab.pdfgen import canvas
import library, worker

class CitationPositionTest(unittest.TestCase):
    def test_citation_boxes_come_from_pdf_characters(self):
        b = io.BytesIO(); c = canvas.Canvas(b, pagesize=(400, 500))
        c.setFont('Times-Roman', 12); c.drawString(40, 400, 'A wide word followed by [8] and [10, 11].'); c.showPage(); c.save()
        doc = worker.document(b.getvalue()); page = doc[0]
        try:
            runs = worker.runs(page)
            cites = [v for run in runs for v in run['c']]
            self.assertEqual([v['labels'] for v in cites], ['8', '10, 11'])
            text = page.get_textpage()
            try:
                all_text = text.get_text_range()
                start = all_text.index('[8]')
                boxes = [text.get_charbox(i, loose=True) for i in range(start, start + 3)]
                expected = [min(v[0] for v in boxes), min(v[1] for v in boxes), max(v[2] for v in boxes), max(v[3] for v in boxes)]
                for a, b in zip(cites[0]['b'], expected): self.assertAlmostEqual(a, b, places=1)
            finally: text.close()
        finally: page.close(); doc.close()


def layer(draw, size=(600, 800)):
    b = io.BytesIO(); c = canvas.Canvas(b, pagesize=size); c.setFont('Times-Roman', 9); draw(c); c.showPage(); c.save()
    doc = worker.document(b.getvalue()); page = doc[0]
    try: return {**worker.geometry(page), 'runs': worker.runs(page)}
    finally: page.close(); doc.close()


class PrintedReferenceTest(unittest.TestCase):
    def test_two_columns_take_only_the_label_column(self):
        def draw(c):
            y = 700
            for label, lines in [('[1]', ['A. Alpha, "First title," in Proc. X, 2001.']),
                                 ('[2]', ['B. Beta, "A recon-', 'figurable second title," IEEE', 'Trans. Y, 2002.']),
                                 ('[3]', ['C. Gamma, Third title, 2003.'])]:
                c.drawString(40, y, label)
                for line in lines: c.drawString(58, y, line); y -= 11
            for k in range(8): c.drawString(320, 700 - 11 * k, f'Right column body text line {k} goes on')
        page = layer(draw)
        hit = library.printed_reference(page, '2')
        self.assertEqual(hit['text'], 'B. Beta, "A reconfigurable second title," IEEE Trans. Y, 2002.')
        self.assertEqual(library.printed_reference(page, '3')['text'], 'C. Gamma, Third title, 2003.')

    def test_label_column_drawn_after_the_entries_and_footer_left_out(self):
        # scanned IEEE papers: every entry first, then the label column; a page footer below the list
        def draw(c):
            entries = [(700, ['Xilinx, XC6200 Field Programmable', 'Gate Arrays, 1996.']), (676, ['B. Bray, Private communication, 1996.'])]
            for y, lines in entries:
                for k, line in enumerate(lines): c.drawString(80, y - 11 * k, line)
            c.drawString(56, 700, '[7]'); c.drawString(56, 676, '[8]')
            c.drawString(40, 120, 'Authorized licensed use limited to: Some University. Downloaded from IEEE Xplore.')
        page = layer(draw)
        self.assertEqual(library.printed_reference(page, '7')['text'], 'Xilinx, XC6200 Field Programmable Gate Arrays, 1996.')
        self.assertEqual(library.printed_reference(page, '8')['text'], 'B. Bray, Private communication, 1996.')

    def test_a_body_line_starting_with_a_citation_is_not_a_list(self):
        page = layer(lambda c: (c.drawString(40, 700, '[7] showed that the array is faster than a CPU.'), c.drawString(40, 689, 'The rest of the paragraph follows.')))
        self.assertIsNone(library.printed_reference(page, '7'))

    def test_same_entry(self):
        printed = 'A. DeHon, "DPGA-Coupled Microprocessors: Commodity ICs for the Early 21st Century," FCCM, 1994.'
        self.assertTrue(library.same_entry(printed, printed.replace('Coupled', 'Coupled­')))
        self.assertFalse(library.same_entry(' doi:10.1109/FPGA.1994.315596', printed))
        self.assertFalse(library.same_entry('schneier, Applied Cryptography, 1996', 'B. Bray, Private communication, November, 1996.'))
