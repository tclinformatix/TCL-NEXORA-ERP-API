from decimal import Decimal
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError as DRFValidationError

from requisition_management.requisition_summary.models import (
    DailyRequisitionSummaryHeader, DailyRequisitionSummaryLineItem, RequisitionSummaryHeader, SummaryStatus,
)
from requisition_management.requisition_summary.serializer.daily_requisition_summary_header_serializer import (
    DailyRequisitionSummaryHeaderListSerializer,
)
from requisition_management.requisition_summary.serializer.daily_requisition_summary_line_item_serializer import (
    AddMultipleLineItemsToTodaySummarySerializer,
    DailyRequisitionSummaryLineItemListSerializer,
    DailyRequisitionSummaryLineItemUpdateSerializer,
    staged_amount,
)
from requisition_management.requisition_summary.tasks.summary_task import (
    SUMMARIZE_PROGRESS_KEY, SUMMARIZING_CACHE_KEY,
)
from requisition_management.requisition_summary.utils.daily_requisition_summary_header_utils import (
    DailyRequisitionSummaryHeaderUtils,
)
from requisition_management.requisition_summary.utils.daily_requisition_summary_line_item_utils import (
    DailyRequisitionSummaryLineItemUtils,
)
from requisition_management.requisition_summary.utils.summarizer_analytics import SummarizerAnalytics

from .base import SHEET_DATE, SummaryFixture


class StagedQuantityTests(SummaryFixture):

    def setUp(self):
        super().setUp()
        self.line = self.make_line(self.project_a, self.cement, "1000", "520")
        self.item = self.stage(self.project_a, self.line)

    def update(self, **data):
        serializer = DailyRequisitionSummaryLineItemUpdateSerializer(self.item, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    def test_staging_less_scales_amount_and_due(self):
        updated = self.update(staged_quantity="800", paid="16000")
        self.assertEqual(updated.staged_quantity, Decimal("800"))
        self.assertEqual(updated.amount, Decimal("416000"))
        self.assertEqual(updated.due, Decimal("400000"))

    def test_staged_quantity_bounds(self):
        with self.assertRaises(DRFValidationError):
            self.update(staged_quantity="0")
        with self.assertRaises(DRFValidationError):
            self.update(staged_quantity="1000.001")

    def test_paid_cannot_exceed_staged_amount(self):
        with self.assertRaises(DRFValidationError):
            self.update(staged_quantity="1", paid="600")

    def test_paid_only_update_keeps_staged_amount(self):
        self.update(staged_quantity="500")
        updated = self.update(paid="1000")
        self.assertEqual(updated.amount, Decimal("260000"))
        self.assertEqual(updated.due, Decimal("259000"))

    def test_lines_priced_only_by_total_scale_proportionally(self):
        line = self.make_line(self.project_a, self.cement, "4", "0", total="1000")
        self.assertEqual(staged_amount(line, Decimal("1")), Decimal("250.000"))
        self.assertEqual(staged_amount(line, Decimal("4")), Decimal("1000"))

    def test_list_serializer_exposes_staging_context(self):
        self.update(staged_quantity="800")
        data = DailyRequisitionSummaryLineItemListSerializer(self.item).data
        self.assertEqual(data["unit_name"], "bag")
        self.assertEqual(data["item_name"], "Portland Cement")
        self.assertTrue(data["is_partial"])
        self.assertEqual(data["effective_staged_quantity"], "800.000")

    def test_recalculating_totals_marks_the_summary_stale(self):
        header = self.item.summary_header
        # Summarized a moment ago: two back-to-back now() calls can be equal on a coarse
        # (Windows) clock, and staleness is a strict lines_updated_at > summarized_at.
        header.summarized_at = timezone.now() - timedelta(seconds=1)
        header.is_summarized = True
        header.save()
        self.assertFalse(DailyRequisitionSummaryHeaderListSerializer(header).data["is_stale"])
        utils = object.__new__(DailyRequisitionSummaryLineItemUtils)
        self.update(staged_quantity="10")
        utils._recalculate_header_totals(header)
        header.refresh_from_db()
        self.assertEqual(header.total_requisition_amount, Decimal("5200"))
        self.assertTrue(DailyRequisitionSummaryHeaderListSerializer(header).data["is_stale"])


class AddMultipleTests(SummaryFixture):

    def test_each_line_keeps_its_own_amount(self):
        first = self.make_line(self.project_b, self.cement, "10", "500")
        second = self.make_line(self.project_b, self.diesel, "40", "110")
        serializer = AddMultipleLineItemsToTodaySummarySerializer(data={
            "header_type": RequisitionSummaryHeader.BOQ_ITEM,
            "requisition_lines": [first.pk, second.pk],
        })
        serializer.is_valid(raise_exception=True)
        serializer.save()
        amounts = dict(DailyRequisitionSummaryLineItem.objects.values_list("requisition_line_id", "amount"))
        self.assertEqual(amounts[first.pk], Decimal("5000"))
        self.assertEqual(amounts[second.pk], Decimal("4400"))
        dues = set(DailyRequisitionSummaryLineItem.objects.values_list("due", flat=True))
        self.assertEqual(dues, {Decimal("5000"), Decimal("4400")})


class AnalyticsTests(SummaryFixture):

    def setUp(self):
        super().setUp()
        cement = self.make_line(self.project_a, self.cement, "1000", "520")
        self.stage(self.project_a, cement, staged="800", paid="100000")
        self.stage(self.project_b, self.make_line(self.project_b, self.diesel, "40", "110"), header_type=RequisitionSummaryHeader.DISEL)
        self.stage(self.project_other, self.make_line(self.project_other, self.diesel, "999", "999"))
        earlier = SHEET_DATE.replace(day=10)
        self.stage(self.project_a, self.make_line(self.project_a, self.cement, "2", "500"), on=earlier)
        self.locations = [self.location]

    def test_totals_staging_and_categories(self):
        data = SummarizerAnalytics(self.company.pk, self.locations).build(SHEET_DATE.isoformat())
        self.assertEqual(data["kpi"]["amount"], "420400.00")
        self.assertEqual(data["kpi"]["paid"], "100000.00")
        self.assertEqual(data["kpi"]["projects"], 2)
        self.assertEqual(data["staging"]["partial_lines"], 1)
        self.assertEqual(data["staging"]["held_back_value"], "104000.00")
        self.assertEqual([c["key"] for c in data["categories"]], ["FUEL", "BOQ_ITEM"])
        self.assertEqual(data["top_projects"][0]["project_code"], "PRJ-A")
        self.assertEqual(data["coverage"]["pending"], 2)

    def test_trend_covers_thirty_days_and_other_companies_stay_out(self):
        data = SummarizerAnalytics(self.company.pk, self.locations).build(SHEET_DATE.isoformat())
        self.assertEqual(len(data["trend"]), 30)
        by_date = {t["date"]: t for t in data["trend"]}
        self.assertEqual(by_date["2026-09-10"]["amount"], "1000.00")
        self.assertEqual(by_date[SHEET_DATE.isoformat()]["amount"], "420400.00")

    def test_query_count_is_fixed(self):
        with self.assertNumQueries(5):
            SummarizerAnalytics(self.company.pk, self.locations).build(SHEET_DATE.isoformat())


def header_utils(data=None, params=None, companies=()):
    utils = object.__new__(DailyRequisitionSummaryHeaderUtils)
    utils.request = SimpleNamespace(data=data or {}, query_params=params or {})
    utils.user_companies = list(companies)
    utils.user_locations = []
    return utils


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class SummarizeTriggerTests(SummaryFixture):

    def setUp(self):
        super().setUp()
        self.stage(self.project_a, self.make_line(self.project_a, self.cement, "10", "500"))

    @mock.patch("requisition_management.requisition_summary.utils.daily_requisition_summary_header_utils.summarize_requisition")
    def test_second_click_is_rejected_while_running(self, task):
        task.apply_async.return_value = SimpleNamespace(id="t-1")
        date = SHEET_DATE.isoformat()
        result = header_utils(data={"date": date, "force": "true"}).summarize_daily_requisition()
        self.assertEqual(result["status"], "QUEUED")
        kwargs = task.apply_async.call_args.kwargs
        self.assertEqual(kwargs["args"], [date])
        self.assertEqual(kwargs["kwargs"], {"force": True, "header_ids": None, "time_budget": 600})
        self.assertEqual(kwargs["time_limit"], kwargs["soft_time_limit"] + 60)
        with self.assertRaisesMessage(Exception, "already in progress"):
            header_utils(data={"date": date}).summarize_daily_requisition()

    @mock.patch("requisition_management.requisition_summary.utils.daily_requisition_summary_header_utils.summarize_requisition")
    def test_broker_failure_releases_the_lock(self, task):
        task.apply_async.side_effect = ConnectionError("broker down")
        date = SHEET_DATE.isoformat()
        with self.assertRaises(ConnectionError):
            header_utils(data={"date": date}).summarize_daily_requisition()
        self.assertIsNone(cache.get(SUMMARIZING_CACHE_KEY.format(date=date)))

    def test_time_budget_grows_with_items_for_cpu_only_servers(self):
        from requisition_management.requisition_summary.tasks.summary_task import time_budget_for
        self.assertEqual(time_budget_for(10), 600)
        self.assertEqual(time_budget_for(200), 1920)
        self.assertEqual(time_budget_for(5000), 3600)

    def test_status_reports_a_dead_worker_as_failed(self):
        date = SHEET_DATE.isoformat()
        cache.set(SUMMARIZE_PROGRESS_KEY.format(date=date), {"status": "RUNNING", "total": 3, "done": 1})
        status = header_utils(params={"date": date}).get_summarize_status()
        self.assertEqual(status["state"], "FAILED")
        self.assertEqual(status["status"], "SUCCESS")
        self.assertFalse(status["is_running"])

    def test_nothing_to_summarize_is_a_validation_error(self):
        with self.assertRaisesMessage(Exception, "no daily site requisitions"):
            header_utils(data={"date": "2020-01-01"}).summarize_daily_requisition()


class ManualEditUtilsTests(SummaryFixture):

    def setUp(self):
        super().setUp()
        self.stage(self.project_a, self.make_line(self.project_a, self.cement, "10", "500"))
        self.header = DailyRequisitionSummaryHeader.objects.get(project=self.project_a)
        DailyRequisitionSummaryHeader.objects.filter(pk=self.header.pk).update(
            particulars="BOQ Item: Cement 10 bag (5,000)", summary_status=SummaryStatus.SUCCESS, is_summarized=True,
            summarized_at=timezone.now() - timezone.timedelta(hours=1), lines_updated_at=timezone.now() - timezone.timedelta(minutes=30),
        )

    def edit(self, **data):
        utils = header_utils(data=data, companies=[self.company])
        utils.audit_logger = mock.Mock()
        utils.audit_logger._get_changes.return_value = {}
        return utils.update_header(self.header.pk)

    def test_rewriting_particulars_marks_the_row_manual_and_current(self):
        data = self.edit(particulars="Cement for slab, checked by QS")
        self.header.refresh_from_db()
        self.assertEqual(self.header.summary_status, SummaryStatus.MANUAL)
        self.assertEqual(data["summary_status"], SummaryStatus.MANUAL)
        self.assertFalse(DailyRequisitionSummaryHeaderListSerializer(self.header).data["is_stale"])

    def test_remarks_only_edit_leaves_the_status_alone(self):
        self.edit(remarks="Paid by cash", particulars="BOQ Item: Cement 10 bag (5,000)")
        self.header.refresh_from_db()
        self.assertEqual(self.header.summary_status, SummaryStatus.SUCCESS)

    def test_stale_manual_rows_are_not_counted_as_generate_work(self):
        DailyRequisitionSummaryHeader.objects.filter(pk=self.header.pk).update(summary_status=SummaryStatus.MANUAL)
        utils = header_utils(params={"company_id": self.company.pk, "date": SHEET_DATE.isoformat()}, companies=[self.company])
        utils.user_locations = [self.location]
        data = utils.list_headers()
        self.assertTrue(data["results"][0]["is_stale"])
        self.assertEqual(data["stale_count"], 0)


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class RegenerateRowScopeTests(SummaryFixture):

    def setUp(self):
        super().setUp()
        self.stage(self.project_a, self.make_line(self.project_a, self.cement, "10", "500"))
        self.stage(self.project_other, self.make_line(self.project_other, self.cement, "10", "500"))
        self.mine = DailyRequisitionSummaryHeader.objects.get(project=self.project_a)
        self.theirs = DailyRequisitionSummaryHeader.objects.get(project=self.project_other)

    def trigger(self, ids):
        utils = header_utils(data={"date": SHEET_DATE.isoformat(), "force": True, "header_ids": ids}, companies=[self.company])
        utils.user_locations = [self.location]
        return utils.summarize_daily_requisition()

    @mock.patch("requisition_management.requisition_summary.utils.daily_requisition_summary_header_utils.summarize_requisition")
    def test_rows_outside_the_users_companies_are_dropped(self, task):
        task.apply_async.return_value = SimpleNamespace(id="t-1")
        self.trigger([self.mine.pk, self.theirs.pk])
        self.assertEqual(task.apply_async.call_args.kwargs["kwargs"]["header_ids"], [self.mine.pk])
        cache.clear()
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            self.trigger([self.theirs.pk])


class RepairCommandTests(SummaryFixture):

    def test_dry_run_reports_and_apply_repairs_copied_amounts(self):
        from io import StringIO
        from django.core.management import call_command

        chair = self.stage(self.project_a, self.make_line(self.project_a, self.cement, "10", "400"))
        table = self.stage(self.project_a, self.make_line(self.project_a, self.diesel, "1", "100000"))
        DailyRequisitionSummaryLineItem.objects.filter(pk=table.pk).update(amount=Decimal("4000"), due=Decimal("0"))
        DailyRequisitionSummaryLineItem.objects.filter(pk=chair.pk).update(due=Decimal("0"))

        out = StringIO()
        call_command("repair_daily_summary_amounts", stdout=out)
        self.assertIn("Dry run: 2 line(s)", out.getvalue())
        table.refresh_from_db()
        self.assertEqual(table.amount, Decimal("4000"))

        call_command("repair_daily_summary_amounts", "--apply", stdout=StringIO())
        table.refresh_from_db()
        chair.refresh_from_db()
        self.assertEqual((table.amount, table.due), (Decimal("100000"), Decimal("100000")))
        self.assertEqual(chair.due, Decimal("4000"))
        header = table.summary_header
        header.refresh_from_db()
        self.assertEqual(header.total_requisition_amount, Decimal("104000"))
        self.assertIsNotNone(header.lines_updated_at)

    def test_overpaid_lines_are_left_for_finance(self):
        from io import StringIO
        from django.core.management import call_command

        item = self.stage(self.project_a, self.make_line(self.project_a, self.cement, "1", "100"))
        DailyRequisitionSummaryLineItem.objects.filter(pk=item.pk).update(amount=Decimal("500"), paid=Decimal("500"), due=Decimal("0"))
        out = StringIO()
        call_command("repair_daily_summary_amounts", "--apply", stdout=out)
        self.assertIn("SKIPPED", out.getvalue())
        item.refresh_from_db()
        self.assertEqual(item.amount, Decimal("500"))
