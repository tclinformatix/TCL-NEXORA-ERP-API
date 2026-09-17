from datetime import date as date_cls, timedelta
from decimal import Decimal

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import Coalesce

from ..models import DailyRequisitionSummaryHeader, DailyRequisitionSummaryLineItem, RequisitionSummaryHeader, SummaryStatus

SUMMARY_ANALYTICS_TTL = 60
TREND_DAYS = 30
TOP_PROJECTS = 8

ZERO = Decimal("0")
_MONEY = DecimalField(max_digits=24, decimal_places=3)


def _money(value):
    return str((value or ZERO).quantize(Decimal("0.01")))


class SummarizerAnalytics:
    """
    Aggregates for the summarizer page. Five aggregate queries, no row loops, all
    filtered by company and the viewer's locations like the list endpoints.
    """

    def __init__(self, company_id, user_locations):
        self.company_id = company_id
        self.user_locations = user_locations

    def _headers(self):
        return DailyRequisitionSummaryHeader.objects.with_line_items().filter(
            project__project_type__company__id=self.company_id,
            project__project_location__in=self.user_locations,
        )

    def _lines(self):
        return DailyRequisitionSummaryLineItem.objects.filter(
            summary_header__project__project_type__company__id=self.company_id,
            summary_header__project__project_location__in=self.user_locations,
        )

    def build(self, date):
        day = date_cls.fromisoformat(str(date))
        headers = self._headers().filter(date=day)
        lines = self._lines().filter(summary_header__date=day)

        kpi = headers.aggregate(
            amount=Coalesce(Sum("total_requisition_amount"), ZERO, output_field=_MONEY),
            paid=Coalesce(Sum("alread_paid_amount"), ZERO, output_field=_MONEY),
            due=Coalesce(Sum("total_requisition_due_amount"), ZERO, output_field=_MONEY),
            projects=Count("id"),
            summarized=Count("id", filter=Q(is_summarized=True, summary_status__in=[SummaryStatus.SUCCESS, SummaryStatus.MANUAL])),
            fallback=Count("id", filter=Q(is_summarized=True, summary_status=SummaryStatus.FALLBACK)),
            failed=Count("id", filter=Q(summary_status=SummaryStatus.FAILED)),
            stale=Count("id", filter=Q(lines_updated_at__isnull=False) & (Q(summarized_at__isnull=True) | Q(lines_updated_at__gt=F("summarized_at")))),
        )

        # Requested value is what the line would cost in full; staged is what went on the sheet.
        # Held back only counts lines actually staged below their quantity, so amounts that
        # drifted from line totals for other reasons don't read as staging.
        partial_lines = Q(staged_quantity__lt=F("requisition_line__requisition_quantity"))
        staging = lines.aggregate(
            lines=Count("id"),
            partial=Count("id", filter=partial_lines),
            staged_value=Coalesce(Sum("amount"), ZERO, output_field=_MONEY),
            held_back=Coalesce(
                Sum(ExpressionWrapper(F("requisition_line__line_total") - F("amount"), output_field=_MONEY), filter=partial_lines),
                ZERO, output_field=_MONEY,
            ),
        )
        held_back = max(staging["held_back"], ZERO)

        by_category = {
            row["header_type"]: row
            for row in lines.values("header_type").annotate(
                amount=Coalesce(Sum("amount"), ZERO, output_field=_MONEY),
                lines=Count("id"),
            )
        }
        labels = dict(RequisitionSummaryHeader.choices)
        categories = [
            {"key": key, "label": labels[key], "amount": _money(by_category[key]["amount"]), "lines": by_category[key]["lines"]}
            for key in labels if key in by_category
        ]

        top_projects = [
            {
                "project_code": row["project__project_code"],
                "label": row["project__short_name"] or row["project__project_name"],
                "amount": _money(row["total_requisition_amount"]),
                "due": _money(row["total_requisition_due_amount"]),
            }
            for row in headers.order_by("-total_requisition_amount").values(
                "project__project_code", "project__project_name", "project__short_name",
                "total_requisition_amount", "total_requisition_due_amount",
            )[:TOP_PROJECTS]
        ]

        start = day - timedelta(days=TREND_DAYS - 1)
        trend_rows = {
            row["date"]: row
            for row in self._headers().filter(date__range=(start, day)).values("date").annotate(
                amount=Coalesce(Sum("total_requisition_amount"), ZERO, output_field=_MONEY),
                paid=Coalesce(Sum("alread_paid_amount"), ZERO, output_field=_MONEY),
                due=Coalesce(Sum("total_requisition_due_amount"), ZERO, output_field=_MONEY),
                projects=Count("id"),
            )
        }
        trend = []
        for offset in range(TREND_DAYS):
            current = start + timedelta(days=offset)
            row = trend_rows.get(current, {})
            trend.append({
                "date": current.isoformat(),
                "amount": _money(row.get("amount")),
                "paid": _money(row.get("paid")),
                "due": _money(row.get("due")),
                "projects": row.get("projects", 0),
            })

        active_days = [t for t in trend if Decimal(t["amount"]) > 0]
        avg_daily = sum((Decimal(t["amount"]) for t in active_days), ZERO) / len(active_days) if active_days else ZERO

        return {
            "date": day.isoformat(),
            "kpi": {
                "amount": _money(kpi["amount"]),
                "paid": _money(kpi["paid"]),
                "due": _money(kpi["due"]),
                "settled_pct": round(float(kpi["paid"] / kpi["amount"] * 100), 1) if kpi["amount"] else 0.0,
                "projects": kpi["projects"],
                "lines": staging["lines"],
                "avg_daily_amount_30d": _money(avg_daily),
            },
            "coverage": {
                "total": kpi["projects"],
                "summarized": kpi["summarized"],
                "fallback": kpi["fallback"],
                "failed": kpi["failed"],
                "stale": kpi["stale"],
                "pending": max(kpi["projects"] - kpi["summarized"] - kpi["fallback"] - kpi["failed"], 0),
            },
            "staging": {
                "lines": staging["lines"],
                "partial_lines": staging["partial"],
                "requested_value": _money(staging["staged_value"] + held_back),
                "staged_value": _money(staging["staged_value"]),
                "held_back_value": _money(held_back),
            },
            "categories": categories,
            "top_projects": top_projects,
            "trend": trend,
        }
