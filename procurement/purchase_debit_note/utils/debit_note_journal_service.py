"""
Debit Note Journal Posting Service
==================================
Posts the GL journal for a supplier Debit Note (purchase return / scrap).

Return / price-adjustment:
    Dr  Accounts Payable               (supplier SubsidiaryEntity tagged)
    Cr  Inventory (per item category)  [or purchase_returns_account override]

Scrap (no supplier claim):
    Dr  Rejected-goods loss account    (expense)
    Cr  Inventory (per item category)

Mirrors GRNJournalPostingService._build_and_post_entry().
"""

from decimal import Decimal, ROUND_HALF_UP
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class DebitNoteJournalPostingService:
    """Stateless service. Call post_debit_note_journal() inside @transaction.atomic."""

    def post_debit_note_journal(self, debit_note, line_values: dict):
        """
        Build and post the Debit Note journal.

        Args:
            debit_note: ProcurementDebitNote
            line_values: {str(debit_note_line.pk): Decimal value_base} — the actual
                         base-currency value withdrawn from stock per line (keeps GL
                         and inventory exactly in step).

        Returns: (JournalEntry, total_amount)
        """
        from procurement.purchase_debit_note.models import DebitNoteReasonType

        config = self._get_accounting_config(debit_note)
        journal = config.debit_note_journal or config.default_grn_journal
        if not journal:
            raise ValidationError(
                'No Debit Note journal configured. Set debit_note_journal (or '
                'default_grn_journal) on the Procurement Accounting Config.'
            )

        period = self._get_open_period(debit_note)
        currency = self._get_base_currency(debit_note)
        supplier = debit_note.supplier
        is_scrap = debit_note.reason_type == DebitNoteReasonType.SCRAP

        # Credit side grouped by item-category inventory account
        category_amounts = defaultdict(Decimal)
        total_amount = _ZERO
        for line in debit_note.line_items.select_related(
            'item__sub_category__category',
        ).all():
            amount = line_values.get(str(line.pk))
            if amount is None:
                amount = line.line_total or _ZERO
            amount = Decimal(amount).quantize(_THREE, rounding=ROUND_HALF_UP)
            if amount <= _ZERO:
                continue

            credit_account = self._credit_account(line, config)
            category_amounts[credit_account] += amount
            total_amount += amount

        if total_amount <= _ZERO:
            raise ValidationError(
                f'Debit Note {debit_note.debit_note_no} has no value to post.'
            )

        lines_data = []
        if is_scrap:
            # Dr loss account
            loss_account = config.rejected_goods_loss_account
            if not loss_account:
                raise ValidationError(
                    'No rejected_goods_loss_account configured for scrap write-off.'
                )
            lines_data.append({
                'account': loss_account,
                'description': f'Rejected goods scrapped — {debit_note.debit_note_no}',
                'debit': total_amount,
                'credit': _ZERO,
            })
        else:
            # Dr AP (supplier tagged)
            lines_data.append({
                'account': config.default_ap_account,
                'description': (
                    f'Debit Note to {getattr(supplier, "supplier_name", "Supplier")} — '
                    f'{debit_note.purchase_order.po_no}'
                ),
                'debit': total_amount,
                'credit': _ZERO,
                'subsidiary_entity': self._get_supplier_subsidiary(supplier),
            })

        # Cr inventory / returns (one line per credit account)
        for account, amount in category_amounts.items():
            lines_data.append({
                'account': account,
                'description': f'{getattr(account, "name", "Inventory")} — {debit_note.debit_note_no}',
                'debit': _ZERO,
                'credit': amount,
            })

        entry = self._build_and_post_entry(
            journal=journal,
            debit_note=debit_note,
            period=period,
            currency=currency,
            narration=(
                f'Debit Note — {debit_note.debit_note_no} | '
                f'Supplier: {getattr(supplier, "supplier_name", "")}'
            ),
            reference=debit_note.debit_note_no,
            lines_data=lines_data,
        )
        return entry, total_amount

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _credit_account(self, line, config):
        if config.purchase_returns_account_id:
            return config.purchase_returns_account
        category = line.item.sub_category.category
        if not category.inventory_account_id:
            raise ValidationError(
                f'Item category "{category.name}" has no inventory account configured.'
            )
        return category.inventory_account

    def _build_and_post_entry(self, journal, debit_note, period, currency,
                              narration, reference, lines_data):
        from procurement.purchase_debit_note.models import ProcurementDebitNote

        ct = ContentType.objects.get_for_model(ProcurementDebitNote)
        entry = JournalEntry.objects.create(
            company=debit_note.company,
            journal=journal,
            date=debit_note.created_at.date() if debit_note.created_at else period.start_date,
            period=period,
            currency=currency,
            narration=narration,
            reference=reference,
            status='SUBMITTED',
            external_model_content_type=ct,
            external_id=str(debit_note.pk),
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

    def _get_accounting_config(self, debit_note):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        try:
            return ProcurementAccountingConfig.objects.select_related(
                'default_ap_account', 'debit_note_journal', 'default_grn_journal',
                'purchase_returns_account', 'rejected_goods_loss_account',
            ).get(company=debit_note.company)
        except ProcurementAccountingConfig.DoesNotExist:
            raise ValidationError(
                'No Procurement Accounting Config found for the debit note company.'
            )

    def _get_open_period(self, debit_note):
        post_date = debit_note.created_at.date() if debit_note.created_at else None
        qs = FiscalPeriod.objects.filter(
            fiscal_year__company=debit_note.company,
            status='OPEN',
        )
        if post_date:
            qs = qs.filter(start_date__lte=post_date, end_date__gte=post_date)
        period = qs.first()
        if not period:
            raise ValidationError(
                'No OPEN fiscal period found for the debit note posting date.'
            )
        return period

    def _get_base_currency(self, debit_note):
        from accounting.models import CompanyAccountingConfig
        try:
            config = CompanyAccountingConfig.objects.select_related('currency').get(
                company__reference_id=debit_note.company.reference_id
            )
            return config.currency
        except Exception:
            raise ValidationError('Could not determine base currency from accounting config.')

    def _get_supplier_subsidiary(self, supplier):
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
        try:
            ct = ContentType.objects.get_for_model(supplier.__class__)
            return SubsidiaryEntity.objects.filter(
                content_type=ct, object_id=str(supplier.pk),
            ).first()
        except Exception:
            return None
