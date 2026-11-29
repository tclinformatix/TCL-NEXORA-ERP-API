"""
Phase 11 · Site execution service layer (J1 + J2).

CRUD for material reconciliation (computes wastage), equipment logs (utilisation),
daily progress reports + lines (weather lost-hours → Phase 4 `DelayEvent`), and crew
productivity norms. Operational records — no GL. Every write is audited.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.timezone import now

from system_manager.utils.pagination_utils import Pagination

from ..construction_common import _BaseConstructionUtils
from ..common import build_object_history
from ..models import (
    MaterialReconciliation, EquipmentLog, DailyProgressReport, DPRLine, ProductivityNorm,
)
from ..serializers.construction_site_exec_serializer import (
    MaterialReconciliationSerializer, EquipmentLogSerializer,
    DPRListSerializer, DPRDetailSerializer, DPRWriteSerializer, DPRLineWriteSerializer, DPRLineSerializer,
    ProductivityNormSerializer,
)
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer
import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


class MaterialReconciliationUtils(_BaseConstructionUtils):
    """Reconcile BOQ-theoretical vs issued vs consumed vs measured; compute wastage."""

    def _get(self, rid):
        obj = MaterialReconciliation.objects.filter(pk=rid, company__in=self.user_companies).first()
        if not obj:
            raise MaterialReconciliation.DoesNotExist(f"Material reconciliation {rid} not found.")
        return obj
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        boq_line = self.request.query_params.get("boq_line","false")
        item = self.request.query_params.get("item","false")


        if static == "true":
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if boq_line == "true":
            builder.add_boq_lines()
        if item == "true":
            builder.add_item("key")

        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = MaterialReconciliation.objects.select_related('project', 'boq_line').filter(company__id=company_id)
        project = self.request.query_params.get('project_code')
        if project:
            qs = qs.filter(project__project_code=project)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(MaterialReconciliationSerializer(page, many=True).data)

    def detail(self, rid):
        return MaterialReconciliationSerializer(self._get(rid)).data

    @staticmethod
    def _compute_wastage(issued, consumed, measured, theoretical, rate):
        """Wastage = consumed − theoretical-for-measured-output (fallback consumed − measured)."""
        issued = Decimal(str(issued or 0)); consumed = Decimal(str(consumed or 0))
        measured = Decimal(str(measured or 0)); theoretical = Decimal(str(theoretical or 0))
        rate = Decimal(str(rate or 0))
        baseline = theoretical if theoretical > _ZERO else measured
        wastage_qty = consumed - baseline
        if wastage_qty < _ZERO:
            wastage_qty = _ZERO
        wastage_pct = (wastage_qty / consumed * Decimal('100')).quantize(Decimal('0.001')) if consumed > _ZERO else _ZERO
        return wastage_qty, wastage_pct, (wastage_qty * rate)

    @transaction.atomic
    def create(self, payload):
        self._require_company(payload.get('company'))
        serializer = MaterialReconciliationSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        wq, wp, wv = self._compute_wastage(
            obj.issued_qty, obj.consumed_qty, obj.measured_output_qty, obj.theoretical_qty,
            payload.get('rate', 0),
        )
        obj.wastage_qty, obj.wastage_pct = wq, wp
        if not obj.wastage_value:
            obj.wastage_value = wv
        obj.reconciled_by = self._current_employee()
        obj.save(update_fields=['wastage_qty', 'wastage_pct', 'wastage_value', 'reconciled_by', 'updated_at'])
        self._log('CREATE', obj, operation="Material reconciliation created",
                  additional_context={'event': 'material_reconciliation', 'wastage_qty': str(wq)})
        return MaterialReconciliationSerializer(obj).data

    @transaction.atomic
    def update(self, rid, payload):
        obj = self._get(rid)
        previous = MaterialReconciliationSerializer(obj).data
        serializer = MaterialReconciliationSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        wq, wp, wv = self._compute_wastage(
            instance.issued_qty, instance.consumed_qty, instance.measured_output_qty, instance.theoretical_qty,
            payload.get('rate', 0),
        )
        instance.wastage_qty, instance.wastage_pct = wq, wp
        if not instance.wastage_value:
            instance.wastage_value = wv
        instance.save(update_fields=['wastage_qty', 'wastage_pct', 'wastage_value', 'updated_at'])
        self._log('UPDATE', instance, changes=self._changes(previous, MaterialReconciliationSerializer(instance).data),
                  operation="Material reconciliation updated")
        return MaterialReconciliationSerializer(instance).data

    @transaction.atomic
    def delete(self, rid):
        obj = self._get(rid)
        self._log('DELETE', obj, operation="Material reconciliation deleted")
        obj.delete()
        return {'message': 'Material reconciliation deleted.'}

    def get_history(self, rid):
        obj = self._get(rid)
        return build_object_history(obj, {'id': str(obj.pk), 'wastage_qty': str(obj.wastage_qty)})


class EquipmentLogUtils(_BaseConstructionUtils):
    """Daily plant & machinery log (utilisation/fuel/breakdown)."""

    def _get(self, lid):
        obj = EquipmentLog.objects.filter(pk=lid, company__in=self.user_companies).first()
        if not obj:
            raise EquipmentLog.DoesNotExist(f"Equipment log {lid} not found.")
        return obj
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        resource = self.request.query_params.get("resource","false")
        location = self.request.query_params.get("location","false")
        employee = self.request.query_params.get("employee","false")

        if static == "true":
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if resource == "true":
            builder.add_resource()
        if location == "true":
            builder.add_location()
        if employee == "true":
            builder.add_employees()

        
        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = EquipmentLog.objects.select_related('project', 'resource').filter(company__id=company_id)
        project = self.request.query_params.get('project_code')
        if project:
            qs = qs.filter(project__project_code=project)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-log_date', '-created_at'), self.request)
        return paginator.get_paginated_response(EquipmentLogSerializer(page, many=True).data)

    def detail(self, lid):
        return EquipmentLogSerializer(self._get(lid)).data

    @transaction.atomic
    def create(self, payload):
        self._require_company(payload.get('company'))
        serializer = EquipmentLogSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        self._log('CREATE', obj, operation="Equipment log created",
                  additional_context={'event': 'equipment_log', 'log_date': str(obj.log_date)})
        return EquipmentLogSerializer(obj).data

    @transaction.atomic
    def update(self, lid, payload):
        obj = self._get(lid)
        serializer = EquipmentLogSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, operation="Equipment log updated")
        return EquipmentLogSerializer(instance).data

    @transaction.atomic
    def delete(self, lid):
        obj = self._get(lid)
        self._log('DELETE', obj, operation="Equipment log deleted")
        obj.delete()
        return {'message': 'Equipment log deleted.'}

    def get_history(self, lid):
        obj = self._get(lid)
        return build_object_history(obj, {'log_id': str(obj.pk), 'log_date': str(obj.log_date)})


class DailyProgressReportUtils(_BaseConstructionUtils):
    """DPR / site diary + lines; weather lost-hours → Phase 4 DelayEvent on submit."""

    def _get(self, did):
        obj = (DailyProgressReport.objects.select_related('project', 'company')
               .filter(pk=did, company__in=self.user_companies).first())
        if not obj:
            raise DailyProgressReport.DoesNotExist(f"DPR {did} not found.")
        return obj
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        boq_line = self.request.query_params.get("boq_line","false")

        if static == "true":
            builder.add_choices("line_type_choice",DPRLine.LINE_TYPE_CHOICES)
            builder.add_choices("weather_choice",DailyProgressReport.WEATHER_CHOICES)
            builder.add_choices("status",DailyProgressReport.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if boq_line == "true":
            builder.add_boq_lines()
        
        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = DailyProgressReport.objects.select_related('project').filter(company__id=company_id)
        project = self.request.query_params.get('project_code')
        status_ = self.request.query_params.get('status')
        if project:
            qs = qs.filter(project__project_code=project)
        if status_:
            qs = qs.filter(status=status_)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-report_date', '-created_at'), self.request)
        return paginator.get_paginated_response(DPRListSerializer(page, many=True).data)

    def detail(self, did):
        return DPRDetailSerializer(self._get(did)).data

    @transaction.atomic
    def create(self, payload):
        self._require_company(payload.get('company'))
        lines = payload.pop('lines', None) or []
        serializer = DPRWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        dpr = serializer.save(prepared_by=self._current_employee())
        for ln in lines:
            self._create_line(dpr, ln)
        self._log('CREATE', dpr, operation="DPR created",
                  additional_context={'event': 'dpr_created', 'report_date': str(dpr.report_date)})
        return DPRDetailSerializer(dpr).data

    @transaction.atomic
    def update(self, did, payload):
        dpr = self._get(did)
        if dpr.status == 'approved':
            raise ValidationError("Cannot edit an approved DPR.")
        previous = DPRDetailSerializer(dpr).data
        serializer = DPRWriteSerializer(dpr, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, DPRDetailSerializer(instance).data),
                  operation="DPR updated")
        return DPRDetailSerializer(instance).data

    def _create_line(self, dpr, payload):
        s = DPRLineWriteSerializer(data=payload)
        s.is_valid(raise_exception=True)
        return s.save(dpr=dpr)

    def _get_line(self, line_id):
        line = (DPRLine.objects.select_related('dpr')
                .filter(pk=line_id, dpr__company__in=self.user_companies).first())
        if not line:
            raise DPRLine.DoesNotExist(f"DPR line {line_id} not found.")
        return line

    def fetch_lines(self, did):
        dpr = self._get(did)
        qs = DPRLine.objects.select_related('boq_line').filter(dpr=dpr)
        line_type = self.request.query_params.get('line_type')
        if line_type:
            qs = qs.filter(line_type=line_type)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('created_at'), self.request)
        return paginator.get_paginated_response(DPRLineSerializer(page, many=True).data)

    @transaction.atomic
    def add_line(self, did, payload):
        dpr = self._get(did)
        if dpr.status == 'approved':
            raise ValidationError("Cannot change lines on an approved DPR.")
        line = self._create_line(dpr, payload)
        self._log('UPDATE', dpr, operation="DPR line added")
        return DPRLineSerializer(line).data

    @transaction.atomic
    def update_line(self, line_id, payload):
        line = self._get_line(line_id)
        if line.dpr.status == 'approved':
            raise ValidationError("Cannot change lines on an approved DPR.")
        previous = DPRLineSerializer(line).data
        serializer = DPRLineWriteSerializer(line, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, DPRLineSerializer(instance).data),
                  operation="DPR line updated")
        return DPRLineSerializer(instance).data

    @transaction.atomic
    def delete_line(self, line_id):
        line = self._get_line(line_id)
        if line.dpr.status == 'approved':
            raise ValidationError("Cannot change lines on an approved DPR.")
        dpr = line.dpr
        line.delete()
        self._log('UPDATE', dpr, operation="DPR line deleted")
        return {'message': 'DPR line deleted.'}

    def get_line_history(self, line_id):
        line = self._get_line(line_id)
        return build_object_history(line, {
            'line_id': str(line.pk), 'dpr_id': str(line.dpr_id), 'line_type': line.line_type,
        })

    @transaction.atomic
    def submit(self, did):
        dpr = self._get(did)
        if dpr.status != 'draft':
            raise ValidationError(f"Only a draft DPR can be submitted (status: {dpr.status}).")
        dpr.status = 'submitted'
        # Weather lost-hours → Phase 4 DelayEvent (best-effort; needs a project schedule).
        if (dpr.weather_lost_hours or _ZERO) > _ZERO and not dpr.delay_event_ref:
            self._raise_delay_event(dpr)
        dpr.save(update_fields=['status', 'delay_event_ref', 'updated_at'])
        self._log('UPDATE', dpr, operation="DPR submitted",
                  additional_context={'event': 'dpr_submitted', 'weather': dpr.weather})
        return DPRDetailSerializer(dpr).data

    def _raise_delay_event(self, dpr):
        try:
            from ..models import ProjectSchedule, DelayEvent
            schedule = ProjectSchedule.objects.filter(project=dpr.project).order_by('-created_at').first()
            if not schedule:
                return
            ev = DelayEvent.objects.create(
                schedule=schedule, delay_type='weather', start_date=dpr.report_date,
                source_reference=f"DPR {dpr.report_date} {dpr.location_ref}".strip(),
                expected_days=0, actual_days=0,
                description=f"Weather ({dpr.weather}) lost {dpr.weather_lost_hours}h — from DPR.",
            )
            dpr.delay_event_ref = str(ev.pk)
        except Exception as e:
            logger.warning(f"DPR weather DelayEvent skipped: {e}")

    @transaction.atomic
    def approve(self, did):
        dpr = self._get(did)
        if dpr.status not in {'submitted', 'draft'}:
            raise ValidationError(f"Only a submitted/draft DPR can be approved (status: {dpr.status}).")
        dpr.status = 'approved'
        dpr.save(update_fields=['status', 'updated_at'])
        self._log('APPROVE', dpr, operation="DPR approved", additional_context={'event': 'dpr_approved'})
        return DPRDetailSerializer(dpr).data

    @transaction.atomic
    def delete(self, did):
        dpr = self._get(did)
        if dpr.status == 'approved':
            raise ValidationError("Cannot delete an approved DPR.")
        self._log('DELETE', dpr, operation="DPR deleted")
        dpr.delete()
        return {'message': 'DPR deleted.'}

    def get_history(self, did):
        dpr = self._get(did)
        return build_object_history(dpr, {'dpr_id': str(dpr.pk), 'report_date': str(dpr.report_date),
                                          'status': dpr.status})


class ProductivityNormUtils(_BaseConstructionUtils):
    """Crew productivity norms (expected output/day)."""

    def _get(self, nid):
        obj = ProductivityNorm.objects.filter(pk=nid, company__in=self.user_companies).first()
        if not obj:
            raise ProductivityNorm.DoesNotExist(f"Productivity norm {nid} not found.")
        return obj
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        boq_line = self.request.query_params.get("boq_line","false")
        work_breakdown = self.request.query_params.get("work_breakdown","false")
        uom = self.request.query_params.get("uom","false")

        if static == "true":
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if boq_line == "true":
            builder.add_boq_lines()
        if work_breakdown == "true":
            builder.add_work_breakdown()
        if uom == "true":
            builder.add_unit_of_measure()
        
        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = ProductivityNorm.objects.filter(company__id=company_id)
        active = self.request.query_params.get('is_active')
        if active is not None:
            qs = qs.filter(is_active=str(active).lower() in ('1', 'true', 'yes'))
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(ProductivityNormSerializer(page, many=True).data)

    def detail(self, nid):
        return ProductivityNormSerializer(self._get(nid)).data

    @transaction.atomic
    def create(self, payload):
        self._require_company(payload.get('company'))
        serializer = ProductivityNormSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        self._log('CREATE', obj, operation="Productivity norm created")
        return ProductivityNormSerializer(obj).data

    @transaction.atomic
    def update(self, nid, payload):
        obj = self._get(nid)
        serializer = ProductivityNormSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, operation="Productivity norm updated")
        return ProductivityNormSerializer(instance).data

    @transaction.atomic
    def delete(self, nid):
        obj = self._get(nid)
        self._log('DELETE', obj, operation="Productivity norm deleted")
        obj.delete()
        return {'message': 'Productivity norm deleted.'}

    def get_history(self, nid):
        obj = self._get(nid)
        return build_object_history(obj, {'id': str(obj.pk), 'expected_output_per_day': str(obj.expected_output_per_day)})
