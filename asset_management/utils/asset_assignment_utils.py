from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone

from ..models import (
    AssetRequest, AssetRequestStatus,
    AssetAssignment, AssetAssignmentStatus,
    AssetReturnRequest, ReturnStatus,
    Asset, AssetStatus,
)
from ..serializers.asset_request.asset_request_serializer import AssetRequestListSerializer
from snapshot.models import EmployeeModelSnapshot, LocationModelSnapshot, CompanyModelSnapShot
from snapshot.serializers import (LocationModelSnapshotListSerializer,EmployeeModelSnapshotListSerializer)
from project_management.models import Project
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from ..serializers.asset_assignment_serializer import (AssetAssignmentListSerializer)
from system_manager.utils.pagination_utils import Pagination
from django.utils.dateparse import parse_date
from django.db.models import Q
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

            informations['status'] = dict(AssetAssignmentStatus.choices)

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

    def _get_locations(self,company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            locations = LocationModelSnapshot.objects.filter(company_reference_id=company.reference_id)
            return LocationModelSnapshotListSerializer(locations,many=True).data
        except Exception:
            raise

    def _get_projects(self,company_id):
        try:
            data = []
            projects = Project.objects.filter(project_type__company__id=company_id).order_by('-created_at')
            for item in projects:
                data.append({
                    'project_code':item.project_code,
                    'project_name':item.project_name
                })
            return data
        except Exception:
            raise

    def _get_employee_list(self,company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            employees = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
            return EmployeeModelSnapshotListSerializer(employees,many=True).data
        except Exception:
            raise


    def get_asset_assignment_list(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            
            asset_request_id = self.request.query_params.get("asset_request_id")
            asset_id = self.request.query_params.get('asset_id')
            assigned_from = parse_date(self.request.query_params.get('assigned_from'))
            assigned_to = parse_date(self.request.query_params.get('assigned_to'))
            location_id = self.request.query_params.get("location_id")
            project_code = self.request.query_params.get("project_code")
            operator_employee_id = self.request.query_params.get("operator_employee_id")
            status = self.request.query_params.get("status")
            search = self.request.query_params.get("search")

            asset_assignments = AssetAssignment.objects.filter(asset__company__id=company_id).order_by('-created_at')

            if asset_request_id:
                asset_assignments = asset_assignments.filter(request__id=asset_request_id)
            if asset_id:
                asset_assignments = asset_assignments.filter(asset__id=asset_id)
            if assigned_from:
                asset_assignments = asset_assignments.filter(assigned_from__gte=assigned_from)
            if assigned_to:
                asset_assignments = asset_assignments.filter(assigned_to__lte=assigned_to)
            if location_id:
                asset_assignments = asset_assignments.filter(location__id=location_id)
            if project_code:
                asset_assignments = asset_assignments.filter(project__project_code = project_code)
            if operator_employee_id:
                asset_assignments = asset_assignments.filter(operator__employee_id=operator_employee_id)
            if status:
                asset_assignments = asset_assignments.filter(status=status)
            if search:
                asset_assignments = asset_assignments.filter(
                    Q(request__requester__employee_id__icontains=search)|
                    Q(request__requester__employee_full_name__icontains=search)|
                    Q(asset__asset_code__icontains=search)|
                    Q(asset__name__icontains=search)|
                    Q(location__location_name__icontains=search)|
                    Q(project__project_code__icontains=search)|
                    Q(project__project_name__icontains=search)|
                    Q(operator__employee_id__icontains=search)|
                    Q(operator__employee_full_name__icontains=search)
                    )       

            paginator = Pagination()
            page = paginator.paginate_queryset(asset_assignments, self.request)
            serializer = AssetAssignmentListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data

        except Exception:
            raise

    @transaction.atomic
    def allocate_asset_request(self, request_pk):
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
            assignment.status = AssetAssignmentStatus.ALLOCATED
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
