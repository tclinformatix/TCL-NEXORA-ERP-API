import logging

from django.utils import timezone

from audit.models import SyncAuditLog
from .services import SyncService

logger = logging.getLogger(__name__)


class WebhookService:
    """
    Apply a single real-time HRM webhook event to ERP.

    Delegates the actual write to the shared ``SyncService`` per-record helpers so
    push and pull apply identical logic, and records each event as a ``push``
    ``SyncAuditLog``.
    """

    # entity_type -> (upsert_helper_name, delete_helper_name, audit_entity_type)
    _ROUTES = {
        'company':    ('upsert_company',   'soft_delete_company',   'company'),
        'location':   ('upsert_location',  'soft_delete_location',  'location'),
        'employee':   ('upsert_employee',  'soft_delete_employee',  'employee'),
        'skill':      ('upsert_skill',     'delete_skill',          'skill'),
        'pay_rate':   ('upsert_pay_rate',  'delete_pay_rate',       'pay_rate'),
        'leave':      ('upsert_leave',     'delete_leave',          'leave'),
        'attendance': ('upsert_attendance', 'delete_attendance',    'attendance'),
        'shift':      ('upsert_shift',     'delete_shift',          'shift'),
        'hrm_task':   ('upsert_hrm_task',  'delete_hrm_task',       'hrm_task'),
    }

    def __init__(self):
        self.sync = SyncService()

    def process(self, entity_type, action, data):
        """
        Route one webhook event to the right handler.

        Returns True on success. Raises on unknown entity type or handler error
        so the caller (Celery task / view) can surface a non-2xx and let the HRM
        outbox retry.
        """
        route = self._ROUTES.get(entity_type)
        if not route:
            raise ValueError(f"Unknown entity type: {entity_type}")

        upsert_name, delete_name, audit_entity = route
        audit_log = SyncAuditLog.objects.create(
            sync_type='push', entity_type=audit_entity,
            sync_status='failed', triggered_by='webhook', records_processed=1,
        )
        try:
            if action == 'deleted':
                result = getattr(self.sync, delete_name)(data)
            elif action in ('created', 'updated'):
                result = getattr(self.sync, upsert_name)(data)
            else:
                raise ValueError(f"Unknown action: {action}")

            self._complete(audit_log, 'success', result)
            logger.info("Webhook applied: %s %s", entity_type, action)
            return True
        except Exception as e:
            self._complete(audit_log, 'failed', None, error=str(e))
            logger.error("Webhook failed: %s %s - %s", entity_type, action, e)
            raise

    def process_batch(self, events):
        """
        Apply a batch of events in order and return the ones that failed.

        Writes one ``SyncAuditLog`` per entity type in the batch instead of two writes
        per event. Failures do not stop the batch; the caller re-queues them one by
        one so each keeps the retry/backoff of a singly delivered event.
        """
        started_at = timezone.now()
        failed = []
        tallies = {}
        for event in events:
            entity_type = event.get('entity_type')
            action = event.get('action')
            route = self._ROUTES.get(entity_type)
            if not route:
                logger.info("Ignoring unsupported webhook entity type in batch: %s", entity_type)
                continue

            upsert_name, delete_name, audit_entity = route
            tally = tallies.setdefault(
                audit_entity, {'processed': 0, 'created': 0, 'updated': 0, 'failed': 0, 'errors': []},
            )
            tally['processed'] += 1
            try:
                if action == 'deleted':
                    result = getattr(self.sync, delete_name)(event.get('data'))
                elif action in ('created', 'updated'):
                    result = getattr(self.sync, upsert_name)(event.get('data'))
                else:
                    raise ValueError(f"Unknown action: {action}")
                tally['created' if result == 'created' else 'updated'] += 1
            except Exception as e:
                tally['failed'] += 1
                tally['errors'].append(f"{entity_type} {action}: {e}"[:500])
                failed.append(event)
                logger.error("Webhook batch event failed: %s %s - %s", entity_type, action, e)

        completed_at = timezone.now()
        audit_rows = []
        for audit_entity, tally in tallies.items():
            if not tally['failed']:
                sync_status = 'success'
            elif tally['failed'] == tally['processed']:
                sync_status = 'failed'
            else:
                sync_status = 'partial'
            audit_rows.append(SyncAuditLog(
                sync_type='push', entity_type=audit_entity, sync_status=sync_status,
                triggered_by='webhook', records_processed=tally['processed'],
                records_created=tally['created'], records_updated=tally['updated'],
                records_failed=tally['failed'],
                error_message='; '.join(tally['errors'][:5]) or None,
                error_details=tally['errors'][:50] or None,
                completed_at=completed_at,
                duration_seconds=(completed_at - started_at).total_seconds(),
            ))
        SyncAuditLog.objects.bulk_create(audit_rows)
        return failed

    def _complete(self, audit_log, status, result, error=None):
        audit_log.completed_at = timezone.now()
        audit_log.duration_seconds = (
            audit_log.completed_at - audit_log.started_at
        ).total_seconds()
        audit_log.sync_status = status
        if status == 'success':
            if result == 'created':
                audit_log.records_created = 1
            else:
                audit_log.records_updated = 1
        else:
            audit_log.records_failed = 1
            audit_log.error_message = error
        audit_log.save()
