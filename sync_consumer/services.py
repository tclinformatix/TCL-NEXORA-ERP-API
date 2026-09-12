import logging
from datetime import date, time, timedelta

from django.db import transaction
from django.utils import timezone
from dateutil import parser

from snapshot.models import (
    CompanyModelSnapShot,
    LocationModelSnapshot,
    EmployeeModelSnapshot,
)
from audit.models import SyncAuditLog
from .models import SyncState
from .utils import HRMServiceClient

logger = logging.getLogger(__name__)

# Page size requested from HRM when paginating a pull.
PULL_PAGE_SIZE = 500
# Safety overlap subtracted from the high-water mark so rows written during a long
# previous run (or under minor clock skew) are not missed by the next incremental.
INCREMENTAL_OVERLAP = timedelta(minutes=5)


def _ref(value):
    """Coerce an incoming reference value to a clean string, or None if absent.

    Avoids the literal ``"None"`` strings that ``str(dict.get(k, None))`` produces
    for missing keys.
    """
    if value is None or value == '':
        return None
    return str(value)


def _parse_date(value):
    """Parse an incoming date value, returning None (with a log) on bad input."""
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return parser.parse(value).date()
    except (ValueError, TypeError) as e:
        logger.warning("Could not parse date %r: %s", value, e)
        return None


def _parse_time(value):
    if not value:
        return time(0, 0)
    if isinstance(value, time):
        return value
    try:
        return parser.parse(value).time()
    except (ValueError, TypeError):
        return time(0, 0)


class SyncService:
    """
    Core service for syncing data from HRM to ERP.

    Every entity has a per-record ``upsert_*`` (and, where applicable, delete)
    helper that performs one idempotent, transactional write. The ``sync_*`` pull
    methods loop those helpers over a full HRM payload; the real-time webhook
    handlers (``WebhookService``) call the same helpers for a single record — so
    pull and push always apply identical business logic.
    """

    def __init__(self):
        self.client = HRMServiceClient()

    # ------------------------------------------------------------------
    # Audit-log helpers
    # ------------------------------------------------------------------
    def _create_audit_log(self, sync_type, entity_type, triggered_by='manual'):
        return SyncAuditLog.objects.create(
            sync_type=sync_type,
            entity_type=entity_type,
            sync_status='failed',  # default; updated on completion
            triggered_by=triggered_by,
        )

    def _complete_audit_log(self, audit_log, status, stats, error_message=None, error_details=None):
        audit_log.completed_at = timezone.now()
        audit_log.duration_seconds = (
            audit_log.completed_at - audit_log.started_at
        ).total_seconds()
        audit_log.sync_status = status
        audit_log.records_processed = stats.get('processed', 0)
        audit_log.records_created = stats.get('created', 0)
        audit_log.records_updated = stats.get('updated', 0)
        audit_log.records_failed = stats.get('failed', 0)
        audit_log.error_message = error_message
        audit_log.error_details = error_details
        audit_log.save()

    def _run_pull(self, sync_type, entity_type, endpoint, upsert, triggered_by, label,
                  incremental=True, full=False):
        """
        Shared pull driver: fetch a (possibly incremental, paginated) payload from
        HRM and apply ``upsert`` per record.

        Incremental: passes ``updated_since`` = the entity's high-water mark so HRM
        returns only rows changed since the last successful pull. ``full=True``
        forces a complete re-sync. The high-water mark advances only on a fully
        successful run, so records that failed get retried next time.
        """
        audit_log = self._create_audit_log(sync_type, entity_type, triggered_by)
        stats = {'processed': 0, 'created': 0, 'updated': 0, 'failed': 0}
        errors = []
        run_started = timezone.now()
        try:
            updated_since = None
            if incremental and not full:
                state = SyncState.objects.filter(entity=entity_type).first()
                if state and state.last_synced_at:
                    updated_since = (state.last_synced_at - INCREMENTAL_OVERLAP).isoformat()

            page = 1
            while True:
                params = {'page': page, 'page_size': PULL_PAGE_SIZE}
                if updated_since:
                    params['updated_since'] = updated_since
                response = self.client.get(endpoint, params=params)
                if not response:
                    raise Exception(f"Failed to fetch {label} from HRM")
                body = response.json()

                for record in body.get('data', []):
                    stats['processed'] += 1
                    try:
                        result = upsert(record)
                        if result == 'created':
                            stats['created'] += 1
                        elif result == 'updated':
                            stats['updated'] += 1
                        # 'skipped' / None -> no counter
                    except Exception as e:
                        stats['failed'] += 1
                        errors.append(f"{label} {self._record_key(record)}: {str(e)}")
                        logger.warning("Sync %s failed for record: %s", label, e)

                if not body.get('has_more'):
                    break
                page += 1

            if stats['failed'] == 0:
                status = 'success'
            elif stats['failed'] < stats['processed']:
                status = 'partial'
            else:
                status = 'failed'
            self._complete_audit_log(
                audit_log, status, stats,
                error_details={'errors': errors} if errors else None)

            if status == 'success':
                self._advance_sync_state(entity_type, run_started, full)
            return stats
        except Exception as e:
            self._complete_audit_log(
                audit_log, 'failed', stats, error_message=str(e),
                error_details={'errors': errors} if errors else None)
            raise

    @staticmethod
    def _advance_sync_state(entity_type, run_started, full):
        """Persist the high-water mark after a fully successful pull."""
        defaults = {'last_synced_at': run_started}
        if full:
            defaults['last_full_sync_at'] = run_started
        SyncState.objects.update_or_create(entity=entity_type, defaults=defaults)

    @staticmethod
    def _record_key(record):
        return record.get('employee_id') or record.get('id') or '?'

    def _resource_for_employee(self, employee_id):
        """Find the ERP personnel Resource that points at an HRM employee."""
        from project_management.planning_and_forecasting.models import Resource
        return Resource.objects.filter(
            reference_source='snapshot_employee', reference_id=str(employee_id)
        ).first()

    # ==================================================================
    # Company
    # ==================================================================
    def upsert_company(self, data):
        with transaction.atomic():
            is_active = data.get('status') == 'ACTIVE'
            _, created = CompanyModelSnapShot.objects.update_or_create(
                reference_id=str(data['id']),
                reference_source='hrm',
                defaults={
                    'company_name': data.get('name', ''),
                    'company_legal_name': data.get('legal_name', ''),
                    'company_short_name': data.get('short_name', ''),
                    'company_type': data.get('company_type', ''),
                    'company_status': data.get('status', ''),
                    'address_line1': data.get('address_line1', ''),
                    'address_line2': data.get('address_line2', ''),
                    'city': data.get('city', ''),
                    'state_province': data.get('state_province', ''),
                    'postal_code': data.get('postal_code', ''),
                    'country': data.get('country', ''),
                    'health': 'active' if is_active else 'inactive',
                },
            )
        return 'created' if created else 'updated'

    def soft_delete_company(self, data):
        with transaction.atomic():
            snapshot = CompanyModelSnapShot.objects.filter(
                reference_id=str(data['id']), reference_source='hrm'
            ).first()
            if snapshot:
                snapshot.health = 'inactive'
                snapshot.save(update_fields=['health'])
        return 'updated'

    def sync_companies(self, triggered_by='manual', full=False):
        return self._run_pull('pull', 'company', 'sync_provider/companies/',
                              self.upsert_company, triggered_by, 'Company', full=full)

    # ==================================================================
    # Location
    # ==================================================================
    def upsert_location(self, data):
        with transaction.atomic():
            is_active = data.get('is_active', True)
            _, created = LocationModelSnapshot.objects.update_or_create(
                reference_id=str(data['id']),
                reference_source='hrm',
                defaults={
                    'location_name': data.get('name', ''),
                    'location_type': data.get('location_type', ''),
                    'location_code': data.get('location_code', ''),
                    'city': data.get('city', ''),
                    'country': data.get('country', ''),
                    'company_reference_id': _ref(data.get('company_id')) or '',
                    'company_name': data.get('company_name', ''),
                    'health': 'active' if is_active else 'inactive',
                },
            )
        return 'created' if created else 'updated'

    def soft_delete_location(self, data):
        with transaction.atomic():
            snapshot = LocationModelSnapshot.objects.filter(
                reference_id=str(data['id']), reference_source='hrm'
            ).first()
            if snapshot:
                snapshot.health = 'inactive'
                snapshot.save(update_fields=['health'])
        return 'updated'

    def sync_locations(self, triggered_by='manual', full=False):
        return self._run_pull('pull', 'location', 'sync_provider/locations/',
                              self.upsert_location, triggered_by, 'Location', full=full)

    # ==================================================================
    # Employee
    # ==================================================================
    def upsert_employee(self, data):
        with transaction.atomic():
            status = data.get('employee_status', 'Active')
            is_active = status == 'Active'
            _, created = EmployeeModelSnapshot.objects.update_or_create(
                employee_id=data['employee_id'],
                defaults={
                    'employee_full_name': data.get('employee_full_name', ''),
                    'employee_first_name': data.get('employee_first_name', ''),
                    'employee_last_name': data.get('employee_last_name', ''),
                    'employee_status': status,
                    'company_reference_id': _ref(data.get('company_id')),
                    'company_name': data.get('company_name', ''),
                    'appointment_location_id': _ref(data.get('appointment_location_id')),
                    'working_location_id': _ref(data.get('working_location_id')),
                    'salary_location_id': _ref(data.get('salary_location_id')),
                    'employee_department_id': _ref(data.get('employee_department_id')),
                    'employee_department_name': _ref(data.get('employee_department_name')),
                    'employee_designation_id': _ref(data.get('employee_designation_id')),
                    'employee_designation_title': _ref(data.get('employee_designation_title')),
                    'employee_joining_date': _parse_date(data.get('employee_joining_date')),
                    'last_updated_at': timezone.now(),
                    'health': 'active' if is_active else 'inactive',
                },
            )
        return 'created' if created else 'updated'

    def soft_delete_employee(self, data):
        with transaction.atomic():
            snapshot = EmployeeModelSnapshot.objects.filter(
                employee_id=data['employee_id']
            ).first()
            if snapshot:
                snapshot.health = 'inactive'
                snapshot.employee_status = 'Terminated'
                snapshot.last_updated_at = timezone.now()
                snapshot.save(update_fields=['health', 'employee_status', 'last_updated_at'])
        return 'updated'

    def sync_employees(self, triggered_by='manual', full=False):
        return self._run_pull('pull', 'employee', 'sync_provider/employees/',
                              self.upsert_employee, triggered_by, 'Employee', full=full)

    # ==================================================================
    # Skill  ->  ResourceSkill(source='hrm')
    # ==================================================================
    def upsert_skill(self, data):
        from project_management.planning_and_forecasting.models import Skill, ResourceSkill
        with transaction.atomic():
            resource = self._resource_for_employee(data.get('employee_id'))
            if not resource:
                return 'skipped'  # resource not registered yet
            skill, _ = Skill.objects.update_or_create(
                company=resource.company, code=data.get('skill_code'),
                defaults={
                    'name': data.get('skill_name', data.get('skill_code')),
                    'category': data.get('skill_category'),
                },
            )
            _, created = ResourceSkill.objects.update_or_create(
                resource=resource, skill=skill,
                defaults={
                    'proficiency': data.get('proficiency', 'intermediate'),
                    'proficiency_score': data.get('proficiency_score', 3),
                    'certified': data.get('certified', False),
                    'certified_until': data.get('certified_until'),
                    'source': 'hrm',
                },
            )
        return 'created' if created else 'updated'

    def delete_skill(self, data):
        from project_management.planning_and_forecasting.models import ResourceSkill
        with transaction.atomic():
            resource = self._resource_for_employee(data.get('employee_id'))
            if resource and data.get('skill_code'):
                ResourceSkill.objects.filter(
                    resource=resource, skill__code=data['skill_code'], source='hrm'
                ).delete()
        return 'updated'

    def sync_skills(self, triggered_by='manual', full=False):
        return self._run_pull('pull', 'skill', 'sync_provider/skills/',
                              self.upsert_skill, triggered_by, 'Skill', full=full)

    # ==================================================================
    # Pay rate  ->  ResourceRate(source='hrm_payroll')
    # ==================================================================
    def upsert_pay_rate(self, data):
        from project_management.planning_and_forecasting.models import ResourceRate
        with transaction.atomic():
            resource = self._resource_for_employee(data.get('employee_id'))
            if not resource:
                return 'skipped'
            hourly = data.get('custom_hourly_rate')
            _, created = ResourceRate.objects.update_or_create(
                resource=resource, rate_type='standard', source='hrm_payroll',
                effective_from=data.get('effective_from'),
                defaults={
                    'hourly_rate': hourly or 0,
                    'cost_basis': 'hourly' if hourly else 'fixed',
                    'effective_to': data.get('effective_to'),
                },
            )
        return 'created' if created else 'updated'

    def delete_pay_rate(self, data):
        from project_management.planning_and_forecasting.models import ResourceRate
        with transaction.atomic():
            resource = self._resource_for_employee(data.get('employee_id'))
            if resource:
                ResourceRate.objects.filter(
                    resource=resource, source='hrm_payroll',
                    effective_from=data.get('effective_from'),
                ).delete()
        return 'updated'

    def sync_pay_rates(self, triggered_by='manual', full=False):
        return self._run_pull('pull', 'pay_rate', 'sync_provider/employee-salaries/',
                              self.upsert_pay_rate, triggered_by, 'Pay Rate', full=full)

    # ==================================================================
    # Leave  ->  ResourceAvailability(source='hrm_leave')  [one row per day]
    # ==================================================================
    def upsert_leave(self, data):
        from project_management.planning_and_forecasting.models import ResourceAvailability
        with transaction.atomic():
            resource = self._resource_for_employee(data.get('employee_id'))
            if not resource:
                return 'skipped'
            reference_id = str(data.get('id'))
            existed = ResourceAvailability.objects.filter(
                source='hrm_leave', reference_id=reference_id).exists()
            # Rebuild the window so a shortened leave leaves no stale days behind.
            ResourceAvailability.objects.filter(
                source='hrm_leave', reference_id=reference_id).delete()
            start = _parse_date(data['leave_start_date'])
            end = _parse_date(data['leave_end_date'])
            cur = start
            while cur and end and cur <= end:
                ResourceAvailability.objects.update_or_create(
                    resource=resource, date=cur,
                    defaults={'available_hours': 0, 'reason': 'leave',
                              'source': 'hrm_leave', 'reference_id': reference_id},
                )
                cur += timedelta(days=1)
        return 'updated' if existed else 'created'

    def delete_leave(self, data):
        from project_management.planning_and_forecasting.models import ResourceAvailability
        with transaction.atomic():
            ResourceAvailability.objects.filter(
                source='hrm_leave', reference_id=str(data.get('id'))).delete()
        return 'updated'

    def sync_leave(self, triggered_by='manual', full=False):
        return self._run_pull('pull', 'leave', 'sync_provider/leave/',
                              self.upsert_leave, triggered_by, 'Leave', full=full)

    # ==================================================================
    # Attendance  ->  ResourceAvailability(source='hrm_attendance')
    # ==================================================================
    def upsert_attendance(self, data):
        from project_management.planning_and_forecasting.models import ResourceAvailability
        with transaction.atomic():
            resource = self._resource_for_employee(data.get('employee_id'))
            if not resource:
                return 'skipped'
            hours = data.get('workhours') or 0
            reason = 'working' if float(hours) > 0 else 'shift_off'
            _, created = ResourceAvailability.objects.update_or_create(
                resource=resource, date=_parse_date(data['date']),
                defaults={'available_hours': hours, 'reason': reason,
                          'source': 'hrm_attendance', 'reference_id': str(data.get('id'))},
            )
        return 'created' if created else 'updated'

    def delete_attendance(self, data):
        from project_management.planning_and_forecasting.models import ResourceAvailability
        with transaction.atomic():
            ResourceAvailability.objects.filter(
                source='hrm_attendance', reference_id=str(data.get('id'))).delete()
        return 'updated'

    def sync_attendance(self, triggered_by='manual', full=False):
        return self._run_pull('pull', 'attendance', 'sync_provider/attendance/',
                              self.upsert_attendance, triggered_by, 'Attendance', full=full)

    # ==================================================================
    # Shift  ->  CalendarShift + ResourceShift
    # ==================================================================
    def upsert_shift(self, data):
        from project_management.planning_and_forecasting.models import (
            Calendar, CalendarShift, ResourceShift,
        )
        with transaction.atomic():
            resource = self._resource_for_employee(data.get('employee_id'))
            if not resource or not data.get('shift_name'):
                return 'skipped'
            effective = _parse_date(data.get('effective_from')) or date.today()
            calendar = resource.default_calendar or Calendar.objects.filter(
                company=resource.company, is_default=True).first()
            if not calendar:
                calendar, _ = Calendar.objects.get_or_create(
                    company=resource.company, name='HRM Shifts',
                    defaults={'calendar_type': 'shift'})
            shift, _ = CalendarShift.objects.update_or_create(
                calendar=calendar, shift_name=data['shift_name'],
                defaults={'start_time': _parse_time(data.get('start_time')),
                          'end_time': _parse_time(data.get('end_time'))},
            )
            _, created = ResourceShift.objects.update_or_create(
                resource=resource, date=effective,
                defaults={'shift': shift, 'hrm_shift_ref': str(data.get('shift_id'))},
            )
        return 'created' if created else 'updated'

    def delete_shift(self, data):
        from project_management.planning_and_forecasting.models import ResourceShift
        with transaction.atomic():
            resource = self._resource_for_employee(data.get('employee_id'))
            effective = _parse_date(data.get('effective_from'))
            if resource and effective:
                ResourceShift.objects.filter(resource=resource, date=effective).delete()
        return 'updated'

    def sync_shifts(self, triggered_by='manual', full=False):
        return self._run_pull('pull', 'shift', 'sync_provider/shifts/',
                              self.upsert_shift, triggered_by, 'Shift', full=full)

    # ==================================================================
    # HRM task (generic signatory bridge)  ->  hrm_bridge.HRMTaskSnapshot
    #
    # One route handles every HRM workflow that wants ERP signatories
    # (salary_advance today, whatever comes next) — which workflow a record
    # belongs to is carried in data['task_type'], not by a dedicated
    # upsert_* method per workflow. Adding a new HRM workflow never touches
    # this file.
    # ==================================================================
    def upsert_hrm_task(self, data):
        from hrm_bridge.models import HRMTaskType, HRMTaskSnapshot, TASK_STATUS_CHOICES

        task_type_key = data.get('task_type')
        hrm_object_id = data.get('hrm_object_id')
        if not task_type_key or hrm_object_id is None:
            raise ValueError("hrm_task payload requires 'task_type' and 'hrm_object_id'")

        if data.get('status_only'):
            # HRM announcing that a record it already submitted has closed (paid,
            # disbursed, ...) or reopened. Only the status moves. The full upsert below
            # would replace the payload create-approvals stored with {} and create a
            # snapshot for a record that was never submitted for approval.
            from django.utils import timezone

            status_value = data.get('status')
            if status_value not in {choice for choice, _ in TASK_STATUS_CHOICES}:
                raise ValueError(f"hrm_task status_only push has unknown status {status_value!r}")
            updated = HRMTaskSnapshot.objects.filter(
                task_type__key=task_type_key, hrm_object_id=str(hrm_object_id),
            ).update(status=status_value, last_synced_at=timezone.now())
            return 'updated' if updated else 'skipped'

        with transaction.atomic():
            task_type, _ = HRMTaskType.objects.get_or_create(
                key=task_type_key,
                defaults={'label': task_type_key.replace('_', ' ').title()},
            )

            company = CompanyModelSnapShot.objects.filter(
                reference_id=_ref(data.get('company_id')), reference_source='hrm'
            ).first()
            if not company:
                # Company snapshot hasn't landed yet — retry later via the
                # HRM outbox/drain rather than failing the whole event.
                return 'skipped'

            submitter = None
            submitter_id = data.get('submitter_employee_id')
            if submitter_id:
                submitter = EmployeeModelSnapshot.objects.filter(employee_id=submitter_id).first()

            valid_statuses = {choice for choice, _ in TASK_STATUS_CHOICES}
            status_value = data.get('status') or 'pending'
            if status_value not in valid_statuses:
                status_value = 'pending'

            _, created = HRMTaskSnapshot.objects.update_or_create(
                task_type=task_type,
                hrm_object_id=str(hrm_object_id),
                defaults={
                    'company': company,
                    'submitter': submitter,
                    'status': status_value,
                    'payload': data.get('payload') or {},
                },
            )
        return 'created' if created else 'updated'

    def delete_hrm_task(self, data):
        """HRM tasks are not hard-deleted; a 'deleted' push just marks it cancelled."""
        from hrm_bridge.models import HRMTaskSnapshot
        with transaction.atomic():
            HRMTaskSnapshot.objects.filter(
                task_type__key=data.get('task_type'),
                hrm_object_id=str(data.get('hrm_object_id')),
            ).update(status='cancelled')
        return 'updated'

    # ==================================================================
    # Full reconciliation
    # ==================================================================
    # Master data (companies/locations/employees) plus the planning entities.
    _ALL_ENTITIES = (
        ('companies', 'sync_companies'),
        ('locations', 'sync_locations'),
        ('employees', 'sync_employees'),
        ('skills', 'sync_skills'),
        ('pay_rates', 'sync_pay_rates'),
        ('leave', 'sync_leave'),
        ('attendance', 'sync_attendance'),
        ('shifts', 'sync_shifts'),
    )

    def sync_all(self, triggered_by='manual', full=False):
        """
        Run every entity's pull. Each entity is isolated: one failing entity does
        not abort the others, but the overall result reports the failure so the
        caller (Celery task) can retry/alert instead of silently succeeding.

        ``full=True`` forces a complete re-sync of every entity (ignores the
        incremental high-water marks) — used for periodic full reconciliation.
        """
        results = {'overall_success': True, 'failures': {}}
        for key, method_name in self._ALL_ENTITIES:
            try:
                results[key] = getattr(self, method_name)(triggered_by, full=full)
            except Exception as e:
                logger.error("Full sync: %s failed: %s", key, e)
                results[key] = None
                results['failures'][key] = str(e)
                results['overall_success'] = False
        return results
