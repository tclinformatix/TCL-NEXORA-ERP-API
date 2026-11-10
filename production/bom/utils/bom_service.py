"""
BOM lifecycle: submit → signatory chain → approved (supersedes the previous version; a default BOM
takes the default from the item's other BOMs), new version, archive. Editing is the serializer's job
and is allowed only while DRAFT/REJECTED.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory

from production.bom.models import EDITABLE_STATUSES, BillOfMaterial, BOMComponent, BOMOutput, BOMStatus
from production.bom.utils.bom_explosion import check_structure


@transaction.atomic
def submit_bom(bom, employee):
    """Send a draft for approval; returns ``(bom, warnings)`` — producible parts still without a BOM."""
    bom = BillOfMaterial.objects.select_for_update().get(pk=bom.pk)
    if bom.status not in EDITABLE_STATUSES:
        raise ValidationError(
            f'Only a draft or rejected BOM can be submitted; this one is {bom.get_status_display()}.')
    if not bom.components.exists():
        raise ValidationError('Add at least one component before submitting the BOM.')
    if bom.main_cost_share <= 0:
        raise ValidationError('Co-product cost shares must leave part of the cost for the main product.')
    missing = check_structure(bom)
    bom.status = BOMStatus.PENDING_APPROVAL
    bom.rejection_reason = ''
    bom.last_updated_by = employee
    bom.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])
    submit_for_signatory(
        bom, employee, f'BOM {bom.code} v{bom.version}',
        f'{bom.name}: {bom.output_quantity} {bom.output_uom.symbol} of {bom.item.name} needs approval.')
    warnings = [f'{name} is producible but has no approved BOM; it is costed as a bought item.' for name in missing]
    return bom, warnings


@transaction.atomic
def approve_bom(bom, approver=None):
    bom = BillOfMaterial.objects.select_for_update().get(pk=bom.pk)
    if bom.status != BOMStatus.PENDING_APPROVAL:
        raise ValidationError(f'BOM {bom.code} is not pending approval.')
    previous = bom.previous_version
    if previous is not None and previous.status == BOMStatus.APPROVED:
        previous.status = BOMStatus.SUPERSEDED
        previous.save(update_fields=['status', 'last_updated_at'])
    if bom.is_default:
        # One default family per item: the newly approved default takes it from the others.
        (BillOfMaterial.objects.filter(company_id=bom.company_id, item_id=bom.item_id, is_default=True)
         .exclude(code=bom.code).update(is_default=False))
    bom.status = BOMStatus.APPROVED
    bom.approved_by = approver
    bom.approved_at = timezone.now()
    bom.save(update_fields=['status', 'approved_by', 'approved_at', 'last_updated_at'])
    return bom


@transaction.atomic
def new_version(bom, employee, valid_from=None):
    """A DRAFT copy of the approved BOM, one version up."""
    bom = BillOfMaterial.objects.select_for_update().get(pk=bom.pk)
    if bom.status != BOMStatus.APPROVED:
        raise ValidationError('A new version can only be made from the approved (current) version.')
    if BillOfMaterial.objects.filter(previous_version=bom).exists():
        raise ValidationError(f'Version {bom.version + 1} of {bom.code} already exists.')
    valid_from = valid_from or max(timezone.localdate(), bom.valid_from)
    if valid_from < bom.valid_from:
        raise ValidationError('The new version cannot start before the current version starts.')
    copy = BillOfMaterial.objects.create(
        company=bom.company, code=bom.code, name=bom.name, item=bom.item, output_quantity=bom.output_quantity,
        output_uom=bom.output_uom, routing=bom.routing, is_default=bom.is_default, valid_from=valid_from,
        version=bom.version + 1, previous_version=bom, remarks=bom.remarks,
        created_by=employee, last_updated_by=employee)
    BOMComponent.objects.bulk_create([
        BOMComponent(bom=copy, item_id=c.item_id, quantity=c.quantity, uom_id=c.uom_id,
                     scrap_percent=c.scrap_percent, issue_method=c.issue_method,
                     operation_sequence=c.operation_sequence, notes=c.notes, position=c.position)
        for c in bom.components.all()])
    BOMOutput.objects.bulk_create([
        BOMOutput(bom=copy, item_id=o.item_id, output_type=o.output_type, quantity=o.quantity, uom_id=o.uom_id,
                  cost_share_percent=o.cost_share_percent, recovery_unit_value=o.recovery_unit_value,
                  position=o.position)
        for o in bom.outputs.all()])
    return copy


@transaction.atomic
def archive_bom(bom, employee):
    if bom.status != BOMStatus.APPROVED:
        raise ValidationError('Only an approved BOM can be archived.')
    bom.status = BOMStatus.ARCHIVED
    bom.is_default = False
    bom.last_updated_by = employee
    bom.save(update_fields=['status', 'is_default', 'last_updated_by', 'last_updated_at'])
    return bom


class BOMApprovalHandler:
    """Signatory callbacks (registered in ``production.bom.apps``)."""

    @staticmethod
    def post_approval_logic(task_object_id):
        bom = BillOfMaterial.objects.get(pk=task_object_id)
        approve_bom(bom, final_approver(bom))

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        bom = BillOfMaterial.objects.select_for_update().get(pk=task_object_id)
        if bom.status != BOMStatus.PENDING_APPROVAL:
            raise ValidationError(f'BOM {bom.code} is not pending approval.')
        rejected_by, reason = rejection_of(bom)
        bom.status = BOMStatus.REJECTED
        bom.rejection_reason = reason
        bom.last_updated_by = rejected_by or bom.last_updated_by
        bom.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])

    @staticmethod
    def get_main_status(task_object_id):
        return BillOfMaterial.objects.get(pk=task_object_id).status.lower()
