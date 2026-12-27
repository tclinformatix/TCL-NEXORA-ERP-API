"""Line-chart labels and section titles in the report PDFs."""
from io import BytesIO
from unittest import mock

from django.test import SimpleTestCase
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import SimpleDocTemplate, Spacer, Table

from report_engine.charts import _label_positions, build_line
from report_engine.pdf_export_utils import SectionReportPDFExportUtil
from report_engine.sections import (
    FMT_MONEY, breakdown_section, chart, column, note_section, table_section,
)


def axis_labels(count):
    rows = [{'period': f'P{n}', 'net': 100 + n} for n in range(count)]
    drawing = build_line(rows, 'period', 'net')
    axis = drawing.contents[0].xValueAxis
    axis.setPosition(0, 0, 300)
    axis.configure(drawing.contents[0].data)
    return [axis.labelTextFormat(value) for value in axis._tickValues]


class LineChartLabelTests(SimpleTestCase):

    def test_no_period_is_labelled_twice(self):
        for count in (2, 3, 6, 7, 13, 60):
            with self.subTest(count=count):
                labels = axis_labels(count)
                self.assertEqual(len(labels), len(set(labels)), labels)
                self.assertEqual(len(labels), min(count, 6))
                self.assertEqual((labels[0], labels[-1]), ('P0', f'P{count - 1}'))

    def test_positions_are_whole_and_in_order(self):
        self.assertEqual(_label_positions(3), [0, 1, 2])
        self.assertEqual(_label_positions(11), [0, 2, 4, 6, 8, 10])


class SectionTitleTests(SimpleTestCase):
    """A section title never sits alone at the foot of a page."""

    COLUMNS = [column('name', 'Name'), column('amount', 'Amount', FMT_MONEY)]

    def pages(self, lead, make_section):
        """The kinds of flowable drawn on each page, after ``lead`` points of space."""
        util = SectionReportPDFExportUtil(None, 'Company', 'Report')
        title = util._build_section_header_table('x')
        with mock.patch.object(util, '_build_section_header_table') as header:
            header.side_effect = lambda text: _Titled(title._cellvalues, title._colWidths, text)
            flow = util._section_element(make_section)
        drawn = []

        class Doc(SimpleDocTemplate):
            def afterFlowable(self, flowable):
                drawn.append((self.page, isinstance(flowable, _Titled)))

        doc = Doc(BytesIO(), pagesize=landscape(A4), topMargin=36, bottomMargin=36)
        doc.build([Spacer(1, lead), *flow])
        return drawn

    def assertTitleKept(self, make_section):
        for lead in range(0, 510, 10):
            drawn = self.pages(lead, make_section)
            at = next((i for i, (_page, title) in enumerate(drawn) if title), None)
            if at is None:      # drawn whole, inside a KeepTogether
                continue
            # What follows is the spacer, then the body (its first part when it splits).
            self.assertEqual(drawn[at][0], drawn[at + 2][0], f'title stranded at {lead}')

    def test_detail_table(self):
        rows = [{'name': f'N{n}', 'amount': n} for n in range(30)]
        self.assertTitleKept(table_section('Detail', self.COLUMNS, rows))

    def test_long_breakdown_with_a_chart(self):
        rows = [{'name': f'N{n}', 'amount': n + 1} for n in range(30)]
        self.assertTitleKept(breakdown_section(
            'Breakdown', rows, self.COLUMNS, chart=chart('bar', 'name', 'amount')))

    def test_note(self):
        self.assertTitleKept(note_section('word ' * 400, header='Notes'))


class _Titled(Table):
    def __init__(self, cells, widths, text):
        super().__init__(cells, colWidths=widths)
