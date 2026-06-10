"""
Cash forecasting — projects dated inflows/outflows from available modules:
  - AP outflows  : open PurchasePayableRecord remaining (total − settled)
  - LOAN outflows: unpaid LoanRepaymentSchedule installments (by due date)
  - TREASURY inflows: ACTIVE instruments (principal + accrued) at maturity
Opening balance = company available cash (derived). Rolling closing = opening + Σ(inflow − outflow).
"""

from datetime import date as _date
from decimal import Decimal

from django.db import transaction

from accounting.cash_management.utils.cash_position_service import CashPositionService
from accounting.cash_forecasting.models import (
    CashForecast, CashForecastLine, ForecastSource,
)

ZERO = Decimal("0")


class CashForecastService:

    @transaction.atomic
    def generate(self, company, horizon, as_of, employee=None) -> CashForecast:
        as_of = as_of or _date.today().isoformat()
        opening = Decimal(CashPositionService().company_position(company, as_of)['totals']['available'])
        forecast = CashForecast.objects.create(
            company=company, horizon=horizon, as_of=as_of, opening_balance=opening,
            generated_by=employee)

        lines = []
        lines += self._ap_outflows(company)
        lines += self._loan_outflows(company)
        lines += self._treasury_inflows(company)
        for ln in lines:
            ln.forecast = forecast
        CashForecastLine.objects.bulk_create(lines)
        return forecast

    def _ap_outflows(self, company):
        from procurement.purchase_payable.models import PurchasePayableRecord, PayableStatus
        rows = []
        qs = PurchasePayableRecord.objects.filter(
            company=company,
            status__in=[PayableStatus.OUTSTANDING, PayableStatus.BILLED, PayableStatus.PARTIALLY_PAID])
        for r in qs:
            remaining = (r.total_amount or ZERO) - (r.settled_amount or ZERO)
            if remaining > 0:
                rows.append(CashForecastLine(
                    bucket_date=r.created_at.date(), source=ForecastSource.AP, outflow=remaining,
                    confidence=Decimal("0.85"), note=f"Payable {r.pk}"))
        return rows

    def _loan_outflows(self, company):
        from accounting.loan_management.models import LoanRepaymentSchedule
        rows = []
        qs = LoanRepaymentSchedule.objects.filter(loan__company=company, paid=False).select_related('loan')
        for s in qs:
            rows.append(CashForecastLine(
                bucket_date=s.due_date, source=ForecastSource.LOAN,
                outflow=(s.principal_due + s.interest_due), confidence=Decimal("0.95"),
                note=f"Loan {s.loan.reference_no} #{s.seq}"))
        return rows

    def _treasury_inflows(self, company):
        from accounting.treasury_management.models import TreasuryInstrument, InstrumentStatus
        rows = []
        qs = TreasuryInstrument.objects.filter(company=company, status=InstrumentStatus.ACTIVE)
        for t in qs:
            rows.append(CashForecastLine(
                bucket_date=t.maturity_date, source=ForecastSource.TREASURY,
                inflow=(t.principal + (t.accrued_interest or ZERO)), confidence=Decimal("0.95"),
                note=f"Treasury {t.reference_no} maturity"))
        return rows

    def summary(self, forecast: CashForecast):
        """Group lines by bucket_date with rolling closing balance."""
        buckets = {}
        for ln in forecast.lines.all():
            b = buckets.setdefault(ln.bucket_date, {'inflow': ZERO, 'outflow': ZERO})
            b['inflow'] += ln.inflow
            b['outflow'] += ln.outflow
        running = forecast.opening_balance
        out = []
        for d in sorted(buckets):
            net = buckets[d]['inflow'] - buckets[d]['outflow']
            running += net
            out.append({'bucket_date': d.isoformat(), 'inflow': str(buckets[d]['inflow']),
                        'outflow': str(buckets[d]['outflow']), 'net': str(net),
                        'closing_balance': str(running)})
        return {'opening_balance': str(forecast.opening_balance), 'buckets': out}
