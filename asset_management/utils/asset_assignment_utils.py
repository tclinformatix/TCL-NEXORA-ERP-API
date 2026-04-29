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
from ..serializers.asset_assignment_serializer import (AssetAssignmentListSerializer,AssetAssignmentDetailsSerializer)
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

    def get_asset_assignment(self,asset_assignment_pk):
        try:
            instance = SystemManager.validate_user_access(AssetAssignment,asset_assignment_pk,self.user_companies,{"asset__company__in":self.user_companies})
        except AssetAssignment.DoesNotExist:
            raise ValidationError(f"Asset Assignment with id {asset_assignment_pk} not found.")
        return AssetAssignmentDetailsSerializer(instance).data

    @transaction.atomic
    def assign_asset(self):
        try:
            data = self.request.data

            asset_request_pk = data.get('asset_request_pk',None)
            asset_id = data.get('asset_id')
            if not asset_id:
                raise ValidationError("Asset ID is required.")
            location = None
            if data.get('location_id'):
                location = LocationModelSnapshot.objects.get(pk=data['location_id'])
            condition = data.get('condition', '')
            notes = data.get('notes', '')
            assigned_to = data.get('expected_return_date') or None

            if asset_request_pk:
                asset_request = AssetRequest.objects.select_related('company', 'sub_category', 'requester').get(pk=asset_request_pk)
                if asset_request.status != AssetRequestStatus.APPROVED:
                    raise ValidationError("Only Approved requests can be assigned.")
            else:
                asset_request = None

            try:
                asset = Asset.objects.select_related('company').get(pk=asset_id)
            except Asset.DoesNotExist:
                raise 
            if asset.status not in [AssetStatus.ACTIVE, AssetStatus.IDLE]:
                raise ValidationError(f"Asset {asset.asset_code} is not available. Current status: {asset.get_status_display()}.")
            
            if not asset_request:
                assignment = AssetAssignment.objects.create(asset=asset)
            else:
                assignment = AssetAssignment.objects.get(request=asset_request)
            
            SystemManager._check_user_company_permission(self.user_companies, asset.company.id)

            operator = asset_request.requester
            assignment.asset = asset
            assignment.operator = operator
            assignment.location = location
            assignment.condition = condition
            assignment.notes = notes
            assignment.assigned_from = localtime(timezone.now().date())
            assignment.assigned_to = assigned_to
            assignment.status = AssetAssignmentStatus.ASSIGNED

            assignment.save()

            asset.status = AssetStatus.ASSIGNED
            asset.save(update_fields=['status','updated_at'])

            self._notify_requester(
                assignment,
                "Asset Assigned",
                f"Asset {asset.asset_code} ({asset.name}) has been assigned to you.",
            )

            self.audit_logger.log_action(request=self.request, action='UPDATE', instance=assignment)
            return True, "Asset assigned successfully."
        
        except Exception:
            raise

    @transaction.atomic
    def update_asset_assignment(self, assignment_pk):
        try:
            data = self.request.data

            assignment = AssetAssignment.objects.select_related(
                'asset', 'asset__company', 'request'
            ).get(pk=assignment_pk)

            SystemManager._check_user_company_permission(self.user_companies, assignment.asset.company.id)

            if assignment.status != AssetAssignmentStatus.ASSIGNED:
                raise ValidationError("Only Assigned Asset Assignments can be updated.")

            old_asset = assignment.asset

            new_asset_id = data.get('asset_id')
            if new_asset_id and str(new_asset_id) != str(old_asset.pk):
                try:
                    new_asset = Asset.objects.select_related('company').get(pk=new_asset_id)
                except Asset.DoesNotExist:
                    raise ValidationError("Asset not found.")
                if new_asset.status not in [AssetStatus.ACTIVE, AssetStatus.IDLE]:
                    raise ValidationError(
                        f"Asset {new_asset.asset_code} is not available. "
                        f"Current status: {new_asset.get_status_display()}."
                    )
                old_asset.status = AssetStatus.IDLE
                old_asset.save(update_fields=['status', 'updated_at'])
                new_asset.status = AssetStatus.ASSIGNED
                new_asset.save(update_fields=['status', 'updated_at'])
                assignment.asset = new_asset


            if 'location_id' in data:
                assignment.location = (LocationModelSnapshot.objects.get(pk=data['location_id']) if data['location_id'] else None)

            if 'project_id' in data:
                assignment.project = (Project.objects.get(pk=data['project_id'])if data['project_id'] else None)

            if 'operator_id' in data:
                operator = (EmployeeModelSnapshot.objects.get(pk=data['operator_id'])if data['operator_id'] else None)
                assignment.operator = operator
                
            if data.get('assigned_from'):
                parsed_from = parse_date(data['assigned_from'])
                if not parsed_from:
                    raise ValidationError("Invalid assigned_from date format.")
                assignment.assigned_from = parsed_from

            if 'assigned_to' in data:
                assignment.assigned_to = parse_date(data['assigned_to']) if data['assigned_to'] else None

            if 'notes' in data:
                assignment.notes = data['notes']

            if 'condition' in data:
                assignment.condition = data['condition']

            if 'operator_id' in data:
                self._notify_requester(
                    assignment,
                    "Asset Assigned",
                    f"Asset {assignment.asset.asset_code} ({assignment.asset.name}) has been assigned to you.",
                )

            if assignment.request and 'request_id' in data:
                assignment.request = AssetRequest.objects.get(pk=data.get('request_id'))
                if assignment.request.requester != assignment.operator:
                    raise ValidationError("Operator and Requester must be same")
                assignment.request.save(update_fields=['updated_at'])

            assignment.save()

            self.audit_logger.log_action(request=self.request, action='UPDATE', instance=assignment)
            return True, "Asset assignment updated successfully."

        except Exception:
            raise

    @transaction.atomic
    def remove_asset_assignment(self,assignment_pk):
        try:
            assignment = AssetAssignment.objects.get(pk=assignment_pk)
            SystemManager._check_user_company_permission(self.user_companies, assignment.asset.company.id)

            assignment.asset.status = AssetStatus.IDLE
            assignment.assigned_to = localtime(timezone.now().date())
            assignment.asset.save()

            assignment.status = AssetAssignmentStatus.REMOVED
            assignment.save()
            self._notify_requester(assignment,"Asset Removed",f"Asset {assignment.asset.asset_code} ({assignment.asset.name}) has been removed from your assignation.",)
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
