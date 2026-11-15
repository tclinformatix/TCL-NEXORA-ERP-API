"""
Shared request / company / filter plumbing for every production report.

Company, date range, warehouse and item filters are procurement's (``ProcurementReportContext``) — one rule
for the whole hub family. This adds the production side: producible items, work centers, orders and the
ledger basis toggle.
"""
from django.core.exceptions import ValidationError

from procurement.reports.base.report_context import ProcurementReportContext
from report_engine.formatting import truthy


class ProductionReportContext(ProcurementReportContext):
    """
    Usage inside a report::

        company = self.ctx.resolve_company(params)          # 400s if not permitted
        item = self.ctx.resolve_item(params, company)
        work_center = self.ctx.resolve_work_center(params, company)
    """

    @staticmethod
    def resolve_work_center(params, company):
        from production.production_setup.models import WorkCenter
        work_center_id = params.get('work_center') or params.get('work_center_id')
        if not work_center_id:
            return None
        work_center = WorkCenter.objects.filter(pk=work_center_id, company=company).first()
        if not work_center:
            raise ValidationError('Work center not found for the selected company.')
        return work_center

    @staticmethod
    def resolve_order(params, company):
        from production.production_order.models import ProductionOrder
        order_id = params.get('production_order') or params.get('order')
        if not order_id:
            return None
        order = ProductionOrder.objects.filter(pk=order_id, company=company).first()
        if not order:
            raise ValidationError('Production order not found for the selected company.')
        return order

    @staticmethod
    def include_unposted(params):
        return truthy(params.get('include_unposted'))

    @staticmethod
    def choice_param(params, key, choices):
        """An enum filter: blank means all; anything else must be a known value (never silently empty)."""
        value = params.get(key) or None
        if value and value not in choices:
            raise ValidationError(f"'{key}' must be one of {list(choices)}.")
        return value
