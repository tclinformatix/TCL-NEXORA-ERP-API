"""
Bring HRMTaskSnapshot.status up to date with the approval chains ERP has already resolved.

Nothing wrote a snapshot's status after create-approvals set it to ``pending``, so every
HRM task resolved before the fix still reads ``pending`` and remains approvable. This reads
each pending snapshot's current round and records ``approved`` or ``rejected`` where the
chain has actually finished. Chains still in progress are left alone.

Closing statuses (paid, disbursed, completed, cancelled) are HRM's to report. Run HRM's
``manage.py push_signatory_statuses --apply`` after this one.

Dry-run unless ``--apply``.
"""

from django.core.management.base import BaseCommand

from hrm_bridge.models import HRMTaskSnapshot
from hrm_bridge.utils import chain_outcome, mark_snapshot_status

_STATUS_FOR = {'Approved': 'approved', 'Rejected': 'rejected'}


class Command(BaseCommand):
    help = "Record approved/rejected on HRM task snapshots whose chain has resolved (dry-run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('--task-type', dest='task_type')
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        snapshots = HRMTaskSnapshot.objects.filter(status='pending').select_related('task_type')
        if options.get('task_type'):
            snapshots = snapshots.filter(task_type__key=options['task_type'])

        changed = unchanged = 0
        for snapshot in snapshots.order_by('task_type__key', 'hrm_object_id'):
            overall, _actor = chain_outcome(snapshot)
            new_status = _STATUS_FOR.get(overall)
            if new_status is None:
                unchanged += 1
                continue

            line = f"{snapshot.task_type.key}:{snapshot.hrm_object_id} pending -> {new_status}"
            if options['apply']:
                mark_snapshot_status(snapshot.pk, new_status)
                self.stdout.write(line)
            else:
                self.stdout.write(f"[dry-run] {line}")
            changed += 1

        verb = 'updated' if options['apply'] else 'would update'
        self.stdout.write(self.style.SUCCESS(
            f"{verb} {changed} snapshot(s); {unchanged} still awaiting a decision"
        ))
