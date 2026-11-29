from system_manager.utils.metadata_builder import MetadataBuilder
from ...models import (AssetRequest,AssetRequestStatus, AssetAssignment,
                       AssetAssignmentStatus,
                       AssetSubCategory,AssetCategory,
                       Asset, AssetStatus)
from django.db import transaction
from system_manager.signatory_layer.models import ERPSignatoryApproval
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from .asset_request_approval_service_utils import AssetRequestApprovalService
from ...serializers.asset_request.asset_request_serializer import (AssetRequestListSerializer,
                                                                   AssetRequestCreateSerializer,
                                                                   AssetRequestDetailSerializer,
                                                                   MyAssetRequestDetailSerializer,
                                                                   AssetRequestUpdateSerializer)
from ...serializers.asset_assignment_serializer import (
    AssetAssignmentCreateSerializer,
    AssetAssignmentDetailsSerializer,
    AssetAssignmentCreateSerializerFromDetailPage
)
from sync_consumer.utils import HRMServiceClient
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from snapshot.models import EmployeeModelSnapshot, LocationModelSnapshot, CompanyModelSnapShot
from snapshot.serializers import (CompanyModelSnapshotListSerializer,
                                  LocationModelSnapshotListSerializer,
                                  EmployeeModelSnapshotListSerializer)
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from project_management.models import Project
from django.db import DatabaseError
from django.db.models import Q
import logging

logger=logging.getLogger(__name__)

class AssetRequestUtils:

    # approve()/reject() block if get_main_status() not in ['draft','pending','submitted','resubmitted']
    _SIGNATORY_STATUS_MAP = {
        AssetRequestStatus.DRAFT:                 'draft',
        AssetRequestStatus.SUBMITTED:             'submitted',
        AssetRequestStatus.APPROVED:              'approved',
        AssetRequestStatus.REJECTED:              'rejected',
    }

    # Statuses that count as "active" for duplicate-request blocking.
    _ACTIVE_STATUSES = [
        AssetRequestStatus.SUBMITTED
    ]

    def __init__(self,request):
        self.request=request
        self.audit_logger=AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_informations_my_asset_request(self):
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        category_id = builder.param('category_id')
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
            builder.add_choices('request_type', AssetRequest.REQUEST_TYPE_CHOICES)
            builder.add_choices('duration_type', AssetRequest.DURATION_CHOICES)
            builder.add_choices('status', AssetRequestStatus.choices)
        if builder.wants('projects'):
            builder.add_page('projects', Project.objects.filter(project_type__company__id=builder.require_company(),
                                project_location__in=self.user_locations).order_by('-created_at'),
                             lambda objs: [{'project_code': p.project_code, 'project_name': p.project_name} for p in objs],
                             ['project_code', 'project_name'], search_param='project_search')
        if builder.wants('categories'):
            builder.add_page('categories', AssetCategory.objects.filter(company__id=builder.require_company()).order_by('-created_at'),
                             lambda objs: [{'id': c.pk, 'name': c.name} for c in objs], ['name', 'code_prefix'])
        if builder.wants('sub_categories') and category_id:
            builder.add_page('sub_categories', AssetSubCategory.objects.filter(category__id=category_id, category__company__id=builder.require_company()).select_related('category').order_by('-created_at'),
                             lambda objs: [{'id': s.pk, 'sub_category_name': s.name, 'category_name': s.category.name}
                                           for s in objs], ['name'])
        return builder.build()

    def utility_informations_asset_request(self):
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        category_id = builder.param('category_id')
        sub_category_id = builder.param('sub_category_id')
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
            builder.add_choices('status', AssetRequestStatus.choices)
        if builder.wants('projects'):
            builder.add_page('projects', Project.objects.filter(project_type__company__id=builder.require_company(),
                                project_location__in=self.user_locations).order_by('-created_at'),
                             lambda objs: [{'project_code': p.project_code, 'project_name': p.project_name} for p in objs],
                             ['project_code', 'project_name'], search_param='project_search')
        if builder.wants('categories'):
            builder.add_page('categories', AssetCategory.objects.filter(company__id=builder.require_company()).order_by('-created_at'),
                             lambda objs: [{'id': c.pk, 'name': c.name} for c in objs], ['name', 'code_prefix'])
        if builder.wants('sub_categories') and category_id:
            builder.add_page('sub_categories', AssetSubCategory.objects.filter(category__id=category_id, category__company__id=builder.require_company()).select_related('category').order_by('-created_at'),
                             lambda objs: [{'id': s.pk, 'sub_category_name': s.name, 'category_name': s.category.name}
                                           for s in objs], ['name'])
        if builder.wants('assets'):
            assets = Asset.objects.filter(company__id=builder.require_company(),
                                          status__in=[AssetStatus.ACTIVE, AssetStatus.IDLE],
                                          current_location__in=self.user_locations).order_by('-created_at')
            if category_id and sub_category_id:
                assets = assets.filter(sub_category__id=sub_category_id)
            builder.add_page('assets', assets,
                             lambda objs: [{'asset_pk': a.pk, 'asset_code': a.asset_code, 'asset_name': a.name} for a in objs],
                             ['asset_code', 'name'])
        if builder.wants('locations'):
            builder.add_page('locations', LocationModelSnapshot.objects.filter(
            company_reference_id=CompanyModelSnapShot.objects.get(id=builder.require_company()).reference_id,
            reference_id__in=[loc.reference_id for loc in self.user_locations],
        ).order_by('location_name'),
                             lambda objs: LocationModelSnapshotListSerializer(objs, many=True).data, ['location_name'])
        if builder.wants('employees'):
            builder.add_page('employees', EmployeeModelSnapshot.objects.filter(
            company_reference_id=CompanyModelSnapShot.objects.get(id=builder.require_company()).reference_id,
            employee_status='Active',
            working_location_id__in=[loc.reference_id for loc in self.user_locations],
        ).order_by('employee_full_name'),
                             lambda objs: EmployeeModelSnapshotListSerializer(objs, many=True).data, ['employee_id', 'employee_full_name'],
                             search_param='employee_search')
        return builder.build()

    def _get_available_assets_for_assign(self, company_id,sub_category_id=None):
        try:
            assets = Asset.objects.filter(company__id=company_id,status__in=[AssetStatus.ACTIVE, AssetStatus.IDLE],
                                          current_location__in=self.user_locations).order_by('-created_at')
            if sub_category_id:
                assets = assets.filter(sub_category__id=sub_category_id)
            return [
                {'asset_pk': a.pk, 'asset_code': a.asset_code, 'asset_name': a.name}
                for a in assets
            ]
        except Exception:
            raise

    def fetch_user_location_ids(self):
        return [loc.reference_id for loc in self.user_locations]

    def _get_locations_for_assign(self, company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            locations = LocationModelSnapshot.objects.filter(company_reference_id=company.reference_id,
                                                             reference_id__in=self.fetch_user_location_ids())
            return LocationModelSnapshotListSerializer(locations, many=True).data
        except Exception:
            raise

    def _get_employees_for_assign(self, company_id):
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
            employees = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id,
                                                             employee_status='Active',
                                                             working_location_id=self.fetch_user_location_ids())
            return EmployeeModelSnapshotListSerializer(employees, many=True).data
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

    def _get_categories(self,company_id):
        try:
            data = []
            categories = AssetCategory.objects.filter(company__id=company_id).order_by('-created_at')
            for item in categories:
                data.append({
                    'id':item.pk,
                    'name':item.name
                })
            return data
        except Exception:
            raise

    def _get_sub_categories(self,company_id,category_id):
        try:
            data = []
            sub_categories = AssetSubCategory.objects.select_related('category').filter(category__id=category_id,category__company__id=company_id).order_by('-created_at')
            for item in sub_categories:
                data.append({
                    'id':item.pk,
                    'sub_category_name':item.name,
                    'category_name':item.category.name
                })
            return data
        except Exception:
            raise


    def get_asset_request_list(self,all=False):
        try:

            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            
            request_type = self.request.query_params.get('request_type')
            duration_type = self.request.query_params.get('duration_type')
            project_code = self.request.query_params.get('project_code')
            category_id = self.request.query_params.get('category_id')
            sub_category_id = self.request.query_params.get('sub_category_id')
            status_ = self.request.query_params.get('status')
            search = self.request.query_params.get('search')

            SystemManager._check_user_company_permission(self.user_companies,company_id)

            if all:
                employee_asset_requests = AssetRequest.objects.filter(company__id=company_id).order_by('-created_at')
            else:
                employee_id = self.request.user.employee_id
                employee_asset_requests = AssetRequest.objects.filter(
                    company__id=company_id,
                    requester__employee_id=employee_id
                ).order_by('-created_at')

            if request_type:
                employee_asset_requests = employee_asset_requests.filter(request_type=request_type)
            if duration_type:
                employee_asset_requests = employee_asset_requests.filter(duration_type=duration_type)
            if project_code:
                employee_asset_requests = employee_asset_requests.filter(project__project_code=project_code)
            if category_id:
                employee_asset_requests = employee_asset_requests.filter(sub_category__category__id=category_id)
            if sub_category_id:
                employee_asset_requests = employee_asset_requests.filter(sub_category__id=sub_category_id)
            if status_:
                employee_asset_requests = employee_asset_requests.filter(status=status_)
            if search:
                employee_asset_requests = employee_asset_requests.filter(
                    Q(request_type__icontains=search)|
                    Q(project__project_code__icontains=search)|
                    Q(sub_category__name__icontains=search)|
                    Q(sub_category__category__name__icontains=search)|
                    Q(status__icontains=search)|
                    Q(duration_type__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(employee_asset_requests, self.request)
            serializer = AssetRequestListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data

        except Exception:
            raise

    def get_asset_request(self,pk):
        try:
            try:
                instance = SystemManager.validate_user_access(AssetRequest,pk,self.user_companies)
            except AssetRequest.DoesNotExist:
                raise ValidationError(f"Asset Request with id {pk} not found.")
            
            return AssetRequestDetailSerializer(instance,context= {'request':self.request}).data
        except Exception:
            raise

    def get_my_asset_request(self,pk):
        try:
            try:
                instance = SystemManager.validate_user_access(AssetRequest,pk,self.user_companies)
            except AssetRequest.DoesNotExist:
                raise ValidationError(f"Asset Request with id {pk} not found.")
            employee_id = self.request.user.username
            if not instance.requester.employee_id == employee_id:
                raise ValidationError(f"Permission Denied")
            return MyAssetRequestDetailSerializer(instance,context= {'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def create_asset_request(self):
        try:
            data = self.request.data.copy()
            data['requester'] = self.request.user
            SystemManager._check_user_company_permission(self.user_companies,data['company'])

            serializer = AssetRequestCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(f"AssetRequest wiht pk:'{instance.pk}' created for company {data['company']}")
            return AssetRequestDetailSerializer(instance,context= {'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_asset_request(self,pk):
        try:
            try:
                instance = AssetRequest.objects.select_related('company').get(id=pk)
            except AssetRequest.DoesNotExist:
                raise ValidationError(f"Asset request with id {pk} not found.")
            SystemManager._check_user_company_permission(self.user_companies,instance.company.id)
            
            data = self.request.data.copy()
            old_data   = AssetRequestDetailSerializer(instance,context= {'request':self.request}).data
            serializer = AssetRequestUpdateSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetRequestDetailSerializer(updated,context= {'request':self.request}).data
            )
            self.audit_logger.log_action(request=self.request, action="UPDATE", instance=updated, changes=changes)
            logger.info(f"Asset Request with pk: {pk} updated.")
            return AssetRequestDetailSerializer(updated,context= {'request':self.request}).data
        except Exception:
            raise  

    @transaction.atomic
    def delete_asset_request(self,pk):
        try:
            try:
                instance = AssetRequest.objects.select_related('company').get(id=pk)
            except AssetRequest.DoesNotExist:
                raise ValidationError(f"Asset request with id {pk} not found.")
            
            if instance.status != AssetRequestStatus.DRAFT:
                raise ValidationError(f"Cannot be deleted, not in draft status. Current status: {instance.get_status_display()}")
            SystemManager._check_user_company_permission(self.user_companies,instance.company.id)

            ERPSignatoryApproval.objects.filter(task_object_id=instance.pk).delete()
            instance.delete()
            logger.info(f"Asset Request with {pk} deleted.")

        except Exception:
            raise

    @transaction.atomic
    def submit(self,asset_request_pk):
        """
        Validates and submits a DRAFT request.
        Transitions DRAFT → SUBMITTED and builds the full approval chain.

        line_manager: EmployeeModelSnapshot — required for PERSONAL requests.
                      The view layer must resolve this from HRM before calling.
        """
        asset_request = AssetRequest.objects.get(pk=asset_request_pk)

        #TODO: Add method tog et employee line managers
        line_managers = [EmployeeModelSnapshot.objects.get(employee_id="TCL10095")] # self.get_line_manager()

        if asset_request.status != AssetRequestStatus.DRAFT:
            raise ValidationError(
                f"Only draft requests can be submitted. Current status: {asset_request.status.lower()}."
            )

        if asset_request.request_type == AssetRequest.REQUEST_PERSONAL and not line_managers:
            raise ValidationError("Line manager is required for personal asset requests.")

        if asset_request.request_type == AssetRequest.REQUEST_PROJECT and not asset_request.project_id:
            raise ValidationError("Project is required for project-type requests.")

        duplicate = AssetRequest.objects.filter(
            requester=asset_request.requester,
            sub_category=asset_request.sub_category,
            status__in=AssetRequestUtils._ACTIVE_STATUSES,
        ).exclude(pk=asset_request.pk).exists()
        if duplicate:
            raise ValidationError(
                "An active request for this asset subcategory already exists."
            )

        # build signtory
        AssetRequestApprovalService.build_approvals(asset_request, line_managers=line_managers)

        asset_request.status = AssetRequestStatus.SUBMITTED
        asset_request.save(update_fields=['status', 'updated_at'])

        AssetRequestUtils._notify_requester(
            asset_request,
            "Asset Request Submitted",
            f"Your Asset Request for {asset_request.sub_category.name} has been submitted and is Pending Approvals.",
        )

        return True, AssetRequestDetailSerializer(asset_request,context={'request':self.request}).data

    @transaction.atomic
    def resubmit(self,asset_request_pk):
        """
        Called when a requester resubmits after MODIFICATION_REQUIRED.
        Deletes existing approvals and rebuilds the full chain from scratch.

        line_manager: required for PERSONAL requests (same rule as submit).
        """

        asset_request = AssetRequest.objects.get(pk=asset_request_pk)

        #TODO: Add method to get employee line managers
        line_managers = [EmployeeModelSnapshot.objects.get(employee_id="TCL10095")] # self.get_line_manager()

        if asset_request.status != AssetRequestStatus.REJECTED:
            raise ValidationError(
               f"Can not resubmit. You can resubmit once it has been rejected by the approvers. Current status: {asset_request.get_status_display()}"
            )

        if asset_request.request_type == AssetRequest.REQUEST_PERSONAL and not line_managers:
            raise ValidationError("Line manager is required for personal asset requests.")

        reset, message = ERPSignatoryApproval.reset_all_approvals(asset_request)
        if not reset:
            raise ValidationError(f"Cannot reset approvals: {message}")


        asset_request.status = AssetRequestStatus.SUBMITTED
        asset_request.save(update_fields=['status', 'updated_at'])

        AssetRequestUtils._notify_requester(
            asset_request,
            "Asset Request Resubmitted",
            f"Your asset request for {asset_request.sub_category.name} has been resubmitted.",
        )

        return True, AssetRequestDetailSerializer(asset_request,context={'request':self.request}).data

    @staticmethod
    def get_main_status(task_object_id):
        request = AssetRequest.objects.get(pk=task_object_id)
        return AssetRequestUtils._SIGNATORY_STATUS_MAP.get(
            request.status,
            request.status.lower()  
        )
    
    @staticmethod
    def get_subcategory_custodians(asset_request: AssetRequest):
        subcategory = asset_request.sub_category
        assets = Asset.objects.filter(sub_category=subcategory)
        custodians = set()
        for asset in assets:
            if asset.custodian:
                custodians.add(asset.custodian)
        return list(custodians)

    @transaction.atomic
    @staticmethod
    def post_approval_logic(task_object_id):
        request = AssetRequest.objects.select_related('sub_category', 'requester').get(pk=task_object_id)
        request.status = AssetRequestStatus.APPROVED
        request.save(update_fields=['status', 'updated_at'])

        AssetRequestUtils._notify_requester(
            request,
            "Asset Request Approved",
            f"Your Asset Request for {request.sub_category.name} has been approved and is Pending Allocation.",
        )

        AssetAssignment.objects.get_or_create(
            request=request,
            defaults={'status': AssetAssignmentStatus.WAITING_FOR_STOCK}
        )

        # Nottify all sub category asset custodians
        custodians = AssetRequestUtils.get_subcategory_custodians(request)
        hrm_server = HRMServiceClient()
        responsibles = None

        for responsible in custodians:
            hrm_server.post('sync_provider/send-notification/', {
                'employee_id': responsible.employee_id,
                'company_id':  responsible.company_reference_id,
                'link':        f"asset-management/all-asset-requests/79?company=9dbef4fc-f248-4a40-bfe6-a1454436b893",
                'title':       "Asset Request Ready for Allocation",
                'description': f"Approved asset request for {request.sub_category.name} is awaiting allocation for the subcategory {request.sub_category.name}.",
            })

    @transaction.atomic
    @staticmethod
    def post_rejection_logic(task_object_id):
        request = AssetRequest.objects.select_related('sub_category', 'requester').get(pk=task_object_id)
        request.status = AssetRequestStatus.REJECTED
        request.save(update_fields=['status', 'updated_at'])

        asset_assignment = AssetAssignment.objects.filter(request=request).first()
        if asset_assignment and asset_assignment.status in [AssetAssignmentStatus.ASSIGNED, AssetAssignmentStatus.REMOVED]:
            raise ValidationError(f"Cannot reject now, as asset already {asset_assignment.get_status_display()}.")


        AssetRequestUtils._notify_requester(
            request,
            "Asset Request Rejected",
            f"Your Asset Request for {request.sub_category.name} has been Rejected. Modify and resubmit if required.",
        )

    @transaction.atomic
    @staticmethod
    def _notify_requester(asset_request: AssetRequest, title: str, description: str):
        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': asset_request.requester.employee_id,
            'company_id':  asset_request.requester.company_reference_id,
            'link':        f"asset-management/my-asset-requests/{asset_request.pk}?company={asset_request.company.pk}",
            'title':       title,
            'description': description,
        })

    @transaction.atomic
    def assign_asset_from_request(self, asset_request_pk):
        try:
            try:
                asset_request = AssetRequest.objects.select_related('company', 'sub_category', 'requester').get(pk=asset_request_pk)
            except AssetRequest.DoesNotExist:
                raise ValidationError(f"Asset Request with id {asset_request_pk} not found.")

            SystemManager._check_user_company_permission(self.user_companies, asset_request.company.id)

            if asset_request.status != AssetRequestStatus.APPROVED:
                raise ValidationError(
                    f"Only approved asset requests can have an asset assigned. Current status: {asset_request.get_status_display()}."
                )

            try:
                assignment = AssetAssignment.objects.select_related('asset', 'asset__company').get(request=asset_request)
            except AssetAssignment.DoesNotExist:
                raise ValidationError("No pending assignment record found for this request.")

            if assignment.status != AssetAssignmentStatus.WAITING_FOR_STOCK:
                raise ValidationError(
                    f"Cannot assign — assignment is not waiting for stock. Current status: {assignment.get_status_display()}."
                )

            data = self.request.data.copy()
            data['request'] = asset_request_pk
            serializer = AssetAssignmentCreateSerializerFromDetailPage(data=data)
            serializer.is_valid(raise_exception=True)

            vdata = serializer.validated_data
            asset = vdata['asset']

            assignment.asset       = asset
            assignment.operator    =  asset_request.requester
            assignment.assigned_to = vdata.get('assigned_to')
            assignment.location    = vdata.get('location')
            assignment.project     = vdata.get('project')
            assignment.notes       = vdata.get('notes', '')
            assignment.condition   = vdata.get('condition', '')
            assignment.status      = AssetAssignmentStatus.ASSIGNED
            assignment.save()

            asset.status = AssetStatus.ASSIGNED
            asset.save(update_fields=['status'])

            AssetRequestUtils._notify_requester(
                asset_request,
                "Asset Assigned",
                f"Asset {asset.asset_code} — {asset.name} has been assigned to you.",
            )

            logger.info(f"Asset {asset.asset_code} assigned to AssetRequest pk:{asset_request_pk}")
            return AssetAssignmentDetailsSerializer(assignment).data

        except Exception:
            raise

    def get_asset_request_history(self,pk):
        try:
            asset_request = SystemManager.validate_user_access(AssetRequest,pk,self.user_companies)
            history_queryset = CRUDLog.objects.for_object(asset_request).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_request_id":str(asset_request),
                    "total_changes":0,
                    "message":"No history available for this Asset Request",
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
                    entry["summary"] = "Asset Request created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Request deleted"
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
                "asset_request_id":asset_request.pk,
                "company":asset_request.company.pk,
                "request_type":asset_request.request_type,
                "requester":f"{asset_request.requester.employee_full_name}({asset_request.requester.employee_id})",
                "project":asset_request.project.project_name if asset_request.project else "",
                "sub_category":asset_request.sub_category.name,
                "quantity":str(asset_request.quantity),
                "description":asset_request.description,
                "justification":asset_request.justification,
                "required_date":asset_request.required_date,
                "duration_type":asset_request.get_duration_type_display(),
                "duration_months":asset_request.duration_months,
                "status":asset_request.get_status_display(),
                "created_at":localtime(asset_request.created_at),
                "updated_at":localtime(asset_request.updated_at),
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Request")
            
            return response_data
        
        except AssetRequest.DoesNotExist:
            logger.warning(f"Asset Request with ID {pk} does not exist.")
            raise ValidationError(f"Asset Request with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Request history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Request history: {str(e)}", exc_info=True)
            raise
