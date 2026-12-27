"""
Vendor Adjustment lifecycle — uses a supplier's advances / AP credits against their posted bills.

  DRAFT → SUBMITTED → APPROVED → POSTED (→ REVERSED), plus REJECTED / CANCELLED.

Maker-checker: the dynamic signatory chain when one is configured for Vendor Adjustment,
otherwise a checker other than the submitter approves (mirrors PaymentService).

Voucher on POST (base currency; AP and advance lines tagged to the supplier):

  ADVANCE line   Dr AP                [bill's AP cost center]   ap_settled × bill rate
                 Dr AIT payable       [bill's AP cost center]   ait_released × bill rate
                     Cr Supplier Advance [advance cost center]  amount × advance rate
  AP_CREDIT line Dr AP [bill cc] / Cr AP [credit cc]            only when the cost centers or rates
                                                                differ; otherwise nothing moves
  rate difference → realized FX gain / loss (TreasuryAccountingConfig)

AIT split: an advance paid with AIT withheld already paid the supplier's tax on its value. Used on
a bill that also withheld AIT, it covers that bill's AIT for the part it pays:
    ait_released = amount × bill AIT ÷ (bill total payable + bill AIT)
capped by the AIT still unreleased on both the advance and the bill. The bill's open amount drops
by ap_settled = amount − ait_released.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from procurement.vendor_advance.models import (
    VendorAdvance, VendorAdjustment, VendorAdjustmentLine, VendorAdjustmentStatusHistory,
    AdjustmentStatus, VendorCreditKind, VendorCreditStatus,
)
from procurement.vendor_advance.utils.vendor_advance_service import (
    VendorAdvanceService, credit_fits_bill, bill_projects, LIVE_CREDIT_STATUSES,
)

_ZERO = Decimal('0')
_Q3 = Decimal('0.001')


def q3(value):
    return (value or _ZERO).quantize(_Q3, rounding=ROUND_HALF_UP)


class VendorAdjustmentService:

    def __init__(self):
        self._credits = VendorAdvanceService()

    # ── helpers ──────────────────────────────────────────────────────────────
    @staticmethod
    def _history(adjustment, frm, to, note, employee):
        VendorAdjustmentStatusHistory.objects.create(
            adjustment=adjustment, from_status=frm, to_status=to, action_note=note or '', acted_by=employee)

    @staticmethod
    def _released_on_bill(bill, exclude_adjustment_id=None, posted_only=False):
        """
        Bill AIT already released by posted adjustment lines — plus, while planning, by other
        in-flight ones (so two drafts cannot both claim the same AIT).
        """
        from procurement.vendor_advance.models import IN_FLIGHT_ADJUSTMENT_STATUSES
        statuses = (AdjustmentStatus.POSTED,) if posted_only else (
            (AdjustmentStatus.POSTED,) + tuple(IN_FLIGHT_ADJUSTMENT_STATUSES))
        qs = VendorAdjustmentLine.objects.filter(vendor_bill=bill, adjustment__status__in=statuses)
        if exclude_adjustment_id:
            qs = qs.exclude(adjustment_id=exclude_adjustment_id)
        return qs.aggregate(s=Sum('ait_released'))['s'] or _ZERO

    def split(self, credit, bill, amount, exclude_adjustment_id=None, posted_only=False,
              earlier_bill_release=_ZERO, earlier_credit_release=_ZERO):
        """
        (ait_released, ap_settled) for using ``amount`` of ``credit`` on ``bill``. The ``earlier_*``
        arguments carry AIT already released by earlier lines of the same document.
        """
        amount = q3(amount)
        bill_ait = bill.ait_amount or _ZERO
        if credit.kind != VendorCreditKind.ADVANCE or (credit.ait_withheld or _ZERO) <= _ZERO or bill_ait <= _ZERO:
            return _ZERO, amount
        basis = (bill.total_payable or _ZERO) + bill_ait
        share = q3(amount * bill_ait / basis) if basis > _ZERO else _ZERO
        credit_left = max(_ZERO, (credit.ait_withheld or _ZERO) - (credit.ait_released or _ZERO)
                          - earlier_credit_release)
        bill_left = max(_ZERO, bill_ait - self._released_on_bill(bill, exclude_adjustment_id, posted_only)
                        - earlier_bill_release)
        ait = min(share, credit_left, bill_left)
        return ait, amount - ait

    # ── create / edit ────────────────────────────────────────────────────────
    @transaction.atomic
    def create(self, payload, employee=None, *, system_suggested=False, suggested_for_bill=None):
        from supplier_management.models import Vendor
        supplier = Vendor.objects.get(pk=payload['supplier'])
        adjustment = VendorAdjustment.objects.create(
            company=supplier.company, supplier=supplier,
            adjustment_date=payload.get('adjustment_date') or timezone.localdate(),
            narration=payload.get('narration', ''), status=AdjustmentStatus.DRAFT,
            is_system_suggested=system_suggested, suggested_for_bill=suggested_for_bill,
            created_by=employee,
        )
        self._write_lines(adjustment, payload.get('lines') or [])
        self.validate(adjustment)
        self._history(adjustment, AdjustmentStatus.DRAFT, AdjustmentStatus.DRAFT,
                      'Suggested by the system' if system_suggested else 'Created', employee)
        return adjustment

    @transaction.atomic
    def update(self, adjustment, payload, employee=None):
        adjustment = VendorAdjustment.objects.select_for_update().get(pk=adjustment.pk)
        if adjustment.status != AdjustmentStatus.DRAFT:
            raise ValidationError('Only DRAFT adjustments can be edited.')
        if 'adjustment_date' in payload and payload['adjustment_date']:
            adjustment.adjustment_date = payload['adjustment_date']
        if 'narration' in payload:
            adjustment.narration = payload.get('narration') or ''
        adjustment.save()
        if 'lines' in payload:
            adjustment.lines.all().delete()
            self._write_lines(adjustment, payload.get('lines') or [])
        self.validate(adjustment)
        self._history(adjustment, AdjustmentStatus.DRAFT, AdjustmentStatus.DRAFT, 'Edited', employee)
        return adjustment

    def _write_lines(self, adjustment, rows):
        from procurement.vendor_bill.models import VendorBill
        by_bill, by_credit = {}, {}
        for seq, row in enumerate(rows, start=1):
            if not row.get('advance') or not row.get('vendor_bill'):
                raise ValidationError('Each line needs an advance (credit) and a vendor_bill.')
            amount = q3(Decimal(str(row.get('amount') or '0')))
            if amount <= _ZERO:
                raise ValidationError('Each line amount must be greater than zero.')
            credit = VendorAdvance.objects.get(pk=row['advance'])
            bill = VendorBill.objects.get(pk=row['vendor_bill'])
            ait, ap = self.split(credit, bill, amount, exclude_adjustment_id=adjustment.pk,
                                 earlier_bill_release=by_bill.get(str(bill.pk), _ZERO),
                                 earlier_credit_release=by_credit.get(str(credit.pk), _ZERO))
            by_bill[str(bill.pk)] = by_bill.get(str(bill.pk), _ZERO) + ait
            by_credit[str(credit.pk)] = by_credit.get(str(credit.pk), _ZERO) + ait
            VendorAdjustmentLine.objects.create(
                adjustment=adjustment, sequence=seq, advance=credit, vendor_bill=bill,
                amount=amount, ait_released=ait, ap_settled=ap)

    # ── validation ───────────────────────────────────────────────────────────
    def validate(self, adjustment, *, at_posting=False):
        """
        Scope, amounts and reservations. At posting, other in-flight documents are not counted
        (they were checked when this one was submitted); the locked balances are.
        """
        from procurement.vendor_bill.models import BillStatus
        from accounting.payment_management.utils.ap_settlement_service import APSettlementService
        lines = list(adjustment.lines.select_related('advance__purchase_order', 'vendor_bill'))
        if not lines:
            raise ValidationError('Add at least one line (a credit used against a bill).')
        per_credit, per_bill, credits, bills = {}, {}, {}, {}
        projects_cache = {}
        for line in lines:
            credit, bill = line.advance, line.vendor_bill
            if str(credit.supplier_id) != str(adjustment.supplier_id) or str(bill.supplier_id) != str(adjustment.supplier_id):
                raise ValidationError('Every credit and bill on an adjustment must belong to its supplier.')
            if credit.status not in LIVE_CREDIT_STATUSES:
                raise ValidationError(f'{credit.advance_no} is {credit.get_status_display()} and cannot be used.')
            if bill.status != BillStatus.POSTED:
                raise ValidationError(f'Vendor bill {bill.bill_no} is {bill.get_status_display()}; only a posted bill can be settled.')
            projects = projects_cache.setdefault(str(bill.pk), bill_projects(bill))
            problem = credit_fits_bill(credit, bill, projects)
            if problem:
                raise ValidationError(problem)
            credits[str(credit.pk)] = credit
            bills[str(bill.pk)] = bill
            per_credit[str(credit.pk)] = per_credit.get(str(credit.pk), _ZERO) + line.amount
            per_bill[str(bill.pk)] = per_bill.get(str(bill.pk), _ZERO) + line.ap_settled

        for credit_id, amount in per_credit.items():
            credit = credits[credit_id]
            limit = credit.balance if at_posting else self._credits.available(credit, exclude_adjustment_id=adjustment.pk)
            if amount > limit:
                raise ValidationError(
                    f'{credit.advance_no} has {limit} available; this adjustment uses {amount}.')

        reserved = {} if at_posting else APSettlementService.reservations(
            per_bill.keys(), exclude_adjustment_id=adjustment.pk)
        for bill_id, amount in per_bill.items():
            bill = bills[bill_id]
            held = reserved.get(bill_id, {}).get('amount', _ZERO)
            limit = max(_ZERO, bill.open_amount - held)
            if amount > limit:
                docs = ', '.join(reserved.get(bill_id, {}).get('payments', []))
                raise ValidationError(
                    f'Vendor bill {bill.bill_no} has {limit} left to settle'
                    + (f' ({held} is held by {docs})' if held else '')
                    + f'; this adjustment settles {amount}.')

    # ── signatory wiring (same pattern as PaymentService) ────────────────────
    @staticmethod
    def _has_signatory_chain(adjustment):
        from django.contrib.contenttypes.models import ContentType
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        ct = ContentType.objects.get_for_model(adjustment)
        return ERPSignatoryApproval.objects.filter(task_content_type=ct, task_object_id=str(adjustment.pk)).exists()

    @staticmethod
    def _initialize_signatory_chain(adjustment, request):
        from django.contrib.contenttypes.models import ContentType
        from django.utils.text import capfirst
        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        ct = ContentType.objects.get_for_model(adjustment)
        engine = ERPSignatoryEngine.objects.filter(company=adjustment.company, task_content_type=ct,
            is_active=True, location__isnull=True).first()
        # An adjustment already under a chain restarts it even when its engine has been paused:
        # its old rows rule out maker-checker, so without a new round nobody could act on it.
        has_chain = VendorAdjustmentService._has_signatory_chain(adjustment)
        if request is None or (engine is None and not has_chain):
            return
        if has_chain:
            reset, message = ERPSignatoryApproval.reset_all_approvals(adjustment)
            if not reset:
                raise ValidationError(message)
            model_name = capfirst(ct.model_class()._meta.verbose_name)
            ERPSignatoryApproval.notify_current_layer(
                adjustment, f"Approval Required for {model_name}.", f"{model_name} requires approval.", model_name)
        else:
            ERPSignatoryApprovalUtils(request).create_approvals_for_task({
                'signatory_engine_id': engine.pk, 'task_object_id': adjustment.pk, 'model_name': 'VendorAdjustment',
            })

    # ── transitions ──────────────────────────────────────────────────────────
    @transaction.atomic
    def submit(self, adjustment, employee=None, request=None):
        if adjustment.status != AdjustmentStatus.DRAFT:
            raise ValidationError('Only DRAFT adjustments can be submitted.')
        self.validate(adjustment)
        adjustment.status = AdjustmentStatus.SUBMITTED
        adjustment.submitted_by = employee
        adjustment.save(update_fields=['status', 'submitted_by'])
        self._history(adjustment, AdjustmentStatus.DRAFT, AdjustmentStatus.SUBMITTED, 'Submitted', employee)
        self._initialize_signatory_chain(adjustment, request)
        return adjustment

    @transaction.atomic
    def approve(self, adjustment, employee=None):
        if adjustment.status != AdjustmentStatus.SUBMITTED:
            raise ValidationError('Only SUBMITTED adjustments can be approved.')
        if self._has_signatory_chain(adjustment):
            raise ValidationError('This adjustment is under signatory approval — approve it through the signatory workflow.')
        if employee and adjustment.submitted_by_id and str(employee.pk) == str(adjustment.submitted_by_id):
            raise ValidationError('Maker-checker violation: approver must differ from submitter.')
        adjustment.status = AdjustmentStatus.APPROVED
        adjustment.approved_by = employee
        adjustment.save(update_fields=['status', 'approved_by'])
        self._history(adjustment, AdjustmentStatus.SUBMITTED, AdjustmentStatus.APPROVED, 'Approved', employee)
        return adjustment

    @transaction.atomic
    def reject(self, adjustment, reason, employee=None):
        if adjustment.status not in (AdjustmentStatus.SUBMITTED, AdjustmentStatus.APPROVED):
            raise ValidationError('Only SUBMITTED/APPROVED adjustments can be rejected.')
        if self._has_signatory_chain(adjustment):
            raise ValidationError('This adjustment is under signatory approval — reject it through the signatory workflow.')
        if not reason:
            raise ValidationError('A rejection reason is required.')
        frm = adjustment.status
        adjustment.status = AdjustmentStatus.REJECTED
        adjustment.rejection_reason = reason
        adjustment.save(update_fields=['status', 'rejection_reason'])
        self._history(adjustment, frm, AdjustmentStatus.REJECTED, reason, employee)
        return adjustment

    @transaction.atomic
    def cancel(self, adjustment, reason='', employee=None):
        if adjustment.status not in IN_FLIGHT:
            raise ValidationError('Only DRAFT/SUBMITTED/APPROVED adjustments can be cancelled.')
        frm = adjustment.status
        adjustment.status = AdjustmentStatus.CANCELLED
        adjustment.save(update_fields=['status'])
        self._history(adjustment, frm, AdjustmentStatus.CANCELLED, reason or 'Cancelled', employee)
        return adjustment

    @transaction.atomic
    def post(self, adjustment, employee=None):
        from procurement.vendor_bill.models import VendorBill
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        from accounting.payment_management.utils.ap_settlement_service import APSettlementService

        adjustment = VendorAdjustment.objects.select_for_update().get(pk=adjustment.pk)
        if adjustment.status != AdjustmentStatus.APPROVED:
            raise ValidationError('Only APPROVED adjustments can be posted.')
        lines = list(adjustment.lines.order_by('sequence', 'id'))
        # Lock in a fixed order (credits, then bills, by id) so concurrent documents never deadlock.
        credit_ids = sorted({str(l.advance_id) for l in lines})
        bill_ids = sorted({str(l.vendor_bill_id) for l in lines})
        credits = {str(c.pk): c for c in VendorAdvance.objects.select_for_update().filter(pk__in=credit_ids).order_by('pk')}
        bills = {str(b.pk): b for b in VendorBill.objects.select_for_update().filter(pk__in=bill_ids).order_by('pk')}
        for line in lines:  # validate against the locked rows
            line.advance = credits[str(line.advance_id)]
            line.vendor_bill = bills[str(line.vendor_bill_id)]
        # Re-split with the locked balances (AIT caps may have moved since the draft).
        by_bill, by_credit = {}, {}
        for line in lines:
            ait, ap = self.split(line.advance, line.vendor_bill, line.amount,
                                 exclude_adjustment_id=adjustment.pk, posted_only=True,
                                 earlier_bill_release=by_bill.get(str(line.vendor_bill_id), _ZERO),
                                 earlier_credit_release=by_credit.get(str(line.advance_id), _ZERO))
            by_bill[str(line.vendor_bill_id)] = by_bill.get(str(line.vendor_bill_id), _ZERO) + ait
            by_credit[str(line.advance_id)] = by_credit.get(str(line.advance_id), _ZERO) + ait
            if (ait, ap) != (line.ait_released, line.ap_settled):
                line.ait_released, line.ap_settled = ait, ap
                line.save(update_fields=['ait_released', 'ap_settled'])
        self.validate(adjustment, at_posting=True)

        entry = self._post_voucher(adjustment, lines)

        for line in lines:
            credit, bill = line.advance, line.vendor_bill
            credit.adjusted_amount = (credit.adjusted_amount or _ZERO) + line.amount
            credit.ait_released = (credit.ait_released or _ZERO) + line.ait_released
            credit.save(update_fields=['adjusted_amount', 'ait_released'])
            credit.refresh_status()
            bill.advance_adjusted_amount = (bill.advance_adjusted_amount or _ZERO) + line.ap_settled
            bill.save(update_fields=['advance_adjusted_amount'])
        for bill in bills.values():
            VendorBillService.refresh_payment_status(bill)
            APSettlementService.sync_payables_from_bill(bill)

        adjustment.status = AdjustmentStatus.POSTED
        adjustment.journal_entry = entry
        adjustment.posted_at = timezone.now()
        adjustment.save(update_fields=['status', 'journal_entry', 'posted_at'])
        self._history(adjustment, AdjustmentStatus.APPROVED, AdjustmentStatus.POSTED, 'Posted', employee)
        return adjustment

    @transaction.atomic
    def reverse(self, adjustment, reversal_date=None, reason='', employee=None):
        from procurement.vendor_bill.models import VendorBill
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        from accounting.payment_management.utils.ap_settlement_service import APSettlementService
        from accounting.journal.posting_engine import PostingEngine

        adjustment = VendorAdjustment.objects.select_for_update().get(pk=adjustment.pk)
        if adjustment.status != AdjustmentStatus.POSTED:
            raise ValidationError('Only POSTED adjustments can be reversed.')
        if not reason:
            raise ValidationError('A reversal reason is required.')
        lines = list(adjustment.lines.all())
        credits = {str(c.pk): c for c in VendorAdvance.objects.select_for_update().filter(
            pk__in=sorted({str(l.advance_id) for l in lines})).order_by('pk')}
        bills = {str(b.pk): b for b in VendorBill.objects.select_for_update().filter(
            pk__in=sorted({str(l.vendor_bill_id) for l in lines})).order_by('pk')}

        if adjustment.journal_entry_id:
            adjustment.reversal_entry = PostingEngine().reverse_entry(
                adjustment.journal_entry, reversal_date or timezone.localdate(),
                f'Reversal of Vendor Adjustment {adjustment.adjustment_no}: {reason}')
        for line in lines:
            credit, bill = credits[str(line.advance_id)], bills[str(line.vendor_bill_id)]
            credit.adjusted_amount = max(_ZERO, (credit.adjusted_amount or _ZERO) - line.amount)
            credit.ait_released = max(_ZERO, (credit.ait_released or _ZERO) - line.ait_released)
            credit.save(update_fields=['adjusted_amount', 'ait_released'])
            credit.refresh_status()
            bill.advance_adjusted_amount = max(_ZERO, (bill.advance_adjusted_amount or _ZERO) - line.ap_settled)
            bill.save(update_fields=['advance_adjusted_amount'])
        for bill in bills.values():
            VendorBillService.refresh_payment_status(bill)
            APSettlementService.sync_payables_from_bill(bill)

        adjustment.status = AdjustmentStatus.REVERSED
        adjustment.reversed_at = timezone.now()
        adjustment.save(update_fields=['status', 'reversal_entry', 'reversed_at'])
        self._history(adjustment, AdjustmentStatus.POSTED, AdjustmentStatus.REVERSED, reason, employee)
        return adjustment

    # ── voucher ──────────────────────────────────────────────────────────────
    def _post_voucher(self, adjustment, lines):
        """Build + post the adjustment voucher. Returns None when nothing moves in the GL."""
        from django.contrib.contenttypes.models import ContentType
        from accounting.models import JournalEntry, JournalLine, FiscalPeriod
        from accounting.journal.posting_engine import PostingEngine
        from accounting.bank_management.utils.config_resolver import get_treasury_config, get_default_cost_center
        from accounting.bank_management.utils.posting_common import finalize_posted, to_date
        from accounting.payment_management.utils.payment_posting_service import PaymentPostingService
        from procurement.purchase_payable.models import ProcurementAccountingConfig

        company = adjustment.company
        config = ProcurementAccountingConfig.objects.filter(company=company).first()
        if config is None or not config.grni_ap_account_id:
            raise ValidationError('Set the real Accounts Payable (grni_ap_account) in Procurement Accounting Config.')
        treasury = get_treasury_config(company)
        default_cc = get_default_cost_center(company, treasury)
        from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
        from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType
        sub_entity = ResolversAndValidators().resolve_subsidiary_entity(
            company=company, entity_type=SubsidiaryEntityType.SUPPLIER, obj=adjustment.supplier)

        rows = []  # (account, cost_center, debit, credit, description, tag_supplier)

        def bill_cc(bill):
            return PaymentPostingService.bill_ap_cost_center(bill) or default_cc

        for line in lines:
            credit, bill = line.advance, line.vendor_bill
            b_rate = bill.exchange_rate or Decimal('1')
            c_rate = credit.fx_rate or Decimal('1')
            b_cc = bill_cc(bill)
            c_cc = credit.cost_center or default_cc
            line.cost_center = b_cc
            line.save(update_fields=['cost_center'])
            ap_account = bill.ap_account or config.grni_ap_account
            dr_ap = q3(line.ap_settled * b_rate)
            dr_ait = q3(line.ait_released * b_rate)
            cr_credit = q3(line.amount * c_rate)
            label = f'{adjustment.adjustment_no}: {credit.advance_no} → {bill.bill_no}'

            if credit.kind == VendorCreditKind.ADVANCE:
                credit_account = credit.ledger_account or config.supplier_advance_account
                if credit_account is None:
                    raise ValidationError('Set the Supplier Advance account in Procurement Accounting Config.')
            else:
                credit_account = credit.ledger_account or config.grni_ap_account
                same_place = (credit_account.pk == ap_account.pk and c_cc.pk == b_cc.pk and dr_ap + dr_ait == cr_credit)
                if same_place:
                    continue  # both sides are the same AP balance: nothing to move

            rows.append((ap_account, b_cc, dr_ap, _ZERO, f'AP settled by {label}', True))
            if dr_ait > _ZERO:
                rows.append((self._bill_ait_account(bill, config), b_cc, dr_ait, _ZERO,
                             f'AIT already withheld on advance — {label}', False))
            rows.append((credit_account, c_cc, _ZERO, cr_credit, f'{credit.get_kind_display()} used — {label}', True))
            diff = cr_credit - (dr_ap + dr_ait)
            if diff != _ZERO:
                if diff > _ZERO:
                    account = treasury.fx_realized_loss
                    rows.append((account, b_cc, diff, _ZERO, f'Realized FX loss — {label}', False))
                else:
                    account = treasury.fx_realized_gain
                    rows.append((account, b_cc, _ZERO, -diff, f'Realized FX gain — {label}', False))
                if account is None:
                    raise ValidationError('Set the realized FX gain/loss accounts in Treasury Accounting Config.')

        rows = [r for r in rows if r[2] or r[3]]
        if not rows:
            return None
        journal = config.vendor_bill_journal
        if journal is None:
            raise ValidationError('Set vendor_bill_journal in Procurement Accounting Config.')
        on_date = to_date(adjustment.adjustment_date)
        period = FiscalPeriod.find_for_date(company=company, on_date=on_date, require_open=True)
        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=on_date, period=period,
            currency=_voucher_currency(company, journal),
            narration=adjustment.narration or f'Vendor Adjustment {adjustment.adjustment_no} | '
                                              f'Supplier: {adjustment.supplier.supplier_name}',
            reference=adjustment.adjustment_no, status='SUBMITTED',
            external_model_content_type=ContentType.objects.get_for_model(VendorAdjustment),
            external_id=f'VADJ:{adjustment.pk}',
        )
        objs = []
        for i, (account, cc, debit, credit_amt, description, tag) in enumerate(rows, start=1):
            obj = JournalLine(entry=entry, line_no=i, account=account, cost_center=cc,
                              description=description, debit=debit, credit=credit_amt)
            if tag and sub_entity:
                obj.subsidiary_entity = sub_entity
                obj.subsidiary_entity_type = getattr(sub_entity, 'entity_type', '')
                obj.subsidiary_code = getattr(sub_entity, 'code', '') or ''
                obj.subsidiary_name = getattr(sub_entity, 'display_name', '') or ''
            objs.append(obj)
        JournalLine.objects.bulk_create(objs)
        PostingEngine().post_entry(entry, create=True)
        finalize_posted(entry)
        return entry

    @staticmethod
    def _bill_ait_account(bill, config):
        """The AIT payable account the bill credited (its first AIT tax code's GL, else config)."""
        line = bill.line_items.filter(ait_amount__gt=0, ait_tax_code__gl_account__isnull=False).select_related(
            'ait_tax_code__gl_account').first()
        account = line.ait_tax_code.gl_account if line else config.ait_payable_account
        if account is None:
            raise ValidationError('Set ait_payable_account in Procurement Accounting Config.')
        return account

    # ── suggestions ──────────────────────────────────────────────────────────
    def suggest_lines(self, bill):
        """
        Credits that could settle ``bill``, in recovery order: AP credits first (already money the
        supplier owes back), then advances tied to this PO, to its project, then untied ones —
        oldest first within each. With PO.advance_recovery_percent set, advances recover only that
        share of the bill. Returns [{'advance', 'vendor_bill', 'amount'}].
        """
        from accounting.payment_management.utils.ap_settlement_service import APSettlementService
        room = APSettlementService().available_to_allocate(bill)
        if room <= _ZERO:
            return []
        projects = bill_projects(bill)
        candidates = []
        for credit in self._credits.open_credits(bill.company, bill.supplier, bill.currency):
            if credit_fits_bill(credit, bill, projects):
                continue
            if credit.kind == VendorCreditKind.AP_CREDIT:
                rank = 0
            elif credit.purchase_order_id:
                rank = 1
            elif credit.project_id:
                rank = 2
            else:
                rank = 3
            candidates.append((rank, credit.advance_date, credit.created_at, credit))
        candidates.sort(key=lambda c: (c[0], c[1], c[2]))

        pct = getattr(bill.purchase_order, 'advance_recovery_percent', None)
        advance_room = q3((bill.total_payable or _ZERO) * pct / Decimal('100')) if pct else None
        lines = []
        for rank, _, _, credit in candidates:
            if room <= _ZERO:
                break
            available = self._credits.available(credit)
            if available <= _ZERO:
                continue
            cap_ap = room if rank == 0 or advance_room is None else min(room, advance_room)
            if cap_ap <= _ZERO:
                continue
            # Largest amount whose AP part fits: the AP part is amount − AIT share.
            amount = min(available, self._amount_for_ap(credit, bill, cap_ap))
            if amount <= _ZERO:
                continue
            ait, ap = self.split(credit, bill, amount)
            lines.append({'advance': str(credit.pk), 'vendor_bill': str(bill.pk), 'amount': str(amount),
                          'ait_released': str(ait), 'ap_settled': str(ap)})
            room -= ap
            if rank != 0 and advance_room is not None:
                advance_room -= ap
        return lines

    def _amount_for_ap(self, credit, bill, ap_target):
        """
        The credit amount whose AP part is at most ``ap_target`` (inverse of ``split``). Without
        AIT the two are equal; with it the amount grosses up by the bill's AIT share, and once the
        AIT caps bind every further unit is AP.
        """
        ap_target = q3(ap_target)
        total = bill.total_payable or _ZERO
        ait_probe, _ = self.split(credit, bill, ap_target)
        if ait_probe <= _ZERO or total <= _ZERO:
            return ap_target
        basis = total + (bill.ait_amount or _ZERO)
        amount = q3(ap_target * basis / total)
        ait, ap = self.split(credit, bill, amount)
        if ap > ap_target:                      # an AIT cap bound: only the capped AIT grosses up
            amount = q3(ap_target + ait)
            ait, ap = self.split(credit, bill, amount)
        if ap > ap_target:                      # rounding
            amount -= ap - ap_target
        return amount

    def suggest_for_bill(self, bill, employee=None):
        """Draft (never post) an adjustment for a just-posted bill when usable credits exist."""
        lines = self.suggest_lines(bill)
        if not lines:
            return None
        return self.create({
            'supplier': str(bill.supplier_id),
            'adjustment_date': timezone.localdate(),
            'narration': f'Suggested recovery of advances / credits against {bill.bill_no}',
            'lines': lines,
        }, employee, system_suggested=True, suggested_for_bill=bill)


IN_FLIGHT = (AdjustmentStatus.DRAFT, AdjustmentStatus.SUBMITTED, AdjustmentStatus.APPROVED)


def _voucher_currency(company, journal):
    """The company's base currency; else the journal's default currency (amounts are base)."""
    from procurement.vendor_advance.utils.vendor_advance_service import _base_currency as base
    try:
        return base(company)
    except ValidationError:
        if journal is not None and journal.default_currency_id:
            return journal.default_currency
        raise
