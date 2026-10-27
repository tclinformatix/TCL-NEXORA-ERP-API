"""
IPC Posting Service (Phase 11)
==============================
Posts the client-billing GL entry when an Interim Payment Certificate is certified:

  Dr  Accounts Receivable            net_certified_amount
  Dr  Retention Receivable           retention_amount
  Dr  Advance Received (liability)   advance_recovery_amount
  Dr  AIT / TDS Receivable           tax_amount        (client-withheld tax at source)
      Cr  Contract Revenue           gross_work_value + escalation_amount
      Cr  VAT payable                vat_amount

The client pays AR net of the tax it withholds at source; that withholding is an asset we
can claim, so it is debited to the AIT receivable. The entry is therefore self-balancing for
any tax:  (net + retention + advance + tax) = (gross + escalation + vat).
Accounts/journal come from `ConstructionAccountingConfig`. Stateless; call inside
@transaction.atomic. Single GL source of truth = PostingEngine.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.util_funcs.system_voucher_workflow import submit_system_voucher

_ZERO = Decimal('0')


class IPCPostingService:
    """Builds & posts the Dr AR / Cr Revenue entry for a certified IPC."""

    def post_ipc_journal(self, ipc):
        company = ipc.company
        config = self._config(company)
        journal = config.ipc_journal or self._fallback_journal(company)
        if not journal:
            raise ValidationError("No IPC journal configured (ConstructionAccountingConfig.ipc_journal).")
        period = self._get_open_period(company, (ipc.period_to or ipc.created_at.date()))
        currency = self._get_base_currency(company)
        cost_center = ipc.contract.cost_center
        if cost_center is None:
            raise ValidationError(
                f"Contract {ipc.contract.contract_no} has no cost center set. "
                "Set the contract's cost/profit center before certifying the IPC (GL analysis dimension)."
            )

        revenue_value = (ipc.gross_work_value or _ZERO) + (ipc.escalation_amount or _ZERO)
        # What the client owes, holds back or had advanced is the client's own ledger: tag those
        # lines with the contract's customer so AR reads per customer like any sales invoice.
        client = self._client_entity(ipc)
        lines_data = []
        if (ipc.net_certified_amount or _ZERO) != _ZERO:
            lines_data.append(self._line(config.ar_account, 'ar_account',
                                         f'AR — IPC {ipc.ipc_no}', debit=ipc.net_certified_amount, party=client))
        if (ipc.retention_amount or _ZERO) > _ZERO:
            lines_data.append(self._line(config.retention_receivable_account, 'retention_receivable_account',
                                         f'Retention receivable — IPC {ipc.ipc_no}', debit=ipc.retention_amount,
                                         party=client))
        if (ipc.advance_recovery_amount or _ZERO) > _ZERO:
            lines_data.append(self._line(config.advance_received_account, 'advance_received_account',
                                         f'Advance recovered — IPC {ipc.ipc_no}', debit=ipc.advance_recovery_amount,
                                         party=client))
        if (ipc.tax_amount or _ZERO) > _ZERO:
            lines_data.append(self._line(config.ait_receivable_account, 'ait_receivable_account',
                                         f'Tax withheld at source — IPC {ipc.ipc_no}', debit=ipc.tax_amount))
        if revenue_value != _ZERO:
            lines_data.append(self._line(config.revenue_account, 'revenue_account',
                                         f'Contract revenue — IPC {ipc.ipc_no}', credit=revenue_value))
        if (ipc.vat_amount or _ZERO) > _ZERO:
            lines_data.append(self._line(config.vat_account, 'vat_account',
                                         f'VAT — IPC {ipc.ipc_no}', credit=ipc.vat_amount))

        total_debit = sum((ld['debit'] for ld in lines_data), _ZERO)
        total_credit = sum((ld['credit'] for ld in lines_data), _ZERO)
        if total_debit != total_credit:
            raise ValidationError(
                f"IPC {ipc.ipc_no} journal is unbalanced (Dr {total_debit} ≠ Cr {total_credit}). "
                "Check the certificate amounts (gross/escalation/retention/advance/tax/vat)."
            )

        ct = ContentType.objects.get_for_model(ipc.__class__)
        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=(ipc.period_to or ipc.created_at.date()),
            period=period, currency=currency,
            narration=f'IPC {ipc.ipc_no} — {ipc.contract.contract_no}',
            reference=ipc.ipc_no, status='SUBMITTED',
            is_system_generated=True, system_source='IPC',
            external_model_content_type=ct, external_id=str(ipc.pk),
        )
        JournalLine.objects.bulk_create([
            self._tagged(JournalLine(entry=entry, line_no=i, account=ld['account'], description=ld['description'],
                                     debit=ld['debit'], credit=ld['credit'], cost_center=cost_center), ld['party'])
            for i, ld in enumerate(lines_data, start=1)
        ])
        # Validated and sent to the voucher approval queue — Finance posts it.
        submit_system_voucher(entry, document=ipc)
        return entry

    # ── helpers ──
    def _line(self, account, account_field, description, *, debit=_ZERO, credit=_ZERO, party=None):
        if account is None:
            raise ValidationError(
                f"ConstructionAccountingConfig.{account_field} is not configured for this company."
            )
        return {'account': account, 'description': description, 'party': party,
                'debit': Decimal(str(debit or 0)), 'credit': Decimal(str(credit or 0))}

    @staticmethod
    def _client_entity(ipc):
        """The CUSTOMER sub-ledger party of the contract's (else the project's) customer, if set."""
        customer = ipc.contract.customer or getattr(ipc.contract.project, 'customer', None)
        if customer is None:
            return None
        from customer_management.utils.customer_ledger import customer_entity
        return customer_entity(customer)

    @staticmethod
    def _tagged(line, party):
        if party is not None:
            line.subsidiary_entity = party
            line.subsidiary_entity_type = party.entity_type
            line.subsidiary_code = party.code
            line.subsidiary_name = party.display_name
        return line

    def _config(self, company):
        from ..models import ConstructionAccountingConfig
        config = ConstructionAccountingConfig.objects.filter(company=company).first()
        if not config:
            raise ValidationError(
                "No ConstructionAccountingConfig for this company. Configure AR/Revenue accounts first."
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
            raise ValidationError(f"No OPEN fiscal period for {date}. Open it before certifying the IPC.")
        return period

    def _get_base_currency(self, company):
        from accounting.models import CompanyAccountingConfig
        cfg = CompanyAccountingConfig.objects.select_related('currency').filter(company=company).first()
        if not cfg or not cfg.currency:
            raise ValidationError("Could not determine base currency from accounting config.")
        return cfg.currency
