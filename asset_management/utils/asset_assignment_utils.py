from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone

from ..models import (
    AssetRequest, AssetRequestStatus,
    AssetAssignment, AllocationStatus,
    AssetReturnRequest, ReturnStatus,
    Asset, AssetStatus,
)
from ..serializers.asset_request.asset_request_serializer import AssetRequestListSerializer
from snapshot.models import EmployeeModelSnapshot, LocationModelSnapshot
from sync_consumer.utils import HRMServiceClient
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from ..serializers.asset_assignment_serializer import (AssetAssignmentListSerializer)
from system_manager.utils.pagination_utils import Pagination
import logging

logger = logging.getLogger(__name__)

class AssetAssignmentUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = UserAccessServiceUtils(self.request).get_user_company()[1]

    def utility_informations(self):
        try:
            informations = {}

            company_id = self.request.query_params.get('company_id')

            return informations

        except Exception as e:
            logger.error(f"Error getting Utility Informations from Asset Request Utils: {str(e)}",exc_info=True)
            raise

    def _get_assets(self,company_id):
        try:
            data = []
            assets = Asset.objects.filter(company__id=company_id).order_by('-created_at')
            for item in assets:
                data.append({
                    'asset_code':item.asset_code,
                    'asset_name':item.name
                })
            return data
        except Exception:
            raise

    
    def _get_approved_asset_requests(self,company_id):
        try:  
            approved_asset_requests = AssetRequest.objects.filter(company__id=company_id,status=AssetRequestStatus.APPROVED).order_by('-created_at')
            return AssetRequestListSerializer(approved_asset_requests,many=True).data
        except Exception:
            raise


    def get_asset_assignment_list(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            
            asset_id = self.request.query_params.get('asset_id')
            
            asset_assignments = AssetAssignment.objects.filter(asset__company__id=company_id).order_by('-created_at')

            paginator = Pagination()
            page = paginator.paginate_queryset(asset_assignments, self.request)
            serializer = AssetAssignmentListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data

        except Exception:
            raise

    @transaction.atomic
    def allocate(self, request_pk):
        try:
            data = self.request.data

            asset_request = AssetRequest.objects.select_related('company', 'sub_category', 'requester').get(pk=request_pk)
            SystemManager._check_user_company_permission(self.user_companies, asset_request.company.id)

            if asset_request.status != AssetRequestStatus.APPROVED:
                raise ValidationError("Only APPROVED requests can be allocated.")

            asset_id = data.get('asset_id')
            operator_employee_id = data.get('operator_employee_id')
            if not asset_id:
                raise ValidationError("asset_id is required.")
            if not operator_employee_id:
                raise ValidationError("operator_employee_id is required.")

            asset = Asset.objects.get(pk=asset_id)
            if asset.status not in [AssetStatus.ACTIVE, AssetStatus.IDLE]:
                raise ValidationError(f"Asset {asset.asset_code} is not available. Current status: {asset.status}.")

            operator = EmployeeModelSnapshot.objects.get(employee_id=operator_employee_id)

            location = None
            if data.get('location_id'):
                location = LocationModelSnapshot.objects.get(pk=data['location_id'])

            assignment = AssetAssignment.objects.get(request=asset_request)
            assignment.asset = asset
            assignment.operator = operator
            assignment.location = location
            assignment.condition = data.get('condition', '')
            assignment.notes = data.get('notes', '')
            assignment.assigned_to = data.get('expected_return_date') or None
            assignment.status = AllocationStatus.ALLOCATED
            assignment.save()

            asset.status = AssetStatus.ALLOCATED
            asset.custodian = operator
            asset.save(update_fields=['status', 'custodian', 'updated_at'])

            asset_request.status = AssetRequestStatus.ALLOCATED
            asset_request.save(update_fields=['status', 'updated_at'])

            self._notify_requester(
                asset_request,
                "Asset Allocated",
                f"Asset {asset.asset_code} ({asset.name}) has been allocated to your request.",
            )

            self.audit_logger.log_action(request=self.request, action='UPDATE', instance=assignment)
            return True, "Asset allocated successfully."
        
        except Exception:
            raise
