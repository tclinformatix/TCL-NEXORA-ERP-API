"""
CRUD for PayrollComponentAccountMap and PayrollLocationCostCenterMap.

Both are lookup tables an admin fills in once and rarely revisits, so the interesting
operation is ``bulk_set_component_maps``: mapping a whole allowance and deduction catalogue
one row at a time is what makes people give up and leave everything on the fallback account.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError as DRFValidationError

from audit.mixins import AuditLogMixin
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from snapshot.models import CompanyModelSnapShot

from accounting.payroll_accounting.models import (
    PayrollComponentAccountMap,
    PayrollEmployeeCostCenter,
    PayrollLocationCostCenterMap,
)
from accounting.payroll_accounting.serializers.component_map_serializers import (
    PayrollComponentAccountMapCreateSerializer,
    PayrollComponentAccountMapListSerializer,
    PayrollComponentAccountMapUpdateSerializer,
    PayrollLocationCostCenterMapCreateSerializer,
    PayrollLocationCostCenterMapListSerializer,
    PayrollLocationCostCenterMapUpdateSerializer,
)
from accounting.payroll_accounting.serializers.employee_cost_center_serializers import (
    PayrollEmployeeCostCenterCreateSerializer,
    PayrollEmployeeCostCenterListSerializer,
    PayrollEmployeeCostCenterUpdateSerializer,
)

logger = logging.getLogger(__name__)


class _CompanyScopedMapUtils:
    """Shared company scoping and audit wiring for both lookup tables."""

    model = None
    list_serializer = None
    create_serializer = None
    update_serializer = None
    label = 'map'

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    def get_queryset(self):
        raise NotImplementedError

    def _resolve_company(self, data):
        company_id = data.get('company')
        if not company_id:
            raise DjangoValidationError("company is required.")
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
        except CompanyModelSnapShot.DoesNotExist:
            raise DjangoValidationError(f"Company with ID {company_id} not found.")
        SystemManager._check_user_company_permission(self.user_companies, company_id)
        return company

    def _company_id_from_query(self):
        """
        The ERP company uuid, from either query parameter.

        The payroll screens live on the HRM side of the app and hold an HRM company id, not
        an ERP snapshot uuid, so they pass ``?company_reference_id=2``. Accepting both here
        saves every one of those screens a lookup round trip. Access is checked against the
        resolved uuid either way, so the alternative spelling grants nothing extra.
        """
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            reference_id = self.request.query_params.get('company_reference_id')
            if not reference_id:
                raise DjangoValidationError(
                    "company_id (ERP company uuid) or company_reference_id (HRM company id) "
                    "is required."
                )
            company = CompanyModelSnapShot.objects.filter(
                reference_id=str(reference_id), reference_source='hrm', health='active',
            ).first()
            if not company:
                raise DjangoValidationError(
                    f"No active ERP company is linked to HRM company {reference_id}. "
                    "Run the company sync first."
                )
            company_id = str(company.id)

        SystemManager._check_user_company_permission(self.user_companies, company_id)
        return company_id

    def list_maps(self):
        company_id = self._company_id_from_query()

        queryset = self.get_queryset().filter(company__id=company_id)
        if self.request.query_params.get('is_active') in ('true', 'True', '1'):
            queryset = queryset.filter(is_active=True)
        return self.list_serializer(queryset, many=True).data

    def get_map(self, pk):
        instance = self.get_queryset().get(pk=pk)
        SystemManager._check_user_company_permission(self.user_companies, str(instance.company_id))
        return self.list_serializer(instance).data

    @transaction.atomic
    def create_map(self):
        try:
            data = self.request.data.copy()
            self._resolve_company(data)
            serializer = self.create_serializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
            return self.list_serializer(self.get_queryset().get(pk=instance.pk)).data
        except (DjangoValidationError, DRFValidationError, IntegrityError):
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_map(self, pk):
        try:
            instance = self.get_queryset().get(pk=pk)
            SystemManager._check_user_company_permission(
                self.user_companies, str(instance.company_id)
            )
            old_data = self.list_serializer(instance).data
            serializer = self.update_serializer(instance, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()
            new_data = self.list_serializer(self.get_queryset().get(pk=updated.pk)).data
            changes = self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            self.audit_logger.log_action(
                request=self.request, action='UPDATE', instance=updated, changes=changes
            )
            return new_data
        except (DjangoValidationError, DRFValidationError, IntegrityError):
            raise
        except Exception:
            raise

    @transaction.atomic
    def deactivate_map(self, pk):
        """
        Soft delete. Never a hard delete: posted vouchers reference the account this row
        chose, and removing the row would make it impossible to explain later why a
        particular component landed where it did.
        """
        instance = self.get_queryset().get(pk=pk)
        SystemManager._check_user_company_permission(self.user_companies, str(instance.company_id))
        if not instance.is_active:
            raise DjangoValidationError(f"This {self.label} is already inactive.")
        old_data = self.list_serializer(instance).data
        instance.is_active = False
        instance.save(update_fields=['is_active', 'updated_at'])
        new_data = self.list_serializer(instance).data
        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=instance,
            changes=self.audit_logger._get_changes(old_data=old_data, new_data=new_data),
        )
        return new_data


class PayrollComponentAccountMapUtils(_CompanyScopedMapUtils):
    model = PayrollComponentAccountMap
    list_serializer = PayrollComponentAccountMapListSerializer
    create_serializer = PayrollComponentAccountMapCreateSerializer
    update_serializer = PayrollComponentAccountMapUpdateSerializer
    label = 'component mapping'

    def get_queryset(self):
        return PayrollComponentAccountMap.objects.select_related('company', 'account')

    def list_maps(self):
        data = super().list_maps()
        kind = self.request.query_params.get('component_kind')
        if kind:
            data = [row for row in data if row['component_kind'] == kind]
        return data

    @transaction.atomic
    def bulk_set_component_maps(self):
        """
        Create or update many component mappings in one call.

        Upserts on ``(company, component_kind, component_ref_id)`` — the natural key — so the
        same payload can be sent twice, and so re-sending a catalogue after adding one
        allowance updates rather than collides. Rows are validated individually and the
        whole call rolls back if any one fails: a half-applied mapping catalogue would post
        some components to the right account and silently drop others onto the fallback.

        Payload: ``{'company': <uuid>, 'mappings': [{component_kind, component_ref_id,
        component_label, account, is_active}, ...]}``
        """
        data = self.request.data
        company = self._resolve_company(data)

        mappings = data.get('mappings')
        if not isinstance(mappings, list) or not mappings:
            raise DjangoValidationError(
                "'mappings' must be a non-empty list of component mappings."
            )

        created, updated, errors = [], [], {}

        for index, row in enumerate(mappings):
            if not isinstance(row, dict):
                errors[str(index)] = 'Each mapping must be an object.'
                continue

            payload = dict(row)
            payload['company'] = str(company.id)

            existing = self.get_queryset().filter(
                company=company,
                component_kind=payload.get('component_kind'),
                component_ref_id=str(payload.get('component_ref_id') or ''),
            ).first()

            if existing:
                serializer = self.update_serializer(existing, data=payload, partial=True)
            else:
                serializer = self.create_serializer(data=payload)

            if not serializer.is_valid():
                label = payload.get('component_label') or payload.get('component_ref_id') or index
                errors[str(label)] = serializer.errors
                continue

            instance = serializer.save()
            (updated if existing else created).append(instance)

        if errors:
            # Inside @transaction.atomic, so raising undoes every row saved above.
            raise DRFValidationError({
                'detail': 'No mappings were saved — fix the errors below and resend.',
                'errors': errors,
            })

        for instance in created:
            self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
        for instance in updated:
            self.audit_logger.log_action(request=self.request, action='UPDATE', instance=instance)

        return {
            'created': len(created),
            'updated': len(updated),
            'mappings': self.list_serializer(
                self.get_queryset().filter(company=company), many=True
            ).data,
        }


class PayrollEmployeeCostCenterUtils(_CompanyScopedMapUtils):
    """
    Assign, edit and list the cost center charged for an individual employee.

    The workflow this serves: a payroll run is created, ERP reports which employees have no
    cost center, the user assigns one to each, and the assignment persists so nobody is
    asked about that employee again.
    """

    model = PayrollEmployeeCostCenter
    list_serializer = PayrollEmployeeCostCenterListSerializer
    create_serializer = PayrollEmployeeCostCenterCreateSerializer
    update_serializer = PayrollEmployeeCostCenterUpdateSerializer
    label = 'employee cost center assignment'

    def get_queryset(self):
        return PayrollEmployeeCostCenter.objects.select_related(
            'company', 'employee', 'cost_center',
        )

    def unassigned_employees(self):
        """
        Employees with no cost center, plus the cost centers available to assign.

        Returned as ``{'employees': [...], 'cost_centers': [...]}`` so the assignment screen
        renders from a single call rather than fetching options separately per row.
        """
        from cost_center.models import CostCenter

        from accounting.payroll_accounting.utils.payroll_config_utils import (
            PayrollAccountingConfigUtils,
        )

        company_id = self._company_id_from_query()

        config_utils = PayrollAccountingConfigUtils.__new__(PayrollAccountingConfigUtils)
        config_utils.request = self.request
        config_utils.user_companies = self.user_companies
        employees = config_utils.unassigned_employees(company_id=company_id)

        return {
            # Echoed back because callers may have identified the company by its HRM
            # reference id, while the assign/bulk-assign writes are keyed on the ERP uuid.
            'company_id': str(company_id),
            'employees': employees,
            'count': len(employees),
            'cost_centers': list(
                CostCenter.objects
                .filter(company__id=company_id, is_active=True)
                .order_by('cost_center_name')
                .values('id', 'cost_center_name', 'cost_center_location__reference_id',
                        'cost_center_location__location_name')
            ),
        }

    @transaction.atomic
    def bulk_assign(self):
        """
        Assign cost centers to many employees in one call.

        Upserts on ``(company, employee)``, so re-sending is safe and re-assigning an
        employee who already has one is an edit rather than a collision. All-or-nothing: a
        half-applied batch would leave some employees assigned and others still blocking the
        run, which is a confusing state to debug from the payroll screen.

        Payload: ``{'company': <uuid>, 'assignments': [{'employee': <id>,
        'cost_center': <uuid>, 'assignment_reason': <optional>}, ...]}``
        """
        data = self.request.data
        company = self._resolve_company(data)

        assignments = data.get('assignments')
        if not isinstance(assignments, list) or not assignments:
            raise DjangoValidationError(
                "'assignments' must be a non-empty list of employee cost center assignments."
            )

        created, updated, errors = [], [], {}

        for index, row in enumerate(assignments):
            if not isinstance(row, dict):
                errors[str(index)] = 'Each assignment must be an object.'
                continue

            payload = dict(row)
            payload['company'] = str(company.id)
            employee_id = str(payload.get('employee') or '')
            if not employee_id:
                errors[str(index)] = 'employee is required.'
                continue

            existing = self.get_queryset().filter(
                company=company, employee_id=employee_id,
            ).first()

            if existing:
                # Re-activate on re-assign: someone deactivating and then assigning again
                # means the assignment should apply, not sit dormant.
                payload.setdefault('is_active', True)
                serializer = self.update_serializer(existing, data=payload, partial=True)
            else:
                serializer = self.create_serializer(data=payload)

            if not serializer.is_valid():
                errors[employee_id] = serializer.errors
                continue

            instance = serializer.save()
            (updated if existing else created).append(instance)

        if errors:
            # Inside @transaction.atomic, so raising undoes every row saved above.
            raise DRFValidationError({
                'detail': 'No assignments were saved — fix the errors below and resend.',
                'errors': errors,
            })

        for instance in created:
            self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
        for instance in updated:
            self.audit_logger.log_action(request=self.request, action='UPDATE', instance=instance)

        return {
            'created': len(created),
            'updated': len(updated),
            'assignments': self.list_serializer(
                self.get_queryset().filter(
                    company=company,
                    employee_id__in=[i.employee_id for i in created + updated],
                ),
                many=True,
            ).data,
        }


class PayrollLocationCostCenterMapUtils(_CompanyScopedMapUtils):
    model = PayrollLocationCostCenterMap
    list_serializer = PayrollLocationCostCenterMapListSerializer
    create_serializer = PayrollLocationCostCenterMapCreateSerializer
    update_serializer = PayrollLocationCostCenterMapUpdateSerializer
    label = 'location cost center mapping'

    def get_queryset(self):
        return PayrollLocationCostCenterMap.objects.select_related('company', 'cost_center')

    def multi_cost_center_locations(self):
        """
        Locations carrying more than one active cost center, with no mapping row pinning one.

        Purely advisory — these locations post fine, charging the first cost center by id
        (stable across months). This exists for the case where someone wants a *particular*
        center charged rather than whichever was picked; it shows which locations have a
        choice available and what the options are.

        Locations that block posting outright are a different question, reported by the
        config-status endpoint.
        """
        from cost_center.models import CostCenter
        from snapshot.models import LocationModelSnapshot

        company_id = self._company_id_from_query()
        company = CompanyModelSnapShot.objects.filter(id=company_id).first()
        if not company:
            raise DjangoValidationError(f"Company with ID {company_id} not found.")

        mapped = set(
            self.get_queryset()
            .filter(company=company, is_active=True)
            .values_list('location_reference_id', flat=True)
        )

        results = []
        for location in LocationModelSnapshot.objects.filter(
            company_reference_id=company.reference_id, health='active'
        ):
            if location.reference_id in mapped:
                continue
            centers = list(
                CostCenter.objects.filter(cost_center_location=location, is_active=True)
                .order_by('id')  # same order the resolver uses, so 'currently_charged' is true
                .values('id', 'cost_center_name')
            )
            if len(centers) > 1:
                results.append({
                    'location_reference_id': location.reference_id,
                    'location_name': location.location_name,
                    'currently_charged': centers[0],
                    'candidate_cost_centers': centers,
                })
        return results
