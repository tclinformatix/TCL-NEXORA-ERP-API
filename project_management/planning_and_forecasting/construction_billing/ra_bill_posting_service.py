"""
Subcontractor RA-bill AP Posting Service (Phase 11, I2)
=======================================================
Posts the payable GL entry when a subcontractor RA bill is certified — the hybrid AP
adapter. The RA bill is a Phase-11 document but it posts into the **existing AP layer**
through `PostingEngine` (it does NOT reuse the PO/GRN goods pipeline):

  Dr  WIP / Subcontract cost        gross_work_value + escalation_amount
  Dr  VAT (input)                   vat_amount
      Cr  Accounts Payable control  net_payable_amount
      Cr  Retention Payable         retention_amount
      Cr  Advance Recovery clearing advance_recovery_amount
      Cr  Material recovery clearing material_recovery_amount
      Cr  AIT / WHT payable         ait_amount

Self-balancing for any split: (gross + escalation + vat) = (net + retention + advance +
material + ait). Accounts/journal come from `ConstructionAccountingConfig`. Lines are
cost-center tagged. Stateless; call inside @transaction.atomic.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.util_funcs.system_voucher_workflow import submit_system_voucher

_ZERO = Decimal('0')


class RABillPostingService:
    """Builds & posts the Dr WIP / Cr AP entry for a certified subcontractor RA bill."""

    def post_ra_journal(self, ra, cost_center):
        company = ra.company
        config = self._config(company)
        journal = config.ra_bill_journal or self._fallback_journal(company)
        if not journal:
            raise ValidationError("No RA-bill journal configured (ConstructionAccountingConfig.ra_bill_journal).")
        period = self._get_open_period(company, (ra.period_to or ra.created_at.date()))
        currency = self._get_base_currency(company)
        if cost_center is None:
            raise ValidationError("A cost center is required to post the RA-bill journal (GL analysis dimension).")

        cost_value = (ra.gross_work_value or _ZERO) + (ra.escalation_amount or _ZERO)
        material_account = config.material_recovery_account or config.wip_control_account

        debits = []
        if cost_value != _ZERO:
            debits.append((config.wip_control_account, 'wip_control_account',
                           f'Subcontract WIP — RA {ra.ra_no}', cost_value))
        if (ra.vat_amount or _ZERO) > _ZERO:
            debits.append((config.vat_account, 'vat_account', f'VAT — RA {ra.ra_no}', ra.vat_amount))

        credits = []
        if (ra.net_payable_amount or _ZERO) != _ZERO:
            credits.append((config.ap_control_account, 'ap_control_account',
                            f'AP — RA {ra.ra_no}', ra.net_payable_amount))
        if (ra.retention_amount or _ZERO) > _ZERO:
            credits.append((config.retention_payable_account, 'retention_payable_account',
                            f'Retention withheld — RA {ra.ra_no}', ra.retention_amount))
        if (ra.advance_recovery_amount or _ZERO) > _ZERO:
            credits.append((config.advance_recovery_account, 'advance_recovery_account',
                            f'Advance recovered — RA {ra.ra_no}', ra.advance_recovery_amount))
        if (ra.material_recovery_amount or _ZERO) > _ZERO:
            credits.append((material_account, 'material_recovery_account',
                            f'Material recovered — RA {ra.ra_no}', ra.material_recovery_amount))
        if (ra.ait_amount or _ZERO) > _ZERO:
            credits.append((config.ait_payable_account, 'ait_payable_account',
                            f'AIT withheld — RA {ra.ra_no}', ra.ait_amount))

        total_debit = sum((amt for _, _, _, amt in debits), _ZERO)
        total_credit = sum((amt for _, _, _, amt in credits), _ZERO)
        if total_debit != total_credit:
            raise ValidationError(
                f"RA bill {ra.ra_no} journal is unbalanced (Dr {total_debit} ≠ Cr {total_credit}). "
                "Check gross/escalation/material/retention/advance/ait/vat."
            )

        ct = ContentType.objects.get_for_model(ra.__class__)
        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=(ra.period_to or ra.created_at.date()),
            period=period, currency=currency,
            narration=f'Subcontractor RA {ra.ra_no} — {ra.subcontractor_id}',
            reference=ra.ra_no, status='SUBMITTED',
            is_system_generated=True, system_source='RA_BILL',
            external_model_content_type=ct, external_id=str(ra.pk),
        )
        lines = []
        line_no = 0
        for account, field, desc, amount in debits:
            line_no += 1
            lines.append(self._line(entry, line_no, account, field, desc, cost_center, debit=amount))
        for account, field, desc, amount in credits:
            line_no += 1
            lines.append(self._line(entry, line_no, account, field, desc, cost_center, credit=amount))
        JournalLine.objects.bulk_create(lines)
        # Validated and sent to the voucher approval queue — Finance posts it.
        submit_system_voucher(entry, document=ra)
        return entry

    # ── helpers ──
    def _line(self, entry, line_no, account, field, desc, cost_center, *, debit=_ZERO, credit=_ZERO):
        if account is None:
            raise ValidationError(f"ConstructionAccountingConfig.{field} is not configured for this company.")
        return JournalLine(entry=entry, line_no=line_no, account=account, description=desc,
                           debit=debit, credit=credit, cost_center=cost_center)

    def _config(self, company):
        from ..models import ConstructionAccountingConfig
        config = ConstructionAccountingConfig.objects.filter(company=company).first()
        if not config:
            raise ValidationError(
                "No ConstructionAccountingConfig for this company. Configure WIP/AP accounts first."
            )
        return config

    def _fallback_journal(self, company):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        cfg = ProcurementAccountingConfig.objects.filter(company=company).first()
        return getattr(cfg, 'default_grn_journal', None) if cfg else None

    def _get_open_period(self, company, date):
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=company, start_date__lte=date, end_date__gte=date, status='OPEN',
        ).first()
        if not period:
            raise ValidationError(f"No OPEN fiscal period for {date}. Open it before certifying the RA bill.")
        return period

    def _get_base_currency(self, company):
        from accounting.models import CompanyAccountingConfig
        cfg = CompanyAccountingConfig.objects.select_related('currency').filter(company=company).first()
        if not cfg or not cfg.currency:
            raise ValidationError("Could not determine base currency from accounting config.")
        return cfg.currency
