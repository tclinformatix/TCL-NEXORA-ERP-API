"""
Price list lifecycle: submit → signatory chain → approved (supersedes the previous version),
new version, archive. Editing is the serializer's job and is allowed only while DRAFT/REJECTED.
"""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory

from sales.pricing.models import EDITABLE_STATUSES, PriceList, PriceListLine, PriceListStatus


@transaction.atomic
def submit_price_list(price_list, employee):
    price_list = PriceList.objects.select_for_update().get(pk=price_list.pk)
    if price_list.status not in EDITABLE_STATUSES:
        raise ValidationError(
            f'Only a draft or rejected price list can be submitted; this one is {price_list.get_status_display()}.')
    if not price_list.lines.exists():
        raise ValidationError('Add at least one price before submitting the list.')
    price_list.status = PriceListStatus.PENDING_APPROVAL
    price_list.rejection_reason = ''
    price_list.last_updated_by = employee
    price_list.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])
    submit_for_signatory(
        price_list, employee, f'Price list {price_list.code} v{price_list.version}',
        f'{price_list.name} ({price_list.get_kind_display()}) from {price_list.valid_from} needs approval.')
    return price_list


@transaction.atomic
def approve_price_list(price_list, approver=None):
    """Make the list live; the version it replaces stops the day before this one starts."""
    price_list = PriceList.objects.select_for_update().get(pk=price_list.pk)
    if price_list.status != PriceListStatus.PENDING_APPROVAL:
        raise ValidationError(f'Price list {price_list.code} is not pending approval.')
    previous = price_list.previous_version
    if previous is not None and previous.status == PriceListStatus.APPROVED:
        cut_off = price_list.valid_from - timedelta(days=1)
        if previous.valid_to is None or previous.valid_to > cut_off:
            previous.valid_to = cut_off
        previous.status = PriceListStatus.SUPERSEDED
        previous.save(update_fields=['valid_to', 'status', 'last_updated_at'])
    price_list.status = PriceListStatus.APPROVED
    price_list.approved_by = approver
    price_list.approved_at = timezone.now()
    price_list.save(update_fields=['status', 'approved_by', 'approved_at', 'last_updated_at'])
    return price_list


@transaction.atomic
def new_version(price_list, employee, valid_from=None):
    """A DRAFT copy of an approved list, one version up, for the next price change."""
    price_list = PriceList.objects.select_for_update().get(pk=price_list.pk)
    if price_list.status != PriceListStatus.APPROVED:
        raise ValidationError('A new version can only be made from the approved (current) version.')
    if PriceList.objects.filter(previous_version=price_list).exists():
        raise ValidationError(f'Version {price_list.version + 1} of {price_list.code} already exists.')
    valid_from = valid_from or max(timezone.localdate(), price_list.valid_from + timedelta(days=1))
    if valid_from <= price_list.valid_from:
        raise ValidationError('The new version must start after the current version starts.')
    copy = PriceList.objects.create(
        company=price_list.company, code=price_list.code, name=price_list.name, kind=price_list.kind,
        currency=price_list.currency, customer=price_list.customer, customer_group=price_list.customer_group,
        priority=price_list.priority, valid_from=valid_from, valid_to=price_list.valid_to,
        version=price_list.version + 1, previous_version=price_list, notes=price_list.notes,
        created_by=employee, last_updated_by=employee)
    PriceListLine.objects.bulk_create([
        PriceListLine(price_list=copy, item_id=line.item_id, uom_id=line.uom_id, min_quantity=line.min_quantity,
                      unit_price=line.unit_price, discount_percent=line.discount_percent)
        for line in price_list.lines.all()])
    return copy


@transaction.atomic
def archive_price_list(price_list, employee):
    if price_list.status != PriceListStatus.APPROVED:
        raise ValidationError('Only an approved price list can be archived.')
    price_list.status = PriceListStatus.ARCHIVED
    price_list.last_updated_by = employee
    price_list.save(update_fields=['status', 'last_updated_by', 'last_updated_at'])
    return price_list


class PriceListApprovalHandler:
    """Signatory callbacks (registered in ``sales.pricing.apps``)."""

    @staticmethod
    def post_approval_logic(task_object_id):
        price_list = PriceList.objects.get(pk=task_object_id)
        approve_price_list(price_list, final_approver(price_list))

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        price_list = PriceList.objects.select_for_update().get(pk=task_object_id)
        if price_list.status != PriceListStatus.PENDING_APPROVAL:
            raise ValidationError(f'Price list {price_list.code} is not pending approval.')
        rejected_by, reason = rejection_of(price_list)
        price_list.status = PriceListStatus.REJECTED
        price_list.rejection_reason = reason
        price_list.last_updated_by = rejected_by or price_list.last_updated_by
        price_list.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])

    @staticmethod
    def get_main_status(task_object_id):
        return PriceList.objects.get(pk=task_object_id).status.lower()
