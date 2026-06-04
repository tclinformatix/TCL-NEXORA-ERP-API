"""
Vendor Bill Journal Posting Service
===================================
Creates and posts the GL journal entry when a Vendor Bill is approved/posted.

Two-account / GR-IR journal (base currency, supplier-tagged on clearing + AP):
  Dr  GR-IR Clearing (default_ap_account)   = goods value the GRN booked (billed portion)
  Dr  Input VAT (input_vat_account)         = recoverable VAT
  Dr  Purchase Price Variance               = balancing plug if unfavorable
        Cr  Accounts Payable (grni_ap_account) = total payable owed to supplier
        Cr  AIT Payable (ait_payable_account)  = withheld AIT
        Cr  Purchase Price Variance            = balancing plug if favorable

The PPV line is a balancing plug capturing (invoice − PO price) variance net of any
invoice discount / other charges, so the entry always balances.

Mirrors the _build_and_post_entry pattern in
inventory_management/manage_material_recieve/utils/grn_journal_posting_service.py.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


def _q(value):
    return (value or _ZERO).quantize(_THREE, rounding=ROUND_HALF_UP)


class VendorBillJournalPostingService:
    """Stateless. Call post_vendor_bill_journal() from inside @transaction.atomic."""

    def post_vendor_bill_journal(self, bill):
        """
        Build and post the Vendor Bill journal. Returns (JournalEntry, clearing_total_base).
        """
        config = self._get_accounting_config(bill)
        journal = config.vendor_bill_journal
        if not journal:
            raise ValidationError(
                'No vendor_bill_journal configured in Procurement Accounting Config. '
                'Set it before posting Vendor Bills.'
            )
        self._require_accounts(config)

        period = self._get_open_period(bill)
        currency = self._get_base_currency(bill)
        supplier = bill.supplier
        rate = Decimal(bill.exchange_rate or Decimal('1'))
        subsidiary = self._get_supplier_subsidiary(supplier)

        # Aggregate base-currency amounts from the lines
        clearing_total = _ZERO
        for line in bill.line_items.all():
            po_unit_price_base = Decimal(line.po_unit_price or _ZERO) * rate
            clearing_total += _q(Decimal(line.billed_quantity or _ZERO) * po_unit_price_base)
        clearing_total = _q(clearing_total)

        vat_base = _q(Decimal(bill.vat_amount or _ZERO) * rate)
        ait_base = _q(Decimal(bill.ait_amount or _ZERO) * rate)
        ap_total = _q(Decimal(bill.total_payable or _ZERO) * rate)

        # PPV balancing plug: (Cr known) − (Dr known)
        cr_known = ap_total + ait_base
        dr_known = clearing_total + vat_base
        ppv = _q(cr_known - dr_known)

        lines_data = []

        # Dr GR-IR clearing (supplier-tagged)
        if clearing_total > _ZERO:
            lines_data.append({
                'account': config.default_ap_account,
                'description': f'GR-IR clearing — {bill.bill_no} | {bill.purchase_order.po_no}',
                'debit': clearing_total, 'credit': _ZERO,
                'subsidiary_entity': subsidiary,
            })

        # Dr Input VAT
        if vat_base > _ZERO:
            lines_data.append({
                'account': config.input_vat_account,
                'description': f'Input VAT — {bill.bill_no}',
                'debit': vat_base, 'credit': _ZERO,
            })

        # PPV plug (Dr if unfavorable, Cr if favorable)
        if ppv > _ZERO:
            lines_data.append({
                'account': config.purchase_price_variance_account,
                'description': f'Purchase price variance — {bill.bill_no}',
                'debit': ppv, 'credit': _ZERO,
            })
        elif ppv < _ZERO:
            lines_data.append({
                'account': config.purchase_price_variance_account,
                'description': f'Purchase price variance — {bill.bill_no}',
                'debit': _ZERO, 'credit': -ppv,
            })

        # Cr real Accounts Payable (supplier-tagged)
        lines_data.append({
            'account': config.grni_ap_account,
            'description': f'Payable to {getattr(supplier, "supplier_name", "Supplier")} — {bill.supplier_invoice_no}',
            'debit': _ZERO, 'credit': ap_total,
            'subsidiary_entity': subsidiary,
        })

        # Cr AIT payable
        if ait_base > _ZERO:
            lines_data.append({
                'account': config.ait_payable_account,
                'description': f'AIT withheld — {bill.bill_no}',
                'debit': _ZERO, 'credit': ait_base,
            })

        entry = self._build_and_post_entry(
            journal=journal,
            bill=bill,
            period=period,
            currency=currency,
            narration=f'Vendor Bill — {bill.bill_no} | Supplier: {getattr(supplier, "supplier_name", "")}',
            reference=bill.supplier_invoice_no,
            lines_data=lines_data,
        )
        return entry, clearing_total

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _build_and_post_entry(self, journal, bill, period, currency, narration, reference, lines_data):
        from procurement.vendor_bill.models import VendorBill

        ct = ContentType.objects.get_for_model(VendorBill)

        entry = JournalEntry.objects.create(
            company=bill.company,
            journal=journal,
            date=bill.supplier_invoice_date,
            period=period,
            currency=currency,
            narration=narration,
            reference=reference,
            status='SUBMITTED',
            external_model_content_type=ct,
            external_id=str(bill.pk),
        )

        line_objs = []
        for i, ld in enumerate(lines_data, start=1):
            line = JournalLine(
                entry=entry,
                line_no=i,
                account=ld['account'],
                description=ld.get('description', ''),
                debit=ld.get('debit', _ZERO),
                credit=ld.get('credit', _ZERO),
            )
            subsidiary = ld.get('subsidiary_entity')
            if subsidiary:
                line.subsidiary_entity = subsidiary
                line.subsidiary_entity_type = getattr(subsidiary, 'entity_type', '')
                line.subsidiary_code = getattr(subsidiary, 'code', '')
                line.subsidiary_name = getattr(subsidiary, 'display_name', '')
            line_objs.append(line)

        JournalLine.objects.bulk_create(line_objs)
        PostingEngine().post_entry(entry, create=True)
        return entry

    def _get_accounting_config(self, bill):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        try:
            return ProcurementAccountingConfig.objects.select_related(
                'default_ap_account', 'grni_ap_account', 'input_vat_account',
                'ait_payable_account', 'purchase_price_variance_account', 'vendor_bill_journal',
            ).get(company=bill.company)
        except ProcurementAccountingConfig.DoesNotExist:
            raise ValidationError(
                f'No Procurement Accounting Config found for company '
                f'"{getattr(bill.company, "company_name", bill.company_id)}". '
                'Configure the Vendor Bill accounts before posting.'
            )

    @staticmethod
    def _require_accounts(config):
        missing = []
        if not config.grni_ap_account_id:
            missing.append('grni_ap_account (real Accounts Payable)')
        if not config.input_vat_account_id:
            missing.append('input_vat_account')
        if not config.ait_payable_account_id:
            missing.append('ait_payable_account')
        if not config.purchase_price_variance_account_id:
            missing.append('purchase_price_variance_account')
        if missing:
            raise ValidationError(
                'Procurement Accounting Config is missing required Vendor Bill accounts: '
                + ', '.join(missing) + '.'
            )

    def _get_open_period(self, bill):
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=bill.company,
            start_date__lte=bill.supplier_invoice_date,
            end_date__gte=bill.supplier_invoice_date,
            status='OPEN',
        ).first()
        if not period:
            raise ValidationError(
                f'No OPEN fiscal period found for date {bill.supplier_invoice_date}. '
                'Open the appropriate fiscal period before posting this bill.'
            )
        return period

    def _get_base_currency(self, bill):
        from accounting.models import CompanyAccountingConfig
        config = CompanyAccountingConfig.objects.select_related('currency').filter(
            company=bill.company
        ).first()
        if not config:
            # Fallback for installations that key the config by reference id
            config = CompanyAccountingConfig.objects.select_related('currency').filter(
                company__reference_id=bill.company.reference_id
            ).first()
        if not config or not config.currency_id:
            raise ValidationError('Could not determine base currency from accounting config.')
        return config.currency

    def _get_supplier_subsidiary(self, supplier):
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
        try:
            ct = ContentType.objects.get_for_model(supplier.__class__)
            return SubsidiaryEntity.objects.filter(
                content_type=ct, object_id=str(supplier.pk),
            ).first()
        except Exception:
            return None
