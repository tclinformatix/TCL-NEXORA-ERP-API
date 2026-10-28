"""
Quotation lifecycle: draft → submit → signatory chain → approved → (sales orders) → converted,
or lost / cancelled / revised. Conversion lives with the sales order, which owns ``ordered_quantity``.
"""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from sales.common.document_service import apply_lines, line_to_row, write_document
from sales.quotation.models import EDITABLE, LostReason, Quotation, QuotationStatus
from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory

CLOSED = (QuotationStatus.CONVERTED, QuotationStatus.LOST, QuotationStatus.REVISED, QuotationStatus.CANCELLED)


def default_valid_until(company, on_date):
    from sales.sales_setup.models import SalesAccountingConfig
    config = SalesAccountingConfig.objects.filter(company=company).only('quotation_validity_days').first()
    return on_date + timedelta(days=config.quotation_validity_days if config else 30)


def save_quotation(quotation, data, employee, can_override_discount=False):
    if not quotation._state.adding and not quotation.is_editable:
        raise ValidationError(
            f'A {quotation.get_status_display().lower()} quotation cannot be changed. Revise it instead.')
    data.setdefault('document_date', quotation.document_date or timezone.localdate())
    if data.get('valid_until') is None:
        data.pop('valid_until', None)  # blank keeps the current date, or takes the configured validity
    if not data.get('valid_until') and not quotation.valid_until:
        data['valid_until'] = default_valid_until(quotation.company, data['document_date'])
    valid_until = data.get('valid_until') or quotation.valid_until
    if valid_until < data['document_date']:
        raise ValidationError({'valid_until': 'Cannot be before the quotation date.'})
    return write_document(quotation, data, employee, can_override_discount)


@transaction.atomic
def submit_quotation(quotation, employee):
    quotation = Quotation.objects.select_for_update().get(pk=quotation.pk)
    if quotation.status not in EDITABLE:
        raise ValidationError(f'Only a draft or rejected quotation can be submitted; this one is '
                              f'{quotation.get_status_display().lower()}.')
    if quotation.is_expired:
        raise ValidationError('This quotation has already expired. Move its validity date first.')
    if not quotation.lines.exists():
        raise ValidationError('Add at least one line before submitting.')
    quotation.status = QuotationStatus.PENDING_APPROVAL
    quotation.rejection_reason = ''
    quotation.last_updated_by = employee
    quotation.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])
    submit_for_signatory(
        quotation, employee, f'Quotation {quotation.display_no}',
        f'Quotation {quotation.display_no} to {quotation.customer.customer_name} for '
        f'{quotation.grand_total:,.2f} needs approval.')
    return quotation


@transaction.atomic
def revise_quotation(quotation, employee):
    """A DRAFT copy one revision up; the current one becomes REVISED (nothing ordered from it yet)."""
    quotation = Quotation.objects.select_for_update().get(pk=quotation.pk)
    if any(line.ordered_quantity for line in quotation.lines.all()):
        raise ValidationError('Part of this quotation is already on a sales order; it cannot be revised.')
    if quotation.status not in (QuotationStatus.APPROVED, QuotationStatus.REJECTED, QuotationStatus.LOST):
        raise ValidationError('Only an approved, rejected or lost quotation can be revised.')
    fields = ('company', 'customer', 'currency', 'exchange_rate', 'price_list', 'payment_term', 'salesperson',
              'ship_to', 'project', 'customer_reference', 'header_discount_percent', 'header_discount_amount',
              'notes', 'terms', 'quotation_no')
    today = timezone.localdate()
    copy = Quotation(**{f: getattr(quotation, f) for f in fields}, revision=quotation.revision + 1,
                     revision_of=quotation, document_date=today,
                     valid_until=max(quotation.valid_until, default_valid_until(quotation.company, today)),
                     created_by=employee, last_updated_by=employee)
    copy.save()
    rows = [line_to_row(line) for line in quotation.lines.all()]
    for row in rows:
        row.pop('id')
    apply_lines(copy, rows, can_override_discount=True)  # same discounts the approved revision carried
    quotation.status = QuotationStatus.REVISED
    quotation.last_updated_by = employee
    quotation.save(update_fields=['status', 'last_updated_by', 'last_updated_at'])
    return copy


@transaction.atomic
def mark_lost(quotation, employee, reason, remarks=''):
    if quotation.status in CLOSED:
        raise ValidationError(f'This quotation is already {quotation.get_status_display().lower()}.')
    if reason not in LostReason.values:
        raise ValidationError('Choose why the quotation was lost.')
    if any(line.ordered_quantity for line in quotation.lines.all()):
        raise ValidationError('Part of this quotation has been ordered; close the remainder on the order instead.')
    quotation.status = QuotationStatus.LOST
    quotation.lost_reason, quotation.lost_remarks, quotation.lost_at = reason, remarks or '', timezone.now()
    quotation.last_updated_by = employee
    quotation.save(update_fields=['status', 'lost_reason', 'lost_remarks', 'lost_at', 'last_updated_by',
                                  'last_updated_at'])
    return quotation


@transaction.atomic
def cancel_quotation(quotation, employee):
    if quotation.status in CLOSED or quotation.status == QuotationStatus.PARTIALLY_CONVERTED:
        raise ValidationError(f'A {quotation.get_status_display().lower()} quotation cannot be cancelled.')
    if quotation.status == QuotationStatus.PENDING_APPROVAL:
        raise ValidationError('The quotation is with its approvers; ask them to reject it instead.')
    quotation.status = QuotationStatus.CANCELLED
    quotation.last_updated_by = employee
    quotation.save(update_fields=['status', 'last_updated_by', 'last_updated_at'])
    return quotation


class QuotationApprovalHandler:

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        quotation = Quotation.objects.select_for_update().get(pk=task_object_id)
        if quotation.status != QuotationStatus.PENDING_APPROVAL:
            raise ValidationError(f'Quotation {quotation.display_no} is not pending approval.')
        quotation.status = QuotationStatus.APPROVED
        quotation.approved_by = final_approver(quotation)
        quotation.approved_at = timezone.now()
        quotation.save(update_fields=['status', 'approved_by', 'approved_at', 'last_updated_at'])

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        quotation = Quotation.objects.select_for_update().get(pk=task_object_id)
        if quotation.status != QuotationStatus.PENDING_APPROVAL:
            raise ValidationError(f'Quotation {quotation.display_no} is not pending approval.')
        rejected_by, reason = rejection_of(quotation)
        quotation.status = QuotationStatus.REJECTED
        quotation.rejection_reason = reason
        quotation.last_updated_by = rejected_by or quotation.last_updated_by
        quotation.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])

    @staticmethod
    def get_main_status(task_object_id):
        return Quotation.objects.get(pk=task_object_id).status.lower()


def customer_quotations(customer):
    """Customer 360 section."""
    rows = Quotation.objects.filter(customer=customer).order_by('-document_date', '-created_at')[:10]
    return [{'id': str(q.pk), 'quotation_no': q.display_no, 'date': q.document_date, 'valid_until': q.valid_until,
             'total': q.grand_total, 'status': q.status} for q in rows]
