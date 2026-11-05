"""
AR write-off (O-09): a bad or too-small debt taken off the customer's receivable.

    save_write_off     DRAFT: customer, the open item (invoice / debit note / IPC), amount, reason
    post_write_off     by someone other than the person who raised it (the view also requires
                       ('write-offs', 'approve')): Dr Bad debt / Cr AR (customer) and the item is settled
    reverse_write_off  voucher reversed/voided, the item open again
    cancel_write_off   DRAFT only
"""
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from sales.receivables.models import (
    ARSettlement, ARWriteOff, SettlementSource, SettlementStatus, WriteOffReason, WriteOffStatus,
)
from sales.receivables.utils.settlement_service import (
    _check_amount, _m, _post, _refresh, _refresh_target, find_item,
)

KINDS = ('invoice', 'debit_note', 'ipc')


def _item(write_off):
    model = write_off.target_content_type.model_class()
    kind = {'salesinvoice': 'invoice', 'debitnote': 'debit_note'}.get(model._meta.model_name, 'ipc')
    return find_item(write_off.customer, kind, write_off.target_object_id)


@transaction.atomic
def save_write_off(write_off, data, employee):
    if not write_off._state.adding and write_off.status != WriteOffStatus.DRAFT:
        raise ValidationError('Only a draft write-off can be changed.')
    for field in ('customer', 'write_off_date', 'amount', 'reason', 'notes'):
        if field in data:
            setattr(write_off, field, data[field])
    if write_off.customer_id is None:
        raise ValidationError({'customer': 'Choose the customer.'})
    if write_off.customer.company_id != write_off.company_id:
        raise ValidationError({'customer': 'The customer belongs to another company.'})
    if write_off.reason not in WriteOffReason.values:
        raise ValidationError({'reason': 'Choose why the debt is written off.'})
    write_off.write_off_date = write_off.write_off_date or timezone.localdate()
    if 'target' in data or write_off._state.adding:
        target = data.get('target') or {}
        if target.get('kind') not in KINDS or not target.get('id'):
            raise ValidationError({'target': 'Choose the invoice, debit note or IPC to write off.'})
        item = find_item(write_off.customer, target['kind'], target['id'])
        write_off.target_content_type = ContentType.objects.get_for_model(item.obj)
        write_off.target_object_id = str(item.obj.pk)
        write_off.target_reference = item.number[:120]
    else:
        item = _item(write_off)
    write_off.amount = _m(write_off.amount)
    _check_amount(item, write_off.amount)
    if write_off._state.adding:
        write_off.created_by = employee
    write_off.save()
    return write_off


@transaction.atomic
def post_write_off(write_off, employee):
    from customer_management.utils.customer_ledger import customer_entity
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    write_off = ARWriteOff.objects.select_for_update().get(pk=write_off.pk)
    if write_off.status != WriteOffStatus.DRAFT:
        raise ValidationError('Only a draft write-off can be posted.')
    if employee is not None and write_off.created_by_id == employee.pk:
        raise ValidationError('A write-off must be posted by someone other than the person who raised it.')
    item = _item(write_off)
    _check_amount(item, write_off.amount)
    entity = customer_entity(write_off.customer)
    base = _m(write_off.amount * item.rate)
    text = f'{write_off.document_no} — {item.number} ({write_off.get_reason_display()})'
    lines = [{'account': SalesAccounts(write_off.company).for_field('bad_debt_account', 'bad debt'), 'debit': base,
              'description': f'Written off {text}'},
             {'account': item.ar_account, 'credit': base, 'subsidiary_entity': entity,
              'description': f'Written off {text}'}]
    write_off.journal_entry = _post(write_off.company, write_off, lines,
                                    f'AR write-off {write_off.document_no}: {write_off.customer.customer_name}',
                                    employee, write_off.write_off_date, write_off.document_no, source='AR_WRITE_OFF')
    ARSettlement.objects.create(
        company=write_off.company, customer=write_off.customer, target_content_type=write_off.target_content_type,
        target_object_id=write_off.target_object_id, target_reference=write_off.target_reference,
        source=SettlementSource.WRITE_OFF, write_off=write_off, settlement_date=write_off.write_off_date,
        amount=write_off.amount, journal_entry=write_off.journal_entry, created_by=employee)
    _refresh(item)
    write_off.status, write_off.posted_by, write_off.posted_at = WriteOffStatus.POSTED, employee, timezone.now()
    write_off.save(update_fields=['journal_entry', 'status', 'posted_by', 'posted_at', 'last_updated_at'])
    return write_off


@transaction.atomic
def reverse_write_off(write_off, employee, reason):
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    write_off = ARWriteOff.objects.select_for_update().get(pk=write_off.pk)
    if write_off.status != WriteOffStatus.POSTED:
        raise ValidationError('Only a posted write-off can be reversed.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for the reversal.')
    reverse_or_void_voucher(write_off.journal_entry, timezone.localdate(),
                            f'Reversal of write-off {write_off.document_no}: {reason}', employee=employee)
    for settlement in write_off.settlements.filter(status=SettlementStatus.ACTIVE):
        settlement.status, settlement.reversed_by, settlement.reversed_at = (
            SettlementStatus.REVERSED, employee, timezone.now())
        settlement.save(update_fields=['status', 'reversed_by', 'reversed_at'])
        _refresh_target(settlement)
    write_off.status, write_off.reverse_reason = WriteOffStatus.REVERSED, reason.strip()
    write_off.save(update_fields=['status', 'reverse_reason', 'last_updated_at'])
    return write_off


@transaction.atomic
def cancel_write_off(write_off, employee):
    if write_off.status != WriteOffStatus.DRAFT:
        raise ValidationError('Only a draft write-off can be cancelled.')
    write_off.status = WriteOffStatus.CANCELLED
    write_off.save(update_fields=['status', 'last_updated_at'])
    return write_off


def write_off_dict(w):
    return {'id': str(w.pk), 'document_no': w.document_no, 'customer': str(w.customer_id),
            'customer_name': w.customer.customer_name, 'target_reference': w.target_reference,
            'kind': {'salesinvoice': 'invoice', 'debitnote': 'debit_note'}.get(
                w.target_content_type.model, 'ipc'),
            'target_id': w.target_object_id, 'write_off_date': w.write_off_date, 'amount': w.amount,
            'reason': w.reason, 'reason_display': w.get_reason_display(), 'notes': w.notes, 'status': w.status,
            'status_display': w.get_status_display(),
            'voucher_no': getattr(w.journal_entry, 'doc_no', None), 'created_by': getattr(
                w.created_by, 'employee_full_name', None), 'created_by_id': getattr(w.created_by, 'pk', None),
            'posted_by': getattr(w.posted_by, 'employee_full_name', None), 'reverse_reason': w.reverse_reason}
