"""
A paged report preview must carry the totals of the whole report.

The preview sends one page of rows, so a client that adds up what it received
shows a page total labelled "Total", which then disagrees with the PDF.
"""
from decimal import Decimal

from django.test import SimpleTestCase

from report_engine.renderer import BaseSectionReport
from report_engine.sections import (
    FMT_MONEY, FMT_PERCENT, column, group_row, subtotal_row, table_section,
)

COLUMNS = [column('name', 'Name'), column('amount', 'Amount', FMT_MONEY),
           column('rate', 'Rate', FMT_PERCENT)]


def make_report(rows, grouped=False, totals=None):
    class Report(BaseSectionReport):
        REPORT_NAME = 'Totals'

        def _make_context(self, request):
            return None

        def build(self, params):
            return {'company': None, 'sections': [table_section(
                'Detail', COLUMNS, rows, grouped=grouped,
                totals={'amount': 'sum', 'rate': 91.5} if totals is None else totals)]}

    return Report(None)


class PreviewTotalsTests(SimpleTestCase):

    def detail(self, report, **params):
        return report.preview(params)['sections'][0]

    def test_every_page_carries_the_total_of_all_rows(self):
        rows = [{'name': str(n), 'amount': Decimal('10.25')} for n in range(7)]
        for page, size in ((1, 3), (2, 3), (3, 1)):
            detail = self.detail(make_report(rows), page=page, page_size=3)
            self.assertEqual(len(detail['rows']), size)
            self.assertEqual(detail['resolved_totals'],
                             {'amount': Decimal('71.75'), 'rate': 91.5})

    def test_blank_and_text_numbers(self):
        rows = [{'amount': None}, {'amount': ''}, {}, {'amount': '2.50'}, {'amount': 1}]
        detail = self.detail(make_report(rows), page=1, page_size=1)
        self.assertEqual(detail['resolved_totals']['amount'], Decimal('3.50'))

    def test_subtotal_rows_are_not_counted_twice(self):
        rows = []
        for name in ('A', 'B'):
            rows += [group_row(name), {'name': name, 'amount': 5}, {'name': name, 'amount': 6},
                     subtotal_row(name, {'amount': 11})]
        detail = self.detail(make_report(rows, grouped=True), page=1, page_size=4)
        self.assertEqual(len(detail['rows']), 4)
        self.assertEqual(detail['resolved_totals']['amount'], Decimal('22'))

    def test_the_spec_is_still_sent_and_the_unpaged_payload_is_unchanged(self):
        report = make_report([{'name': 'A', 'amount': 5}])
        self.assertEqual(self.detail(report, page=1)['totals'], {'amount': 'sum', 'rate': 91.5})
        self.assertNotIn('resolved_totals', self.detail(report))

    def test_a_report_without_totals(self):
        detail = self.detail(make_report([], totals={}), page=1)
        self.assertEqual(detail['resolved_totals'], {})
