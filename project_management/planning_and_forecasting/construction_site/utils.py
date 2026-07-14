"""
Phase 11 · Site execution service layer — Work Measurement & physical EVM.

`WorkMeasurementUtils` records BOQ-quantity progress, enforces the over-measurement
guard (cumulative ≤ BOQ qty unless an approved VO raised it), verifies (joint)
measurements, writes physical progress back to Phase 1 `TaskProgressLog`, and exposes
physical earned value for a project (fed to Phase 4 EVM and client billing).
Every write is audited via `AuditLogMixin`.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Q, Sum
from django.utils.timezone import now

from system_manager.utils.pagination_utils import Pagination

from ..construction_common import _BaseConstructionUtils
from ..common import build_object_history
from ..models import WorkMeasurement, TaskProgressLog
from ..engine_core.construction.physical_evm import aggregate_physical_evm, physical_progress_pct
from ..serializers.construction_site_serializer import (
    WorkMeasurementListSerializer, WorkMeasurementDetailSerializer, WorkMeasurementWriteSerializer,
)
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer
import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
EDITABLE_MEASUREMENT_STATUSES = {'draft'}


class WorkMeasurementUtils(_BaseConstructionUtils):

    # ---- queries ----
    def _get_measurement(self, measurement_id):
        m = (WorkMeasurement.objects.select_related('project', 'boq_line', 'company', 'schedule_task')
             .filter(pk=measurement_id, company__in=self.user_companies).first())
        if not m:
            raise WorkMeasurement.DoesNotExist(f"Work measurement {measurement_id} not found or not accessible.")
        return m
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        boq_line = self.request.query_params.get("boq_line","false")
        schedule = self.request.query_params.get("schedule","false")
        schedule_task = self.request.query_params.get("schedule_task","false")
        work_order = self.request.query_params.get("work_order","false")

        if static == "true":
            builder.add_choices("status",WorkMeasurement.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if boq_line == "true":
            builder.add_boq_lines()
        if schedule == "true":
            builder.add_schedule()
        if schedule_task == "true":
            builder.add_scehdule_task()
        if work_order == "true":
            builder.add_work_order()

        return builder.build()


    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        project = self.request.query_params.get('project_code')
        self._require_company(company_id)
        if not project:
            raise ValidationError("Project Code is required")
        qs = (WorkMeasurement.objects.select_related('project', 'boq_line', 'boq_line__unit')
              .filter(company__id=company_id))
        boq_line = self.request.query_params.get('boq_line')
        status_ = self.request.query_params.get('status')
        if project:
            qs = qs.filter(project__project_code=project)
        if boq_line:
            qs = qs.filter(boq_line_id=boq_line)
        if status_:
            qs = qs.filter(status=status_)
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(WorkMeasurementListSerializer(page, many=True).data)

    def detail(self, measurement_id):
        return WorkMeasurementDetailSerializer(self._get_measurement(measurement_id)).data

    # ---- writes ----
    def _next_measurement_no(self, project):
        seq = WorkMeasurement.objects.filter(project=project).count() + 1
        return f"WM-{str(seq).zfill(4)}"

    @transaction.atomic
    def create(self, payload):
        project = self._resolve_project(payload.get('project'))
        company = self._project_company(project)
        if not company:
            raise ValidationError("Could not resolve the project's company.")
        payload = dict(payload)
        payload['project'] = project.pk
        serializer = WorkMeasurementWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        boq_line = data['boq_line']
        current_qty = Decimal(str(data['current_qty']))

        # Cumulative = latest cumulative for this BOQ line + this period's quantity.
        previous_cum = (WorkMeasurement.objects.filter(project=project, boq_line=boq_line)
                        .aggregate(m=Max('cumulative_qty'))['m'] or _ZERO)
        cumulative = previous_cum + current_qty

        # Over-measurement guard (cumulative ≤ BOQ qty unless an approved VO raised it).
        boq_qty = Decimal(str(boq_line.quantity or 0))
        if cumulative > boq_qty:
            raise ValidationError(
                f"Over-measurement blocked: cumulative {cumulative} exceeds BOQ quantity {boq_qty} "
                f"for line {boq_line.code or boq_line.pk}. Raise a variation order to increase the quantity."
            )

        rate = Decimal(str(boq_line.rate or 0))
        instance = serializer.save(
            company=company,
            measurement_no=self._next_measurement_no(project),
            previous_cum_qty=previous_cum,
            cumulative_qty=cumulative,
            rate_snapshot=rate,
            measured_value=(current_qty * rate),
            created_by=self._current_employee(),
            status='draft',
        )
        self._log('CREATE', instance, operation="Work measurement recorded",
                  additional_context={'event': 'work_measurement_created',
                                      'measurement_no': instance.measurement_no,
                                      'boq_line': str(boq_line.pk), 'cumulative_qty': str(cumulative)})
        return WorkMeasurementDetailSerializer(instance).data

    @transaction.atomic
    def update(self, measurement_id, payload):
        m = self._get_measurement(measurement_id)
        if m.status not in EDITABLE_MEASUREMENT_STATUSES:
            raise ValidationError(f"Only draft measurements can be edited (status: {m.status}).")
        previous = WorkMeasurementDetailSerializer(m).data
        serializer = WorkMeasurementWriteSerializer(m, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        # Recompute cumulative / value when this period's quantity changed.
        current_qty = Decimal(str(instance.current_qty or 0))
        cumulative = Decimal(str(instance.previous_cum_qty or 0)) + current_qty
        boq_qty = Decimal(str(instance.boq_line.quantity or 0))
        if cumulative > boq_qty:
            raise ValidationError(
                f"Over-measurement blocked: cumulative {cumulative} exceeds BOQ quantity {boq_qty}."
            )
        instance.cumulative_qty = cumulative
        instance.measured_value = current_qty * Decimal(str(instance.rate_snapshot or 0))
        instance.save(update_fields=['cumulative_qty', 'measured_value', 'updated_at'])

        self._log('UPDATE', instance, changes=self._changes(previous, WorkMeasurementDetailSerializer(instance).data),
                  operation="Work measurement updated")
        return WorkMeasurementDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, measurement_id):
        m = self._get_measurement(measurement_id)
        if m.status not in EDITABLE_MEASUREMENT_STATUSES:
            raise ValidationError(f"Only draft measurements can be deleted (status: {m.status}).")
        self._log('DELETE', m, operation="Work measurement deleted",
                  additional_context={'measurement_no': m.measurement_no})
        m.delete()
        return {'message': 'Work measurement deleted.'}

    @transaction.atomic
    def verify(self, measurement_id):
        """Verify (joint-measure) a measurement and write physical progress to the schedule task."""
        m = self._get_measurement(measurement_id)
        if m.status not in {'draft', 'submitted'}:
            raise ValidationError(f"Only draft/submitted measurements can be verified (status: {m.status}).")
        employee = self._current_employee()
        m.status = 'verified'
        m.verified_by = employee
        m.verified_at = now()
        m.save(update_fields=['status', 'verified_by', 'verified_at', 'updated_at'])

        self._writeback_task_progress(m, employee)
        self._log('UPDATE', m, operation="Work measurement verified",
                  additional_context={'event': 'work_measurement_verified', 'measurement_no': m.measurement_no})
        return WorkMeasurementDetailSerializer(m).data

    def _writeback_task_progress(self, measurement, employee):
        """Upsert a Phase 1 TaskProgressLog with the task's physical % (BOQ-quantity based)."""
        task = measurement.schedule_task
        if not task:
            return
        logged_by = employee or measurement.measured_by or measurement.created_by
        if not logged_by:
            logger.info("Skipping TaskProgressLog writeback for %s: no employee to attribute.", measurement.measurement_no)
            return
        lines = self._task_physical_lines(task, measurement.project)
        result = aggregate_physical_evm(lines)
        pct = result['overall_physical_pct']
        TaskProgressLog.objects.update_or_create(
            task=task, log_date=now().date(),
            defaults={'progress_percentage': pct, 'logged_by': logged_by,
                      'remarks': f"Physical progress from BOQ measurement {measurement.measurement_no}"},
        )

    def _task_physical_lines(self, task, project):
        """Latest cumulative measured qty per BOQ line for a schedule task → engine input."""
        rows = (WorkMeasurement.objects
                .filter(project=project, schedule_task=task, status__in=['verified', 'billed'])
                .values('boq_line').annotate(cum=Max('cumulative_qty')))
        from project_management.boq_management.models import BOQHeaderLineItem
        lines = []
        for row in rows:
            boq = BOQHeaderLineItem.objects.filter(pk=row['boq_line']).only('quantity', 'rate').first()
            if not boq:
                continue
            lines.append({'boq_line_id': str(row['boq_line']), 'boq_qty': boq.quantity,
                          'rate': boq.rate, 'cumulative_qty': row['cum']})
        return lines

    # ---- physical EVM read ----
    def physical_progress(self, project_code):
        project = self._resolve_project(project_code)
        rows = (WorkMeasurement.objects
                .filter(project=project, status__in=['verified', 'billed'])
                .values('boq_line').annotate(cum=Max('cumulative_qty')))
        from project_management.boq_management.models import BOQHeaderLineItem
        lines = []
        for row in rows:
            boq = BOQHeaderLineItem.objects.filter(pk=row['boq_line']).only('quantity', 'rate', 'code').first()
            if not boq:
                continue
            lines.append({'boq_line_id': str(row['boq_line']), 'boq_qty': boq.quantity,
                          'rate': boq.rate, 'cumulative_qty': row['cum']})
        result = aggregate_physical_evm(lines)
        return {
            'project_code': project.project_code,
            'overall_physical_pct': result['overall_physical_pct'],
            'total_earned_value': result['total_earned_value'],
            'total_boq_value': result['total_boq_value'],
            'lines': result['lines'],
        }

    # ---- history ----
    def get_history(self, measurement_id):
        m = self._get_measurement(measurement_id)
        return build_object_history(m, {
            'measurement_id': str(m.pk), 'measurement_no': m.measurement_no,
            'status': m.status, 'cumulative_qty': str(m.cumulative_qty),
        })
