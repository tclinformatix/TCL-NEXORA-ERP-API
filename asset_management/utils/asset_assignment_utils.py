from system_manager.utils.metadata_builder import MetadataBuilder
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
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.db.models import Q
from audit.models import CRUDLog
from sync_consumer.utils import HRMServiceClient
from django.utils.timezone import localtime
from django.db import DatabaseError 
from audit.utils import _format_field_name,_format_change_display
import logging

logger = logging.getLogger(__name__)

class AssetAssignmentUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = UserAccessServiceUtils(self.request).get_user_company()[1]
        self.user_location,self.user_locations = UserAccessServiceUtils(self.request).get_user_location()

    def utility_informations(self):
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        if builder.wants('static'):
            builder.add_choices('status', AssetAssignmentStatus.choices)
            builder.add_companies(self.user_companies)
        if builder.wants('assets'):
            builder.add_page('assets', Asset.objects.filter(
                company__id=builder.require_company(), status__in=[AssetStatus.ACTIVE, AssetStatus.IDLE],
                current_location__in=self.user_locations).order_by('-created_at'),
                lambda objs: [{'asset_pk': a.pk, 'asset_code': a.asset_code, 'asset_name': a.name} for a in objs],
                ['asset_code', 'name'])
        if builder.wants('locations'):
            builder.add_page('locations', LocationModelSnapshot.objects.filter(
            company_reference_id=CompanyModelSnapShot.objects.get(id=builder.require_company()).reference_id,
            reference_id__in=[loc.reference_id for loc in self.user_locations],
        ).order_by('location_name'),
                             lambda objs: LocationModelSnapshotListSerializer(objs, many=True).data, ['location_name'])
        if builder.wants('projects'):
            builder.add_page('projects', Project.objects.filter(project_type__company__id=builder.require_company(),
                                project_location__in=self.user_locations).order_by('-created_at'),
                             lambda objs: [{'project_code': p.project_code, 'project_name': p.project_name} for p in objs],
                             ['project_code', 'project_name'], search_param='project_search')
        if builder.wants('employees'):
            builder.add_page('employees', EmployeeModelSnapshot.objects.filter(
            company_reference_id=CompanyModelSnapShot.objects.get(id=builder.require_company()).reference_id,
            employee_status='Active',
            working_location_id__in=[loc.reference_id for loc in self.user_locations],
        ).order_by('employee_full_name'),
                             lambda objs: EmployeeModelSnapshotListSerializer(objs, many=True).data, ['employee_id', 'employee_full_name'],
                             search_param='employee_search')
        if builder.wants('approved_asset_request'):
            # A request has no asset until it is assigned, so it is scoped by its project's
            # location (requests without a project are company-wide).
            builder.add_page('approved_asset_request', AssetRequest.objects.filter(
                Q(project__project_location__in=self.user_locations) | Q(project__isnull=True),
                company__id=builder.require_company(), status=AssetRequestStatus.APPROVED,
            ).order_by('-created_at'),
                lambda objs: AssetRequestListSerializer(objs, many=True).data,
                ['requester__employee_full_name', 'sub_category__name'])
        return builder.build()

    def _get_assets(self,company_id):
        try:
            data = []
            assets = Asset.objects.filter(company__id=company_id,status__in=[AssetStatus.ACTIVE,AssetStatus.IDLE],
                                          current_location__in=self.user_locations).order_by('-created_at')
            for item in assets:
                data.append({
                    'asset_pk':item.pk,
                    'asset_code':item.asset_code,
                    'asset_name':item.name
                })
            return data
        except Exception:
            raise

    
    def _get_approved_asset_requests(self,company_id):
        try:  
            approved_asset_requests = AssetRequest.objects.filter(company__id=company_id,status=AssetRequestStatus.APPROVED,
                                                                  asset__current_location__in=self.user_locations).order_by('-created_at')
            return AssetRequestListSerializer(approved_asset_requests,many=True).data
        except Exception:
            raise

    def fetch_user_location_ids(self):
        return [loc.reference_id for loc in self.user_locations]

    def _get_locations(self,company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            locations = LocationModelSnapshot.objects.filter(company_reference_id=company.reference_id,
                                                             reference_id__in=self.fetch_user_location_ids())
            return LocationModelSnapshotListSerializer(locations,many=True).data
        except Exception:
            raise

    def _get_projects(self,company_id):
        try:
            data = []
            projects = Project.objects.filter(project_type__company__id=company_id,
                                              project_location__in=self.user_locations).order_by('-created_at')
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
            employees = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id,
                                                             employee_status='Active',
                                                             working_location_id__in=self.fetch_user_location_ids())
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
            assigned_from = self.request.query_params.get('assigned_from',None)
            assigned_to = self.request.query_params.get('assigned_to',None)
            location_id = self.request.query_params.get("location_id")
            project_code = self.request.query_params.get("project_code")
            operator_employee_id = self.request.query_params.get("operator_employee_id")
            status = self.request.query_params.get("status")
            search = self.request.query_params.get("search")

            if assigned_from:
                assigned_from = parse_date(assigned_from)
            if assigned_to:
                assigned_to = parse_date(assigned_to)

            SystemManager._check_user_company_permission(self.user_companies,company_id)

            asset_assignments = AssetAssignment.objects.filter(asset__company__id=company_id,
                                                               asset__current_location__in=self.user_locations).order_by('-created_at')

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

            vdata = serializer.validated_data
            asset = vdata['asset']
            req   = vdata.get('request')

            if req:
                try:
                    assignment = AssetAssignment.objects.select_related('asset', 'asset__company').get(request=req)
                except AssetAssignment.DoesNotExist:
                    raise ValidationError("No pending assignment found for this request.")

                if assignment.status != AssetAssignmentStatus.WAITING_FOR_STOCK:
                    raise ValidationError(
                        f"Assignment is not awaiting allocation. Current status: {assignment.get_status_display()}."
                    )

                SystemManager._check_user_company_permission(self.user_companies, req.company.pk)

                assignment.asset       = asset
                assignment.operator    = vdata['operator']
                assignment.assigned_to = vdata.get('assigned_to')
                assignment.location    = vdata.get('location')
                assignment.project     = vdata.get('project')
                assignment.notes       = vdata.get('notes', '')
                assignment.condition   = vdata.get('condition', '')
                assignment.status      = AssetAssignmentStatus.ASSIGNED
                assignment.save()
            else:
                SystemManager._check_user_company_permission(self.user_companies, asset.company.pk)

                assignment = AssetAssignment.objects.create(
                    asset       = asset,
                    operator    = vdata['operator'],
                    assigned_to = vdata.get('assigned_to'),
                    location    = vdata.get('location'),
                    project     = vdata.get('project'),
                    notes       = vdata.get('notes', ''),
                    condition   = vdata.get('condition', ''),
                    status      = AssetAssignmentStatus.ASSIGNED,
                )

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
                instance = AssetAssignment.objects.get(pk=assignment_pk, asset__company__in=self.user_companies
                )
            except AssetAssignment.DoesNotExist:
                raise ValidationError(f"Asset Assignment with id {assignment_pk} not found.")

            company = CompanyModelSnapShot.objects.get(reference_id=instance.operator.company_reference_id)
            SystemManager._check_user_company_permission(self.user_companies,company.pk)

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
            if instance.status == AssetAssignmentStatus.REMOVED:
                raise ValidationError("Asset Assignment is already removed.")

            SystemManager._check_user_company_permission(self.user_companies,instance.asset.company.pk)

            asset = instance.asset
            instance.status = AssetAssignmentStatus.REMOVED
            instance.assigned_to = timezone.now().date()
            instance.save(update_fields=['status','assigned_to'])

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
        try:
            asset_assignment = SystemManager.validate_user_access(AssetAssignment,pk,self.user_companies,{"asset__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(asset_assignment).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_assignment_id":str(asset_assignment.pk),
                    "total_changes":0,
                    "message":"No history available for this asset assignment",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":localtime(log_entry.timestamp).isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        old_value=change_data.get('old','N/A')
                        new_value=change_data.get('new','N/A')
                        
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "Asset Assignment created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Assignment deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "asset_assignment_pk":asset_assignment.pk,
                "asset_name":asset_assignment.asset.name,
                "assigned_from":asset_assignment.assigned_from,
                "assigned_to":asset_assignment.assigned_to,
                "location":asset_assignment.location.location_name if asset_assignment.location else "",
                "project":asset_assignment.project.project_name if asset_assignment.project else "",
                "operator":asset_assignment.operator.employee_full_name if asset_assignment.operator else "",
                "notes":asset_assignment.notes,
                "request":asset_assignment.request.requester.employee_full_name,
                "condition":asset_assignment.condition,
                "status":asset_assignment.status,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Assignment")
            
            return response_data
        
        except AssetAssignment.DoesNotExist:
            logger.warning(f"Asset Assignment with ID {pk} does not exist.")
            raise ValidationError(f"Asset Assignment with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Assignment history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Assignment history: {str(e)}", exc_info=True)
            raise
