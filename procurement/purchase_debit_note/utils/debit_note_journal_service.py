"""
Debit Note Journal Posting Service
==================================
Posts the GL journal for a supplier Debit Note (purchase return / price adjustment / scrap).

Return / price adjustment (split per line by debit_note_split):
    Dr  GR-IR clearing                 goods not yet billed      (supplier tagged)
    Dr  Accounts Payable               goods already billed, net (supplier tagged)
    Dr  AIT payable                    AIT released on the billed goods
    Dr/Cr Rejected-goods loss / PPV    stock value the supplier does not refund
        Cr  Input VAT                  VAT reclaimed on the billed goods
        Cr  Inventory (per category)   stock value withdrawn / written down (always the
                                       category's inventory account, matching the stock ledger)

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
from accounting.journal.util_funcs.system_voucher_workflow import submit_system_voucher

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class DebitNoteJournalPostingService:
    """Stateless service. Call post_debit_note_journal() inside @transaction.atomic."""

    def post_debit_note_journal(self, debit_note, line_values: dict, splits: dict = None):
        """
        Build and submit the Debit Note journal.

        Args:
            debit_note: ProcurementDebitNote
            line_values: {str(debit_note_line.pk): Decimal value_base} — the actual
                         base-currency value moved in stock per line (keeps GL and inventory
                         exactly in step).
            splits: {str(debit_note_line.pk): debit_note_split.split_debit_note_line(...)} for
                    a supplier claim; ignored for scrap.

        Returns: (JournalEntry, total_amount)
        """
        from collections import defaultdict as _dd
        from accounting.models import Account
        from procurement.purchase_debit_note.models import DebitNoteReasonType

        po = debit_note.purchase_order
        # An employee-settled purchase has no payable and no bill, so there is
        # nothing to split a claim between: the whole claim goes to the buyer.
        is_employee_settled = po is not None and po.is_employee_settled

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
        splits = splits or {}

        # Credit side grouped by item-category inventory account
        category_amounts = defaultdict(Decimal)
        total_amount = _ZERO
        clearing = ap = variance = _ZERO
        vat_by_account = _dd(Decimal)
        ait_by_account = _dd(Decimal)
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

            if not is_scrap and not is_employee_settled:
                split = splits.get(str(line.pk))
                if split is None:
                    raise ValidationError(f'Debit Note line {line.line_no} was not split for posting.')
                clearing += split['clearing']
                ap += split['ap']
                variance += split['variance']
                for credit in split['bill_credits']:
                    vat_by_account[credit.get('vat_account') or config.input_vat_account_id] += Decimal(credit['vat_base'])
                    ait_by_account[credit.get('ait_account') or config.ait_payable_account_id] += Decimal(credit['ait_base'])

        if total_amount <= _ZERO:
            raise ValidationError(
                f'Debit Note {debit_note.debit_note_no} has no value to post.'
            )

        lines_data = []
        if is_employee_settled and not is_scrap:
            # The shops were paid cash, so there is nothing to claw back from a
            # payable. The buyer takes the goods back to the shop and recovers the
            # money, so the claim is debited to their account and the input VAT
            # claimed on those goods is reversed with it.
            if not config.employee_purchase_account_id:
                raise ValidationError(
                    'No employee purchase account configured in Procurement Accounting Config; '
                    'an employee-settled rejection cannot be posted.'
                )
            subsidiary = self._get_employee_subsidiary(debit_note, po)
            vat_total = self._employee_vat_share(debit_note, line_values)
            if vat_total > _ZERO and not config.input_vat_account_id:
                raise ValidationError(
                    'The returned goods carry VAT but no input VAT account is configured.'
                )
            lines_data.append({
                'account': config.employee_purchase_account,
                'description': (
                    f'Recoverable from {getattr(supplier, "supplier_name", "shop")} — '
                    f'{debit_note.debit_note_no}'
                ),
                'debit': total_amount + vat_total,
                'credit': _ZERO,
                'subsidiary_entity': subsidiary,
            })
            if vat_total > _ZERO:
                lines_data.append({
                    'account': config.input_vat_account,
                    'description': f'Input VAT reversed on returned local purchase — {debit_note.debit_note_no}',
                    'debit': _ZERO,
                    'credit': vat_total,
                })
        elif is_scrap:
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
            subsidiary = self._get_supplier_subsidiary(supplier)
            po_no = debit_note.purchase_order.po_no
            if clearing > _ZERO:
                lines_data.append({
                    'account': config.default_ap_account,
                    'description': f'GR-IR relieved (goods not yet billed) — {debit_note.debit_note_no} | {po_no}',
                    'debit': clearing, 'credit': _ZERO, 'subsidiary_entity': subsidiary,
                })
            if ap > _ZERO:
                lines_data += self._ap_lines(debit_note, splits, ap, config, subsidiary)
            for account_id, amount in ait_by_account.items():
                if amount > _ZERO:
                    if not account_id:
                        raise ValidationError('No AIT payable account configured to release withheld AIT.')
                    lines_data.append({
                        'account': Account.objects.get(pk=account_id),
                        'description': f'AIT released on returned/adjusted billed goods — {debit_note.debit_note_no}',
                        'debit': amount, 'credit': _ZERO,
                    })
            for account_id, amount in vat_by_account.items():
                if amount > _ZERO:
                    if not account_id:
                        raise ValidationError('No input VAT account configured to reclaim VAT.')
                    lines_data.append({
                        'account': Account.objects.get(pk=account_id),
                        'description': f'Input VAT reversed on returned/adjusted billed goods — {debit_note.debit_note_no}',
                        'debit': _ZERO, 'credit': amount,
                    })
            if variance != _ZERO:
                variance_account = config.rejected_goods_loss_account or config.purchase_price_variance_account
                if not variance_account:
                    raise ValidationError(
                        'Part of the stock value is not recoverable from the supplier; set the '
                        'rejected goods loss (or purchase price variance) account.'
                    )
                lines_data.append({
                    'account': variance_account,
                    'description': f'Stock value not refunded by supplier — {debit_note.debit_note_no}',
                    'debit': variance if variance > _ZERO else _ZERO,
                    'credit': -variance if variance < _ZERO else _ZERO,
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

    def _get_employee_subsidiary(self, debit_note, po):
        """The buyer's sub-ledger party, strictly — the account requires the tag."""
        from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
            get_employee_subsidiary,
        )
        if not po.settlement_employee_id:
            raise ValidationError(
                f'Purchase {po.po_no} names no purchasing employee, so this rejection '
                'cannot be attributed.'
            )
        return get_employee_subsidiary(debit_note.company, po.settlement_employee)

    @staticmethod
    def _employee_vat_share(debit_note, line_values):
        """VAT to reverse on what is going back, pro-rata on the PO line's own gross.

        A quantity return and a price adjustment both reduce what was bought, so
        both carry their share of the VAT claimed when the receipt posted.
        """
        total = _ZERO
        for line in debit_note.line_items.select_related(
            'grn_line__po_line_item',
        ).all():
            amount = line_values.get(str(line.pk))
            if amount is None:
                amount = line.line_total or _ZERO
            amount = Decimal(amount)
            if amount <= _ZERO:
                continue
            grn_line = line.grn_line
            po_line = grn_line.po_line_item if grn_line is not None else None
            if po_line is None or not po_line.value_added_tax_amount:
                continue
            gross = (po_line.ordered_quantity or _ZERO) * (po_line.unit_price or _ZERO)
            if gross <= _ZERO:
                continue
            rate = (po_line.purchase_order.exchange_rate or Decimal('1'))
            total += (po_line.value_added_tax_amount * amount / (gross * rate) * rate)
        return total.quantize(_THREE, rounding=ROUND_HALF_UP)

    def _credit_account(self, line, config):
        # Always the inventory account the goods sit in: the stock ledger removes them at this
        # value, so crediting any other account (the old purchase_returns_account override)
        # left the inventory GL higher than the stock it represents.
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
            is_system_generated=True,
            system_source='DEBIT_NOTE',
            external_model_content_type=ct,
            external_id=str(debit_note.pk),
        )
        # JournalLine.cost_center is NOT NULL — the same dimension the GRN voucher used.
        cost_center = self._resolve_cost_center(debit_note)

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
        submit_system_voucher(entry, document=debit_note)
        return entry

    @staticmethod
    def _resolve_cost_center(debit_note):
        """The receipt's cost center (source requisition, else warehouse), else the company's first."""
        from inventory_management.manage_material_recieve.utils.grn_journal_posting_service import (
            GRNJournalPostingService,
        )
        cc = None
        if debit_note.grn_id:
            cc = GRNJournalPostingService()._resolve_cost_center(debit_note.grn)
        if cc is None:
            from cost_center.models import CostCenter
            cc = CostCenter.objects.filter(
                cost_center_type__company=debit_note.company).order_by('id').first()
        if cc is None:
            raise ValidationError(
                'No cost center available to post the Debit Note voucher. Set a cost center on '
                'the source requisition or the warehouse.'
            )
        return cc

    def _get_accounting_config(self, debit_note):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        try:
            return ProcurementAccountingConfig.objects.select_related(
                'default_ap_account', 'debit_note_journal', 'default_grn_journal',
                'rejected_goods_loss_account', 'grni_ap_account',
                'purchase_price_variance_account',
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

    @staticmethod
    def _ap_lines(debit_note, splits, ap, config, subsidiary):
        """
        Supplier credit on billed goods, one line per AP account the credited bills sit in: each bill
        is relieved where it was credited (``bill.ap_account`` — an inter-company bill credits Due-to,
        not trade AP); a bill without one falls back to ``grni_ap_account``. The lines sum to ``ap``.
        """
        from procurement.vendor_bill.models import VendorBill
        credits = [c for s in splits.values() for c in s['bill_credits']]
        bills = {str(b.pk): b for b in VendorBill.objects.filter(
            pk__in={c['vendor_bill'] for c in credits}).select_related('ap_account')}
        by_account, numbers, order = {}, {}, []
        for credit in credits:
            bill = bills.get(str(credit['vendor_bill']))
            account = (bill.ap_account if bill and bill.ap_account_id else None) or config.grni_ap_account
            if account is None:
                raise ValidationError('No supplier AP account (grni_ap_account) configured for billed goods.')
            if account.pk not in by_account:
                by_account[account.pk], numbers[account.pk] = [account, _ZERO], set()
                order.append(account.pk)
            by_account[account.pk][1] += Decimal(credit['amount_base'])
            numbers[account.pk].add(credit['bill_no'])
        if not order:      # no bill credits recorded: everything to trade AP, as before
            if not config.grni_ap_account_id:
                raise ValidationError('No supplier AP account (grni_ap_account) configured for billed goods.')
            by_account[None], numbers[None], order = [config.grni_ap_account, ap], set(), [None]
        # Rounding residue (ap is the quantised total) lands on the first line.
        by_account[order[0]][1] += ap - sum((by_account[k][1] for k in order), _ZERO)
        return [{
            'account': by_account[k][0],
            'description': (f'Supplier credit on billed goods ({", ".join(sorted(numbers[k]))}) — '
                            f'{debit_note.debit_note_no}'),
            'debit': by_account[k][1], 'credit': _ZERO, 'subsidiary_entity': subsidiary,
        } for k in order if by_account[k][1]]

    def _get_supplier_subsidiary(self, supplier):
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
        try:
            ct = ContentType.objects.get_for_model(supplier.__class__)
            return SubsidiaryEntity.objects.filter(
                content_type=ct, object_id=str(supplier.pk),
            ).first()
        except Exception:
            return None
