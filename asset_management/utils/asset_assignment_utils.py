from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone

from ..models import (
    AssetRequest, AssetRequestStatus,
    AssetAssignment, AssetAssignmentStatus,
    Asset,AssetStatus
)
from ..serializers.asset_assignment_serializer import (
    AssetAssignmentListSerializer,
    AssetAssignmentDetailsSerializer,
    AssetAssignmentCreateSerializer,
    AssetAssignmentUpdateSerializer,
)
from ..serializers.asset_request.asset_request_serializer import AssetRequestListSerializer
from snapshot.models import EmployeeModelSnapshot, LocationModelSnapshot, CompanyModelSnapShot
from snapshot.serializers import (LocationModelSnapshotListSerializer,EmployeeModelSnapshotListSerializer)
from project_management.models import Project
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from django.utils.dateparse import parse_date
from django.utils.timezone import localtime
from django.db.models import Q
from sync_consumer.utils import HRMServiceClient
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

            if company_id:
                informations['locations'] = self._get_locations(company_id)
                informations['projects'] = self._get_projects(company_id)
                informations['employees'] = self._get_employee_list(company_id)
                informations['approved_asset_request'] = self._get_approved_asset_requests(company_id)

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

            SystemManager._check_user_company_permission(self.user_companies,company_id)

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

    def get_asset_assignment(self,asset_assignment_pk):
        try:
            instance = SystemManager.validate_user_access(AssetAssignment,asset_assignment_pk,self.user_companies,{"asset__company__in":self.user_companies})
        except AssetAssignment.DoesNotExist:
            raise ValidationError(f"Asset Assignment with id {asset_assignment_pk} not found.")
        return AssetAssignmentDetailsSerializer(instance).data

    @transaction.atomic
    def assign_asset(self):
        try:
            serializer = AssetAssignmentCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)

            vdata    = serializer.validated_data
            asset    = vdata['asset']
            req      = vdata['request']

            try:
                assignment = AssetAssignment.objects.select_related('asset','asset__company').select_for_update().get(request=req)
            except AssetAssignment.DoesNotExist:
                raise ValidationError("No pending assignment found for this request.")
            
            if assignment.status != AssetAssignmentStatus.WAITING_FOR_STOCK:
                raise ValidationError(
                    f"Assignment is not awaiting allocation. Current status: {assignment.get_status_display()}."
                )
            
            SystemManager._check_user_company_permission(self.user_companies,assignment.asset.company.pk)
            
            assignment.asset       = asset
            assignment.operator    = vdata['operator']
            assignment.assigned_to = vdata.get('assigned_to')
            assignment.location    = vdata.get('location')
            assignment.project     = vdata.get('project')
            assignment.notes       = vdata.get('notes', '')
            assignment.condition   = vdata.get('condition', '')
            assignment.status      = AssetAssignmentStatus.ASSIGNED
            assignment.save()

            asset.status = AssetStatus.ASSIGNED
            asset.save(update_fields=['status'])

            self._notify_requester(
                assignment,
                "Asset Assigned",
                f"Asset {asset.asset_code} — {asset.name} has been assigned to you.",
            )

            return AssetAssignmentDetailsSerializer(assignment).data
        
        except Exception:
            raise

    @transaction.atomic
    def update_asset_assignment(self, assignment_pk):
        try:
            try:
                instance = AssetAssignment.objects.select_for_update().get(pk=assignment_pk, asset__company__in=self.user_companies
                )
            except AssetAssignment.DoesNotExist:
                raise ValidationError(f"Asset Assignment with id {assignment_pk} not found.")

            SystemManager._check_user_company_permission(self.user_companies,instance.asset.company.pk)

            serializer = AssetAssignmentUpdateSerializer(instance, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)

            vdata     = serializer.validated_data
            new_asset = vdata.get('asset')

            if new_asset and new_asset.pk != (instance.asset_id or -1):
                old_asset = instance.asset
                if old_asset:
                    old_asset.status = AssetStatus.IDLE
                    old_asset.save(update_fields=['status'])
                new_asset.status = AssetStatus.ASSIGNED
                new_asset.save(update_fields=['status'])

            new_assigned_from = vdata.pop('assigned_from', None)
            updated = serializer.save()

            if new_assigned_from:
                AssetAssignment.objects.filter(pk=updated.pk).update(assigned_from=new_assigned_from)
                updated.refresh_from_db(fields=['assigned_from'])

            self._notify_requester(
                instance,
                "Asset Assigned",
                f"Asset {instance.asset.asset_code} — {instance.asset.name} has been assigned to you.",
            )

            return AssetAssignmentDetailsSerializer(updated).data

        except Exception:
            raise

    @transaction.atomic
    def remove_asset_assignment(self, assignment_pk):
        try:
            try:
                instance = AssetAssignment.objects.select_for_update().get(
                    pk=assignment_pk, asset__company__in=self.user_companies
                )
            except AssetAssignment.DoesNotExist:
                raise ValidationError(f"Asset Assignment with id {assignment_pk} not found.")

            SystemManager._check_user_company_permission(self.user_companies,instance.asset.company.pk)

            asset = instance.asset
            instance.status = AssetAssignmentStatus.REMOVED
            instance.assigned_to = timezone.now().date()
            instance.save(update_fields=['status'])

            if asset:
                asset.status = AssetStatus.IDLE
                asset.save(update_fields=['status'])

            self._notify_requester(
                instance,
                "Asset Removed",
                f"Asset {instance.asset.asset_code} — {instance.asset.name} previously assigned to you has been removed.",
            )

            return {"detail": "Asset assignment removed successfully."}

        except Exception:
            raise


    def _notify_requester(self,asset_assignment: AssetAssignment, title: str, description: str):
        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': asset_assignment.operator.employee_id,
            'company_id':  asset_assignment.operator.company_reference_id,
            'link':        f"asset-management/asset-request/{asset_assignment.request.pk}/" if asset_assignment.request else "",
            'title':       title,
            'description': description,
        })

    def get_asset_assignment_history(self,pk):
        pass
