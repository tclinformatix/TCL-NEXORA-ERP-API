"""Routings in use by an approved or pending BOM are frozen (Phase 6 orders snapshot them); copy instead."""
from django.core.exceptions import ValidationError
from django.db import transaction

from production.production_setup.models import Routing, RoutingOperation

LOCKING_STATUSES = ('APPROVED', 'PENDING_APPROVAL')


def routing_in_use(routing):
    return routing.boms.filter(status__in=LOCKING_STATUSES).exists()


def ensure_editable(routing):
    if routing_in_use(routing):
        raise ValidationError(
            f'{routing.code} is used by an approved or pending BOM and cannot be changed. Copy it instead.')


@transaction.atomic
def copy_routing(routing, employee, name=None):
    copy = Routing.objects.create(
        company=routing.company, name=name or f'{routing.name} (copy)', item=routing.item,
        remarks=routing.remarks, created_by=employee, last_updated_by=employee)
    RoutingOperation.objects.bulk_create([
        RoutingOperation(routing=copy, sequence=op.sequence, name=op.name, work_center_id=op.work_center_id,
                         setup_hours=op.setup_hours, run_hours_per_unit=op.run_hours_per_unit,
                         is_milestone=op.is_milestone, description=op.description)
        for op in routing.operations.all()])
    return copy
