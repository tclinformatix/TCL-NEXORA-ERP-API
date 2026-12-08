from django.db import transaction
from django.db.models import Count, Q
from django.core.exceptions import ValidationError
import logging

from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from ..models import Warehouse, BinLocation
from ..serializers import (
    WarehouseListSerializer, WarehouseCreateSerializer,
    WarehouseUpdateSerializer, WarehouseDetailSerializer,
)
from project_management.models import Project
from cost_center.models import CostCenter
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.company_scope import company_of_warehouse

logger = logging.getLogger(__name__)


class WarehouseUtils:
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_location,self.user_locations = self.user_access_service_utils.get_user_location()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)

    def _warehouse_utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['warehouse_types'] = dict(Warehouse.WAREHOUSE_TYPES)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['projects'] = list(Project.objects.filter(project_type__company__id=company_id,
                                                                      project_location__in=self.user_locations).values('project_code','project_name'))
                information['cost_centers'] = list(CostCenter.objects.filter(company__id=company_id,
                                                                             cost_center_project__project_location__in=self.user_locations).values('id','cost_center_name'))
            return information
        except Exception:
            raise

    def get_warehouses(self):
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        
        qs = Warehouse.objects.select_related(
            'project', 'cost_center'
        ).filter(project__project_type__company__id=company_id,
                 project__project_location__in=self.user_locations).annotate(bin_count=Count('bins')).order_by('-created_at')

        search = self.request.query_params.get('search')
        warehouse_type = self.request.query_params.get('warehouse_type')
        project_id = self.request.query_params.get('project_id')
        cost_center_id = self.request.query_params.get('cost_center_id')
        is_active = self.request.query_params.get('is_active')

        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        if warehouse_type:
            qs = qs.filter(warehouse_type=warehouse_type)
        if project_id:
            qs = qs.filter(project_id=project_id)
        if cost_center_id:
            qs = qs.filter(cost_center_id=cost_center_id)
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() in ['true', '1', 'yes'])

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(WarehouseListSerializer(page, many=True).data)

    @transaction.atomic
    def create_warehouse(self, payload: dict):
        serializer = WarehouseCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        owner = company_of_warehouse(instance)
        if owner:
            SystemManager._check_user_company_permission(self.user_companies, owner.pk)

        self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
        return WarehouseListSerializer(
            Warehouse.objects.annotate(bin_count=Count('bins')).get(pk=instance.pk)
        ).data

    @transaction.atomic
    def update_warehouse(self, warehouse: Warehouse, payload: dict, partial: bool = False):
        SystemManager._check_user_company_permission(self.user_companies,warehouse.project.project_type.company.id)
        previous_data = WarehouseDetailSerializer(warehouse).data
        serializer = WarehouseUpdateSerializer(warehouse, data=payload, partial=partial)
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None

        instance = serializer.save()
        changed_data = WarehouseDetailSerializer(instance).data
        changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
        self.audit_logger.log_action(request=self.request, action='UPDATE', instance=instance,changes=changes)
        return True, f"Warehouse '{instance.name}' updated successfully.", WarehouseListSerializer(
            Warehouse.objects.annotate(bin_count=Count('bins')).get(pk=instance.pk)
        ).data

    @transaction.atomic
    def delete_warehouse(self, warehouse: Warehouse):
        SystemManager._check_user_company_permission(self.user_companies,warehouse.project.project_type.company.id)
        if BinLocation.objects.filter(warehouse=warehouse).exists():
            return False, f"Cannot delete warehouse '{warehouse.name}'. It has associated bin locations."

        name = warehouse.name
        self.audit_logger.log_action(request=self.request, action='DELETE', instance=warehouse)
        warehouse.delete()
        return True, f"Warehouse '{name}' deleted successfully."

    @transaction.atomic
    def toggle_warehouse_status(self, warehouse: Warehouse):
        SystemManager._check_user_company_permission(self.user_companies,warehouse.project.project_type.company.id)
        warehouse.is_active = not warehouse.is_active
        warehouse.save()

        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=warehouse,
            operation="Status Toggle"
        )
        status = "activated" if warehouse.is_active else "deactivated"
        return True, f"Warehouse '{warehouse.name}' {status} successfully."
