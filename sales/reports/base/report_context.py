"""
Shared request / company / filter plumbing for every sales report.

Company resolution, date range, project / warehouse / item / employee filters are procurement's
(``ProcurementReportContext``) — one rule for the whole hub family. This adds the customer side.
"""
from django.core.exceptions import ValidationError

from procurement.reports.base.report_context import ProcurementReportContext


class SalesReportContext(ProcurementReportContext):
    """
    Usage inside a report::

        company = self.ctx.resolve_company(params)          # 400s if not permitted
        customer = self.ctx.resolve_customer(params, company)
        date_from, date_to = self.ctx.date_range(params, default_days=90)
    """

    @staticmethod
    def company_customers(company):
        from customer_management.models import Customer
        return Customer.objects.filter(company=company)

    def resolve_customer(self, params, company, required=False):
        customer_id = params.get('customer') or params.get('customer_id')
        if not customer_id:
            if required:
                raise ValidationError('A customer must be selected for this report.')
            return None
        customer = self.company_customers(company).filter(pk=customer_id).first()
        if not customer:
            raise ValidationError('Customer not found for the selected company.')
        return customer

    def resolve_salesperson(self, params, company):
        return self.resolve_employee(params, company, key='salesperson')

    @staticmethod
    def choice_param(params, key, choices):
        """An optional enum filter; an unknown value 400s instead of silently matching nothing."""
        value = params.get(key) or None
        if value and value not in choices:
            raise ValidationError(f"'{key}' must be one of {list(choices)}.")
        return value

