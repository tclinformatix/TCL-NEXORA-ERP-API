from django.db import transaction
from django.db.models import Q
import logging
from django.core.exceptions import ValidationError
from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from ..models import Warehouse, BinLocation
from ..serializers import (
    BinLocationListSerializer, BinLocationCreateSerializer,
    BinLocationUpdateSerializer, BinLocationDetailSerializer,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.system_manager_utils import SystemManager

logger = logging.getLogger(__name__)


class BinLocationUtils:
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)

    def _bin_location_utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['warehouse'] = list(Warehouse.objects.filter(project__project_type__company__id=company_id).values('id','code','name'))
            return information
        except Exception:
            raise

    def get_bin_locations(self):
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        
        qs = BinLocation.objects.select_related('warehouse').filter(warehouse__project__project_type__company__id=company_id)

        warehouse_id = self.request.query_params.get('warehouse_id')
        search = self.request.query_params.get('search')
        is_active = self.request.query_params.get('is_active')

        if warehouse_id:
            qs = qs.filter(warehouse_id=warehouse_id)
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() in ['true', '1', 'yes'])

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(BinLocationListSerializer(page, many=True).data)

    @transaction.atomic
    def create_bin_location(self, payload: dict):
        serializer = BinLocationCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
        return BinLocationListSerializer(instance).data

    @transaction.atomic
    def update_bin_location(self, bin_location: BinLocation, payload: dict, partial: bool = False):
        SystemManager._check_user_company_permission(self.user_companies,bin_location.warehouse.project.project_type.company.id)
        previous_data = BinLocationDetailSerializer(bin_location).data
        serializer = BinLocationUpdateSerializer(bin_location, data=payload, partial=partial)
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None

        instance = serializer.save()
        changed_data = BinLocationDetailSerializer(instance).data
        changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
        self.audit_logger.log_action(request=self.request, action='UPDATE', instance=instance,changes=changes)
        return True, f"Bin location '{instance.name}' updated successfully.", BinLocationListSerializer(instance).data

    @transaction.atomic
    def delete_bin_location(self, bin_location: BinLocation):
        SystemManager._check_user_company_permission(self.user_companies,bin_location.warehouse.project.project_type.company.id)
        name = bin_location.name
        self.audit_logger.log_action(request=self.request, action='DELETE', instance=bin_location)
        bin_location.delete()
        return True, f"Bin location '{name}' deleted successfully."

    @transaction.atomic
    def toggle_bin_location_status(self, bin_location: BinLocation):
        SystemManager._check_user_company_permission(self.user_companies,bin_location.warehouse.project.project_type.company.id)
        bin_location.is_active = not bin_location.is_active
        bin_location.save()

        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=bin_location,
            operation="Status Toggle"
        )
        status = "activated" if bin_location.is_active else "deactivated"
        return True, f"Bin location '{bin_location.name}' {status} successfully."
