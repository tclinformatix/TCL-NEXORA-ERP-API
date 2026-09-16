from decimal import Decimal
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from requisition_management.requisition_summary.models import DailyRequisitionSummaryHeader, DailyRequisitionSummaryLineItem
from requisition_management.requisition_summary.utils.daily_requisition_summary_line_item_utils import (
    DailyRequisitionSummaryLineItemUtils,
)
from snapshot.models import LocationModelSnapshot

from .base import SHEET_DATE, SummaryFixture


class BulkDeleteFixture(SummaryFixture):

    def utils(self, ids, companies=None, locations=None):
        utils = object.__new__(DailyRequisitionSummaryLineItemUtils)
        utils.request = SimpleNamespace(data={"ids": ids}, query_params={}, user=SimpleNamespace(username="EMP-SUM-1", id=1))
        utils.audit_logger = SimpleNamespace(log_action=lambda **kwargs: self.logged.append(kwargs))
        utils.user_companies = [self.company] if companies is None else companies
        utils.user_locations = [self.location] if locations is None else locations
        return utils

    def setUp(self):
        super().setUp()
        self.logged = []
        self.a1 = self.stage(self.project_a, self.make_line(self.project_a, self.cement, "10", "500"))
        self.a2 = self.stage(self.project_a, self.make_line(self.project_a, self.diesel, "20", "110"), paid="200")
        self.b1 = self.stage(self.project_b, self.make_line(self.project_b, self.cement, "4", "500"))
        DailyRequisitionSummaryHeader.objects.update(summarized_at=None)


class BulkDeleteTests(BulkDeleteFixture):

    def test_deletes_selection_and_rerolls_each_sheet_once(self):
        header_b = DailyRequisitionSummaryHeader.objects.get(project=self.project_b, date=SHEET_DATE)
        result = self.utils([self.a1.pk, str(self.b1.pk), self.a1.pk]).bulk_delete_line_items()

        self.assertEqual(result, {"deleted_ids": sorted([self.a1.pk, self.b1.pk]), "deleted": 2, "headers_updated": 1, "headers_removed": 1})
        self.assertEqual(list(DailyRequisitionSummaryLineItem.objects.values_list("pk", flat=True)), [self.a2.pk])
        header_a = DailyRequisitionSummaryHeader.objects.get(project=self.project_a, date=SHEET_DATE)
        # Beta's only line went, so its top-sheet row goes too instead of lingering blank.
        self.assertFalse(DailyRequisitionSummaryHeader.objects.filter(pk=header_b.pk).exists())
        self.assertEqual((header_a.total_requisition_amount, header_a.alread_paid_amount, header_a.total_requisition_due_amount),
                         (Decimal("2200"), Decimal("200"), Decimal("2000")))
        self.assertIsNotNone(header_a.lines_updated_at)  # summary marked out of date
        self.assertEqual(len(self.logged), 3)  # two lines + the emptied header
        self.assertTrue(all(entry["action"] == "DELETE" for entry in self.logged))

    def test_any_missing_id_deletes_nothing(self):
        with self.assertRaisesMessage(ValidationError, "999999"):
            self.utils([self.a1.pk, 999999]).bulk_delete_line_items()
        self.assertEqual(DailyRequisitionSummaryLineItem.objects.count(), 3)

    def test_other_company_or_location_is_refused_whole(self):
        other = self.stage(self.project_other, self.make_line(self.project_other, self.cement, "1", "500"))
        with self.assertRaisesMessage(ValidationError, str(other.pk)):
            self.utils([self.a1.pk, other.pk]).bulk_delete_line_items()
        elsewhere = LocationModelSnapshot.objects.create(reference_id="L2", location_name="Sylhet")
        with self.assertRaisesMessage(ValidationError, "do not have access"):
            self.utils([self.a1.pk], locations=[elsewhere]).bulk_delete_line_items()
        self.assertEqual(DailyRequisitionSummaryLineItem.objects.count(), 4)

    def test_rejects_empty_malformed_and_oversized_requests(self):
        for ids, message in (([], "at least one"), (None, "at least one"), (["x"], "whole numbers"),
                             (list(range(1, 502)), "at most 500")):
            with self.subTest(ids=ids), self.assertRaisesMessage(ValidationError, message):
                self.utils(ids).bulk_delete_line_items()

    def test_query_count_does_not_grow_with_selection(self):
        def count(ids):
            with CaptureQueriesContext(connection) as ctx:
                self.utils(ids).bulk_delete_line_items()
            return len(ctx.captured_queries)

        # Same sheets touched, more lines: cost grows with sheets, never with lines.
        extra = [self.stage(self.project_a, self.make_line(self.project_a, self.cement, "1", "5")).pk for _ in range(6)]
        few = count(extra[:2])
        many = count(extra[2:] + [self.a1.pk])
        self.assertEqual(few, many)


class EmptyTopSheetRowTests(BulkDeleteFixture):
    """A project whose line items are all gone must not stay on the top sheet as a blank row."""

    def test_single_delete_of_last_line_removes_the_row(self):
        from django.utils import timezone
        header_b = DailyRequisitionSummaryHeader.objects.get(project=self.project_b, date=SHEET_DATE)
        DailyRequisitionSummaryHeader.objects.filter(pk=header_b.pk).update(
            is_summarized=True, particulars="BOQ Item: 4 bag cement (2,000)", summarized_at=timezone.now())
        self.utils([]).delete_line_item(self.b1.pk)
        self.assertFalse(DailyRequisitionSummaryHeader.objects.filter(pk=header_b.pk).exists())
        # Alpha still has lines, so deleting one of them only re-rolls its totals.
        self.utils([]).delete_line_item(self.a1.pk)
        self.assertTrue(DailyRequisitionSummaryHeader.objects.filter(project=self.project_a, date=SHEET_DATE).exists())

    def test_rows_left_empty_before_the_fix_stay_off_every_read(self):
        from requisition_management.requisition_summary.utils.summarizer_analytics import SummarizerAnalytics
        from .test_staging_and_analytics import header_utils
        DailyRequisitionSummaryHeader.objects.update(is_summarized=True, particulars="old summary")
        DailyRequisitionSummaryLineItem.objects.filter(pk=self.b1.pk).delete()  # orphan, as older code left it

        listed = header_utils(params={"company_id": str(self.company.pk), "date": SHEET_DATE.isoformat()}, companies=[self.company])
        listed.user_locations = [self.location]
        names = [row["project_name"] if "project_name" in row else row.get("project") for row in listed.list_headers()["results"]]
        self.assertEqual(len(names), 1)
        analytics = SummarizerAnalytics(self.company.pk, [self.location]).build(SHEET_DATE.isoformat())
        self.assertEqual(analytics["kpi"]["projects"], 1)
        self.assertEqual(DailyRequisitionSummaryHeader.objects.with_line_items().count(), 1)
