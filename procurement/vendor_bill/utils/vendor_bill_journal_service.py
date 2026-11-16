"""
Vendor Bill Journal Posting Service
===================================
Creates and posts the GL journal entry when a Vendor Bill is approved/posted.

Two-account / GR-IR journal (base currency, supplier-tagged on clearing + AP):
  Dr  GR-IR Clearing (default_ap_account)   = what the GRN credited for the billed quantity
                                              (PO price − discount ± item-cost adjustments)
  Dr  Input VAT (input_vat_account)         = recoverable VAT
  Dr/Cr Other PO charges account            = PO adjustments NOT in item cost
  Dr  Purchase Price Variance               = balancing plug if unfavorable
        Cr  Accounts Payable (grni_ap_account) = total payable owed to supplier
        Cr  AIT Payable (ait_payable_account)  = withheld AIT
        Cr  Purchase Price Variance            = balancing plug if favorable

Because GR-IR clears at exactly what the receipt booked, the PPV plug holds only real
differences: invoice price vs PO price, a discount or adjustment billed differently from the
PO, unplanned other charges, the bill/receipt exchange-rate difference and unit-cost rounding.

Mirrors the _build_and_post_entry pattern in
inventory_management/manage_material_recieve/utils/grn_journal_posting_service.py.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine
from accounting.journal.util_funcs.system_voucher_workflow import submit_system_voucher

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
        subsidiary = self._get_supplier_subsidiary(supplier, company=bill.company)
        landed_account = config.landed_cost_clearing_account or config.default_ap_account

        from decimal import ROUND_HALF_UP as _RH
        from collections import defaultdict
        from procurement.vendor_bill.models import ChargeType

        # Aggregate base-currency amounts. GOODS lines clear GR-IR (goods value at PO price);
        # FREIGHT/HANDLING lines clear the landed-cost accrual (invoice value).
        gr_ir_clearing = _ZERO
        landed_clearing = _ZERO
        vat_by_account = defaultdict(Decimal)
        ait_by_account = defaultdict(Decimal)

        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService

        for line in bill.line_items.select_related('vat_tax_code__gl_account', 'ait_tax_code__gl_account').all():
            billed_qty = Decimal(line.billed_quantity or _ZERO)
            if line.charge_type == ChargeType.GOODS:
                gr_ir_clearing += VendorBillService.line_clearing_base(line, rate)
            else:
                invoice_base = Decimal(line.invoice_unit_price or _ZERO) * rate
                landed_clearing += _q(billed_qty * invoice_base)

            vat_acct = (line.vat_tax_code.gl_account if line.vat_tax_code_id and line.vat_tax_code.gl_account_id
                        else config.input_vat_account)
            ait_acct = (line.ait_tax_code.gl_account if line.ait_tax_code_id and line.ait_tax_code.gl_account_id
                        else config.ait_payable_account)
            vat_by_account[vat_acct.pk if vat_acct else None] += _q(Decimal(line.vat_amount or _ZERO) * rate)
            ait_by_account[ait_acct.pk if ait_acct else None] += _q(Decimal(line.ait_amount or _ZERO) * rate)

        gr_ir_clearing = _q(gr_ir_clearing)
        landed_clearing = _q(landed_clearing)
        vat_total = _q(sum(vat_by_account.values(), _ZERO))
        ait_total = _q(sum(ait_by_account.values(), _ZERO))
        ap_total = _q(Decimal(bill.total_payable or _ZERO) * rate)

        # PO adjustments that are not part of item cost: charges debit, deductions credit.
        other_po_charges = _q(sum(
            (a.signed_amount for a in bill.adjustments.all() if not a.in_item_cost), _ZERO,
        ) * rate)
        if other_po_charges != _ZERO and not config.other_po_charges_account_id:
            raise ValidationError(
                'This bill carries PO adjustments that are not part of item cost, but no '
                '"PO charges not in item cost" account is set in Procurement Accounting Config.'
            )

        # PPV balancing plug (real variances only): Cr known − Dr known
        ppv = _q((ap_total + ait_total) - (gr_ir_clearing + landed_clearing + vat_total + other_po_charges))

        # Account lookup helper for tax lines
        from accounting.models import Account
        acct_cache = {}

        def _acct(pk):
            if pk not in acct_cache:
                acct_cache[pk] = Account.objects.get(pk=pk)
            return acct_cache[pk]

        lines_data = []

        # Dr GR-IR clearing (goods, supplier-tagged)
        if gr_ir_clearing > _ZERO:
            lines_data.append({
                'account': config.default_ap_account,
                'description': f'GR-IR clearing — {bill.bill_no} | {bill.purchase_order.po_no}',
                'debit': gr_ir_clearing, 'credit': _ZERO, 'subsidiary_entity': subsidiary,
            })
        # Dr Landed-cost clearing (freight/handling, supplier-tagged)
        if landed_clearing > _ZERO:
            lines_data.append({
                'account': landed_account,
                'description': f'Landed-cost clearing — {bill.bill_no}',
                'debit': landed_clearing, 'credit': _ZERO, 'subsidiary_entity': subsidiary,
            })
        # Dr Input VAT (routed per tax-code account)
        for acct_pk, amount in vat_by_account.items():
            if amount > _ZERO and acct_pk is not None:
                lines_data.append({
                    'account': _acct(acct_pk),
                    'description': f'Input VAT — {bill.bill_no}',
                    'debit': amount, 'credit': _ZERO,
                })
        # Other PO charges not in item cost
        if other_po_charges > _ZERO:
            lines_data.append({
                'account': config.other_po_charges_account,
                'description': f'PO charges not in item cost — {bill.bill_no}',
                'debit': other_po_charges, 'credit': _ZERO,
            })
        elif other_po_charges < _ZERO:
            lines_data.append({
                'account': config.other_po_charges_account,
                'description': f'PO deductions not in item cost — {bill.bill_no}',
                'debit': _ZERO, 'credit': -other_po_charges,
            })
        # PPV plug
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
        # Cr real Accounts Payable (supplier/transporter-tagged); due-to for an inter-company bill
        from accounting.intercompany.utils.intercompany_service import payable_account
        lines_data.append({
            'account': payable_account(bill, config.grni_ap_account),
            'description': f'Payable to {getattr(supplier, "supplier_name", "Supplier")} — {bill.supplier_invoice_no}',
            'debit': _ZERO, 'credit': ap_total, 'subsidiary_entity': subsidiary,
        })
        # Cr AIT payable (routed per tax-code account)
        for acct_pk, amount in ait_by_account.items():
            if amount > _ZERO and acct_pk is not None:
                lines_data.append({
                    'account': _acct(acct_pk),
                    'description': f'AIT withheld — {bill.bill_no}',
                    'debit': _ZERO, 'credit': amount,
                })

        entry = self._build_and_post_entry(
            journal=journal,
            bill=bill,
            period=period,
            currency=currency,
            narration=f'Vendor Bill ({bill.get_bill_type_display()}) — {bill.bill_no} | Supplier: {getattr(supplier, "supplier_name", "")}',
            reference=bill.supplier_invoice_no,
            lines_data=lines_data,
        )
        return entry, _q(gr_ir_clearing + landed_clearing)

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _build_and_post_entry(self, journal, bill, period, currency, narration, reference, lines_data):
        from procurement.vendor_bill.models import VendorBill

        ct = ContentType.objects.get_for_model(VendorBill)

        # JournalLine.cost_center is NOT NULL — resolve the analysis dimension once for
        # the whole entry (mirrors the GRN journal service, which tags lines with the
        # source PO requisition's cost center).
        cost_center = self._resolve_cost_center(bill)

        entry = JournalEntry.objects.create(
            company=bill.company,
            journal=journal,
            date=bill.supplier_invoice_date,
            period=period,
            currency=currency,
            narration=narration,
            reference=reference,
            status='SUBMITTED',
            is_system_generated=True,
            system_source='VENDOR_BILL',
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
                cost_center=cost_center,
            )
            subsidiary = ld.get('subsidiary_entity')
            if subsidiary:
                line.subsidiary_entity = subsidiary
                line.subsidiary_entity_type = getattr(subsidiary, 'entity_type', '')
                line.subsidiary_code = getattr(subsidiary, 'code', '')
                line.subsidiary_name = getattr(subsidiary, 'display_name', '')
            line_objs.append(line)

        JournalLine.objects.bulk_create(line_objs)
        # Validated and sent to the voucher approval queue — Finance posts it.
        submit_system_voucher(entry, document=bill)
        return entry

    @staticmethod
    def _resolve_cost_center(bill):
        """
        Resolve the cost center to tag on the bill's journal lines: the dimension the GRN
        voucher used (source requisition, else the receiving warehouse — so GR-IR nets out per
        cost center), then any cost center of the company. JournalLine.cost_center is NOT NULL,
        so a missing dimension must fail with an actionable error, not an IntegrityError.
        """
        cc = None
        try:
            cc = bill.purchase_order.requisition.requisition_no.cost_center
        except Exception:
            cc = None
        if cc is None:
            line = bill.line_items.filter(grn_line__isnull=False).select_related('grn_line__grn__warehouse').first()
            cc = getattr(getattr(getattr(line, 'grn_line', None), 'grn', None), 'warehouse', None)
            cc = getattr(cc, 'cost_center', None)
        if cc is None:
            from django.db.models import Q
            from cost_center.models import CostCenter
            cc = CostCenter.objects.filter(
                Q(cost_center_type__company=bill.company) | Q(company=bill.company)
            ).order_by('id').first()
        if cc is None:
            raise ValidationError(
                'No cost center available to post the Vendor Bill journal. '
                'Set a cost center on the source requisition or configure one for the company.'
            )
        return cc

    def _get_accounting_config(self, bill):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        try:
            return ProcurementAccountingConfig.objects.select_related(
                'default_ap_account', 'grni_ap_account', 'input_vat_account',
                'ait_payable_account', 'purchase_price_variance_account', 'vendor_bill_journal',
                'other_po_charges_account',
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

    def _get_supplier_subsidiary(self, supplier, company=None):
        """
        Return the supplier SubsidiaryEntity, creating it if missing so the AP line is
        always sub-ledger tagged. Company-scoped when available.
        """
        if not supplier:
            return None
        from accounting.subsidiary_ledger_management.models import (
            SubsidiaryEntity, SubsidiaryEntityType,
        )
        from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
            ResolversAndValidators,
        )
        try:
            ct = ContentType.objects.get_for_model(supplier.__class__)
            # SUPPLIER only: the same vendor may also be registered as a customer.
            qs = SubsidiaryEntity.objects.filter(
                content_type=ct, object_id=str(supplier.pk), entity_type=SubsidiaryEntityType.SUPPLIER)
            if company is not None:
                qs = qs.filter(company=company)
            existing = qs.first()
            if existing:
                return existing
            if company is None:
                return None
            return ResolversAndValidators().resolve_subsidiary_entity(
                company=company,
                entity_type=SubsidiaryEntityType.SUPPLIER,
                obj=supplier,
                display_name=getattr(supplier, 'supplier_name', '') or str(supplier),
            )
        except Exception:
            return None
