"""
Phase 11 · Subcontract commitment service layer (I1).

`SubcontractPackageUtils` / `WorkOrderUtils` / `MaterialIssueToSubcontractorUtils` manage the
subcontract commitment spine: packages let to a subcontractor (or self-executed), their
BOQ lines (margin), work orders (to a sub or an own team), and our material issued to a
subcontractor (recovered later on the RA bill). Award/issue record the committed cost the
WIP report (G2) reflects; no GL is posted here (the RA bill posts to AP in I2). All writes
are audited.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from system_manager.utils.pagination_utils import Pagination

from ..construction_common import _BaseConstructionUtils
from ..common import build_object_history, generate_unique_code
from ..models import (
    SubcontractPackage, SubcontractBOQLine, WorkOrder, MaterialIssueToSubcontractor,
)
from ..serializers.construction_subcontract_serializer import (
    SubcontractPackageListSerializer, SubcontractPackageDetailSerializer, SubcontractPackageWriteSerializer,
    SubcontractBOQLineSerializer, SubcontractBOQLineWriteSerializer,
    WorkOrderListSerializer, WorkOrderDetailSerializer, WorkOrderWriteSerializer,
    MaterialIssueToSubcontractorSerializer,
)
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer
import logging
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
EDITABLE_PKG = {'draft'}


class SubcontractPackageUtils(_BaseConstructionUtils):
    """Subcontract package CRUD + award."""

    def _get_pkg(self, pkg_id):
        pkg = (SubcontractPackage.objects.select_related('project', 'company', 'subcontractor')
               .filter(pk=pkg_id, company__in=self.user_companies).first())
        if not pkg:
            raise SubcontractPackage.DoesNotExist(f"Subcontract package {pkg_id} not found or not accessible.")
        return pkg

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        vendor = self.request.query_params.get("vendor","false")
        schedule = self.request.query_params.get("schedule","false")
        schedule_task = self.request.query_params.get("schedule_task","false")
        project_work = self.request.query_params.get("project_work","false")
        currency = self.request.query_params.get("currency","false")
        uom = self.request.query_params.get("uom","false")
        boq_line = self.request.query_params.get("boq_line","false")

        if static == "true":
            builder.add_choices("status",SubcontractPackage.STATUS_CHOICES)
            builder.add_choices("execution_mode",SubcontractPackage.EXECUTION_MODE_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if vendor == "true":
            builder.add_vendor()
        if schedule_task == "true":
            builder.add_schedule_task()
        if project_work == "true":
            builder.add_project_works()
        if currency == "true":
            builder.add_currency()
        if schedule == "true":
            builder.add_schedule()
        if uom == "true":
            builder.add_unit_of_measure()
        if boq_line == "true":
            builder.add_boq_lines()
        
        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = SubcontractPackage.objects.select_related('project', 'subcontractor').filter(company__id=company_id)
        project = self.request.query_params.get('project_code')
        status_ = self.request.query_params.get('status')
        if project:
            qs = qs.filter(project__project_code=project)
        if status_:
            qs = qs.filter(status=status_)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(SubcontractPackageListSerializer(page, many=True).data)

    def detail(self, pkg_id):
        return SubcontractPackageDetailSerializer(self._get_pkg(pkg_id)).data

    @transaction.atomic
    def create(self, payload):
        project = self._resolve_project(payload.get('project'))
        company = self._project_company(project)
        if not company:
            raise ValidationError("Could not resolve the project's company.")
        payload['company'] = company.pk
        payload['project'] = project.pk
        if not payload.get('package_no'):
            payload['package_no'] = generate_unique_code(SubcontractPackage, company, 'PKG', field='package_no')
        lines = payload.pop('boq_lines', None) or []
        serializer = SubcontractPackageWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        pkg = serializer.save(created_by=self._current_employee())
        for ln in lines:
            self._create_line(pkg, ln)
        self._log('CREATE', pkg, operation="Subcontract package created",
                  additional_context={'package_no': pkg.package_no, 'value': str(pkg.package_value)})
        return SubcontractPackageDetailSerializer(pkg).data

    def _create_line(self, pkg, payload):
        s = SubcontractBOQLineWriteSerializer(data=payload)
        s.is_valid(raise_exception=True)
        return s.save(package=pkg)

    def _get_line(self, line_id):
        line = (SubcontractBOQLine.objects.select_related('package')
                .filter(pk=line_id, package__company__in=self.user_companies).first())
        if not line:
            raise SubcontractBOQLine.DoesNotExist(f"Subcontract BOQ line {line_id} not found.")
        return line

    @transaction.atomic
    def update(self, pkg_id, payload):
        pkg = self._get_pkg(pkg_id)
        if pkg.status not in EDITABLE_PKG:
            raise ValidationError(f"Only draft packages can be edited (status: {pkg.status}).")
        previous = SubcontractPackageDetailSerializer(pkg).data
        serializer = SubcontractPackageWriteSerializer(pkg, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, SubcontractPackageDetailSerializer(instance).data),
                  operation="Subcontract package updated")
        return SubcontractPackageDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, pkg_id):
        pkg = self._get_pkg(pkg_id)
        if pkg.status not in EDITABLE_PKG:
            raise ValidationError(f"Only draft packages can be deleted (status: {pkg.status}).")
        self._log('DELETE', pkg, operation="Subcontract package deleted",
                  additional_context={'package_no': pkg.package_no})
        pkg.delete()
        return {'message': 'Subcontract package deleted.'}

    def fetch_lines(self, pkg_id):
        pkg = self._get_pkg(pkg_id)    
        paginator = Pagination()
        page = paginator.paginate_queryset(pkg.boq_lines.all().order_by('-created_at'), self.request)
        return paginator.get_paginated_response(SubcontractBOQLineSerializer(page, many=True).data)

    @transaction.atomic
    def add_line(self, pkg_id, payload):
        pkg = self._get_pkg(pkg_id)
        if pkg.status not in EDITABLE_PKG:
            raise ValidationError("Lines can only change while the package is draft.")
        line = self._create_line(pkg, payload)
        self._log('UPDATE', pkg, operation="Subcontract BOQ line added",
                  additional_context={'package_no': pkg.package_no})
        return SubcontractBOQLineSerializer(line).data

    @transaction.atomic
    def update_line(self, line_id, payload):
        line = self._get_line(line_id)
        if line.package.status not in EDITABLE_PKG:
            raise ValidationError("Lines can only change while the package is draft.")
        previous = SubcontractBOQLineSerializer(line).data
        serializer = SubcontractBOQLineWriteSerializer(line, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, SubcontractBOQLineSerializer(instance).data),
                  operation="Subcontract BOQ line updated",
                  additional_context={'package_no': line.package.package_no})
        return SubcontractBOQLineSerializer(instance).data

    @transaction.atomic
    def delete_line(self, line_id):
        line = self._get_line(line_id)
        if line.package.status not in EDITABLE_PKG:
            raise ValidationError("Lines can only change while the package is draft.")
        pkg = line.package
        line.delete()
        self._log('UPDATE', pkg, operation="Subcontract BOQ line deleted",
                  additional_context={'package_no': pkg.package_no})
        return {'message': 'Subcontract BOQ line deleted.'}

    def get_line_history(self, line_id):
        line = self._get_line(line_id)
        return build_object_history(line, {
            'line_id': str(line.pk), 'package_id': str(line.package_id), 'amount': str(line.amount),
        })

    @transaction.atomic
    def award(self, pkg_id):
        """Award the package — records the committed cost the WIP report reflects."""
        pkg = self._get_pkg(pkg_id)
        if pkg.status != 'draft':
            raise ValidationError(f"Only a draft package can be awarded (status: {pkg.status}).")
        if pkg.execution_mode == 'subcontract' and not pkg.subcontractor_id:
            raise ValidationError("Set the subcontractor before awarding a subcontract package.")
        if not pkg.package_value or pkg.package_value <= _ZERO:
            raise ValidationError("Set a positive package value before awarding.")
        pkg.status = 'awarded'
        pkg.awarded_at = now()
        pkg.save(update_fields=['status', 'awarded_at', 'updated_at'])
        self._log('APPROVE', pkg, operation="Subcontract package awarded",
                  additional_context={'event': 'package_awarded', 'package_no': pkg.package_no,
                                      'committed_value': str(pkg.package_value)})
        return SubcontractPackageDetailSerializer(pkg).data

    def get_history(self, pkg_id):
        pkg = self._get_pkg(pkg_id)
        return build_object_history(pkg, {'package_id': str(pkg.pk), 'package_no': pkg.package_no,
                                          'status': pkg.status})


class WorkOrderUtils(_BaseConstructionUtils):
    """Work order CRUD + issue."""

    def _get_wo(self, wo_id):
        wo = (WorkOrder.objects.select_related('project', 'company', 'package', 'subcontractor', 'team')
              .filter(pk=wo_id, company__in=self.user_companies).first())
        if not wo:
            raise WorkOrder.DoesNotExist(f"Work order {wo_id} not found or not accessible.")
        return wo
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        project = self.request.query_params.get("project","false")
        subcontractor_package = self.request.query_params.get("subcontractor_package","false")
        vendor = self.request.query_params.get("vendor","false")
        team = self.request.query_params.get("team","false")
        schedule = self.request.query_params.get("schedule","false")
        scehdule_task = self.request.query_params.get("schedule_task","false")

        if static == "true":
            builder.add_choices("issued_to_choices",WorkOrder.ISSUED_TO_CHOICES)
            builder.add_choices("status",WorkOrder.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if project == "true":
            builder.add_projects()
        if subcontractor_package == "true":
            builder.add_subcontractor_package()
        if vendor == "true":
            builder.add_vendor()
        if team == "true":
            builder.add_team()
        if schedule == "true":
            builder.add_schedule()
        if scehdule_task == "true":
            builder.add_schedule_task()
        
        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = WorkOrder.objects.select_related('project', 'package').filter(company__id=company_id)
        project = self.request.query_params.get('project_code')
        package = self.request.query_params.get('package')
        status_ = self.request.query_params.get('status')
        if project:
            qs = qs.filter(project__project_code=project)
        if package:
            qs = qs.filter(package_id=package)
        if status_:
            qs = qs.filter(status=status_)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(WorkOrderListSerializer(page, many=True).data)

    def detail(self, wo_id):
        return WorkOrderDetailSerializer(self._get_wo(wo_id)).data

    @transaction.atomic
    def create(self, payload):
        project = self._resolve_project(payload.get('project'))
        company = self._project_company(project)
        if not company:
            raise ValidationError("Could not resolve the project's company.")
        payload['company'] = company.pk
        payload['project'] = project.pk
        if not payload.get('wo_no'):
            payload['wo_no'] = generate_unique_code(WorkOrder, company, 'WO', field='wo_no')
        serializer = WorkOrderWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        wo = serializer.save(created_by=self._current_employee())
        self._log('CREATE', wo, operation="Work order created",
                  additional_context={'wo_no': wo.wo_no, 'value': str(wo.value)})
        return WorkOrderDetailSerializer(wo).data

    @transaction.atomic
    def update(self, wo_id, payload):
        wo = self._get_wo(wo_id)
        if wo.status not in {'draft'}:
            raise ValidationError(f"Only draft work orders can be edited (status: {wo.status}).")
        previous = WorkOrderDetailSerializer(wo).data
        serializer = WorkOrderWriteSerializer(wo, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, WorkOrderDetailSerializer(instance).data),
                  operation="Work order updated")
        return WorkOrderDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, wo_id):
        wo = self._get_wo(wo_id)
        if wo.status not in {'draft'}:
            raise ValidationError(f"Only draft work orders can be deleted (status: {wo.status}).")
        self._log('DELETE', wo, operation="Work order deleted", additional_context={'wo_no': wo.wo_no})
        wo.delete()
        return {'message': 'Work order deleted.'}

    @transaction.atomic
    def issue(self, wo_id):
        wo = self._get_wo(wo_id)
        if wo.status != 'draft':
            raise ValidationError(f"Only a draft work order can be issued (status: {wo.status}).")
        wo.status = 'issued'
        wo.issued_by = self._current_employee()
        wo.save(update_fields=['status', 'issued_by', 'updated_at'])
        self._log('UPDATE', wo, operation="Work order issued",
                  additional_context={'event': 'wo_issued', 'wo_no': wo.wo_no})
        return WorkOrderDetailSerializer(wo).data

    def get_history(self, wo_id):
        wo = self._get_wo(wo_id)
        return build_object_history(wo, {'wo_id': str(wo.pk), 'wo_no': wo.wo_no, 'status': wo.status})


class MaterialIssueToSubcontractorUtils(_BaseConstructionUtils):
    """Record/list our material issued to a subcontractor (recovered on the RA bill)."""

    def _get(self, mid):
        m = MaterialIssueToSubcontractor.objects.filter(pk=mid, company__in=self.user_companies).first()
        if not m:
            raise MaterialIssueToSubcontractor.DoesNotExist(f"Material-issue-to-SC {mid} not found.")
        return m
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        subcontractor_package = self.request.query_params.get("subcontractor_package","false")
        work_order = self.request.query_params.get("work_order","false")
        project = self.request.query_params.get("project","false")
        vendor = self.request.query_params.get("vendor","false")
        material_issue = self.request.query_params.get("material_issue","false")

        if static == "true":
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if subcontractor_package == "true":
            builder.add_subcontractor_package()
        if work_order == "true":
            builder.add_work_order()
        if vendor == "true":
            builder.add_vendor()
        if material_issue == "true":
            builder.add_materia_issue()
        if project == "true":
            builder.add_projects()
        
        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = MaterialIssueToSubcontractor.objects.filter(company__id=company_id)
        package = self.request.query_params.get('package')
        if package:
            qs = qs.filter(package_id=package)
        paginator = Pagination()
        page = paginator.paginate_queryset(qs.order_by('-created_at'), self.request)
        return paginator.get_paginated_response(MaterialIssueToSubcontractorSerializer(page, many=True).data)

    def detail(self, mid):
        return MaterialIssueToSubcontractorSerializer(self._get(mid)).data

    @transaction.atomic
    def create(self, payload):
        company_id = payload.get('company')
        self._require_company(company_id)
        serializer = MaterialIssueToSubcontractorSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance, operation="Material issued to subcontractor recorded",
                  additional_context={'issue_value': str(instance.issue_value)})
        return MaterialIssueToSubcontractorSerializer(instance).data

    @transaction.atomic
    def update(self, mid, payload):
        m = self._get(mid)
        if (m.recovered_value or _ZERO) > _ZERO:
            raise ValidationError("Cannot edit — value already recovered on an RA bill.")
        previous = MaterialIssueToSubcontractorSerializer(m).data
        serializer = MaterialIssueToSubcontractorSerializer(m, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, MaterialIssueToSubcontractorSerializer(instance).data),
                  operation="Material-issue-to-SC updated")
        return MaterialIssueToSubcontractorSerializer(instance).data

    @transaction.atomic
    def delete(self, mid):
        m = self._get(mid)
        if (m.recovered_value or _ZERO) > _ZERO:
            raise ValidationError("Cannot delete — value already recovered on an RA bill.")
        self._log('DELETE', m, operation="Material-issue-to-SC deleted")
        m.delete()
        return {'message': 'Material issue to subcontractor deleted.'}

    def get_history(self, mid):
        m = self._get(mid)
        return build_object_history(m, {
            'id': str(m.pk), 'material_issue_ref': m.material_issue_ref, 'issue_value': str(m.issue_value),
        })
