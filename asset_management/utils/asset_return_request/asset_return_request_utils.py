from system_manager.utils.metadata_builder import MetadataBuilder
import logging
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from audit.mixins import AuditLogMixin
from ...models import (
    AssetReturnRequest,
    AssetAssignment,
    AssetAssignmentStatus,
    AssetStatus,
    ReturnRequestStatus,
    AssetCategory,
    AssetSubCategory
)
from ...serializers.asset_sub_category_serializer import AssetSubCategoryListSerializer
from ...serializers.asset_category_serializer import AssetCategoryListSerializer
from ...serializers.asset_return_request_serializer import (AssetReturnRequestListSerializer,AssetReturnRequestDetailsSerializer,
                                                            MyAssetReturnRequestDetailsSerializer,
                                                           AssetReturnRequestCreateSerializer,AssetReturnRequestUpdateSerializer)
from ...serializers.asset_assignment_serializer import AssetAssignmentListSerializer
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from django.utils.dateparse import parse_date
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from django.contrib.contenttypes.models import ContentType
from system_manager.signatory_layer.models import ERPSignatoryApproval
from .asset_return_request_approval_service_utils import AssetReturnRequestApprovalService
from sync_consumer.utils import HRMServiceClient
from snapshot.serializers import CompanyModelSnapshotListSerializer

logger = logging.getLogger(__name__)


class AssetReturnRequestUtils:

    def __init__(self, request):
        self.request      = request
        self.audit_logger = AuditLogMixin()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_information(self):
        builder = MetadataBuilder(self.request)
        category_id = builder.param('category_id')
        sub_category_id = builder.param('sub_category_id')
        if builder.wants('static'):
            builder.add_choices('status', ReturnRequestStatus.choices)
            builder.add_companies(self.user_companies)
        if builder.wants('categories'):
            builder.add_page('categories', AssetCategory.objects.filter(company__id=builder.require_company()).order_by('-created_at'),
                             lambda objs: AssetCategoryListSerializer(objs, many=True).data, ['name', 'code_prefix'])
        if builder.wants('sub_categories') and category_id:
            builder.add_page('sub_categories', AssetSubCategory.objects.filter(category__id=category_id, category__company__id=builder.require_company()).order_by('-created_at'),
                             lambda objs: AssetSubCategoryListSerializer(objs, many=True).data, ['name'])
        if builder.wants('assignments') and category_id and sub_category_id:
            builder.add_page('assignments', AssetAssignment.objects.filter(
                asset__company__id=builder.require_company(),
                operator__employee_id=self.request.user.employee_id,
                status=AssetAssignmentStatus.ASSIGNED,
                asset__category__id=category_id,
                asset__sub_category__id=sub_category_id).order_by('-created_at'),
                lambda objs: AssetAssignmentListSerializer(objs, many=True).data, ['asset__asset_code', 'asset__name'])
        return builder.build()

    def _get_assignments(self,company_id,categroy_id,sub_category_id):
        try:
            employee_id = self.request.user.employee_id
            assignment = AssetAssignment.objects.filter(asset__company__id=company_id,operator__employee_id=employee_id,
                                                        status=AssetAssignmentStatus.ASSIGNED,
                                                        asset__category__id=categroy_id,
                                                        asset__sub_category__id=sub_category_id)
            return AssetAssignmentListSerializer(assignment,many=True).data
        except Exception:
            raise

    def _get_asset_categories(self,company_id):
        try:
            categories = AssetCategory.objects.filter(company__id=company_id).order_by('-created_at')
            return AssetCategoryListSerializer(categories,many=True).data
        except Exception:
            raise
    
    def _get_asset_sub_categories(self,company_id,category_id):
        try:
            sub_categories = AssetSubCategory.objects.filter(category__id=category_id,category__company__id=company_id).order_by('-created_at')
            return AssetSubCategoryListSerializer(sub_categories,many=True).data
        except Exception:
            raise
    
    def fetch_list(self,all=False):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            
            assignment_id = self.request.query_params.get('assignment_id')
            category_id = self.request.query_params.get('category_id')
            sub_category_id = self.request.query_params.get('sub_category_id')
            status_ = self.request.query_params.get('status')
            search = self.request.query_params.get('search')
            
            SystemManager._check_user_company_permission(self.user_companies,company_id)

            if all:
                qs = AssetReturnRequest.objects.filter(assignment__asset__company__id=company_id).order_by('-created_at')
            else:
                employee_id = self.request.user.employee_id
                qs = AssetReturnRequest.objects.filter(
                    assignment__asset__company__id=company_id,
                    assignment__operator__employee_id=employee_id
                ).order_by('-created_at')

            if assignment_id:
                qs = qs.filter(assignment__id=assignment_id)
            if category_id:
                qs = qs.filter(assignment__asset__category__id=category_id)
            if sub_category_id:
                qs = qs.filter(assignment__asset__sub_category__id=sub_category_id)
            if status_:
                qs = qs.filter(status=status_)
            if search:
                qs = qs.filter(
                    Q(assignment__asset__name__icontains=search)|
                    Q(assignment__asset__asset_code__icontains=search)|
                    Q(assignment__asset__category__name__icontains=search)|
                    Q(assignment__asset__sub_category__name__icontains=search)|
                    Q(status__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = AssetReturnRequestListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data

        except Exception:
            raise

    def get_asset_return_request(self,pk):
        try:
            try:
                instance = SystemManager.validate_user_access(AssetReturnRequest,pk,self.user_companies,{"assignment__asset__company__in":self.user_companies})
            except AssetReturnRequest.DoesNotExist:
                raise ValidationError(f"Asset Return Request with id {pk} not found.")
            return AssetReturnRequestDetailsSerializer(instance,context= {'request':self.request}).data
        except Exception:
            raise

    def get_my_asset_return_request(self,pk):
        try:
            try:
                instance = SystemManager.validate_user_access(AssetReturnRequest,pk,self.user_companies,{"assignment__asset__company__in":self.user_companies})
            except AssetReturnRequest.DoesNotExist:
                raise ValidationError(f"Asset Return Request with id {pk} not found.")
            employee_id = self.request.user.username
            if not instance.assignment.operator.employee_id == employee_id:
                raise ValidationError("Permission Denied")
            return MyAssetReturnRequestDetailsSerializer(instance,context= {'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            data = self.request.data.copy()

            assignment_id = data['assignment']
            assignment = AssetAssignment.objects.select_related(
                'asset__company', 'request__sub_category'
            ).get(id=assignment_id)
            SystemManager._check_user_company_permission(self.user_companies, assignment.asset.company.pk)

            if not self.request.user.is_superuser:
                employee_id = self.request.user.employee_id
                if assignment.operator.employee_id != employee_id:
                    raise ValidationError("You did not request for this asset previously.")
            else:
                raise ValidationError("Admin cannot create request")

            if assignment.status != AssetAssignmentStatus.ASSIGNED:
                raise ValidationError("Can only create a return request for an active (Assigned) assignment.")

            serializer = AssetReturnRequestCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            # TODO: resolve actual line managers from HRM
            line_managers = None # [EmployeeModelSnapshot.objects.get(employee_id="TCL10095")]
            AssetReturnRequestApprovalService.build_approvals(instance, line_managers=line_managers)

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(f"AssetReturnRequest with pk '{instance.pk}' created for company {assignment.asset.company.pk}")
            return AssetReturnRequestDetailsSerializer(instance,context= {'request':self.request}).data

        except Exception:
            raise
    
    @transaction.atomic
    def update_request(self, pk):
        try:
            try:
                instance = AssetReturnRequest.objects.select_related('assignment__asset__company').get(id=pk)
            except AssetReturnRequest.DoesNotExist:
                raise ValidationError(f"Asset Return Request with id {pk} not found.")

            SystemManager._check_user_company_permission(self.user_companies, instance.assignment.asset.company.pk)

            if not self.request.user.is_superuser:
                employee_id = self.request.user.employee_id
                if instance.assignment.operator.employee_id != employee_id:
                    raise ValidationError("You did not request for this asset previously.")
            else:
                raise ValidationError("Admin cannot update request")

            content_type = ContentType.objects.get_for_model(AssetReturnRequest)
            has_actioned = ERPSignatoryApproval.objects.filter(
                task_content_type=content_type,
                task_object_id=str(instance.pk),
                status__in=['Approved', 'Rejected'],
            ).exists()
            if has_actioned:
                raise ValidationError(
                    "This request cannot be edited — one or more signatories have already approved or rejected it."
                )

            data = self.request.data.copy()
            old_data   = AssetReturnRequestDetailsSerializer(instance,context= {'request':self.request}).data
            serializer = AssetReturnRequestUpdateSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data, new_data=AssetReturnRequestDetailsSerializer(updated,context= {'request':self.request}).data
            )
            self.audit_logger.log_action(request=self.request, action="UPDATE", instance=updated, changes=changes)
            logger.info(f"AssetReturnRequest with pk: {pk} updated.")
            return AssetReturnRequestDetailsSerializer(updated,context= {'request':self.request}).data

        except Exception:
            raise
    
    @transaction.atomic
    def delete_request(self,pk):
        try:
            try:
                instance = AssetReturnRequest.objects.select_related('assignment__asset__company').get(id=pk)
            except AssetReturnRequest.DoesNotExist:
                raise ValidationError(f"Asset Return Request with id {pk} not found.")
            
            SystemManager._check_user_company_permission(self.user_companies,instance.assignment.asset.company.pk)

            if instance.status not in [ReturnRequestStatus.PENDING]:
                raise ValidationError(f"Request status cannot be delete now. Current status: {instance.get_status_display()}")
            
            instance.delete()
        except Exception:
            raise

    @staticmethod
    def get_main_status(task_object_id):
        instance = AssetReturnRequest.objects.get(pk=task_object_id)
        return instance.status.lower()

    @transaction.atomic
    @staticmethod
    def post_approval_logic(task_object_id):
        return_request = AssetReturnRequest.objects.select_related(
            'assignment__asset', 'assignment__request__sub_category'
        ).get(pk=task_object_id)

        return_request.status = ReturnRequestStatus.APPROVED
        return_request.save(update_fields=['status', 'updated_at'])

        assignment = return_request.assignment
        assignment.status      = AssetAssignmentStatus.REMOVED
        assignment.assigned_to = timezone.now().date()
        assignment.save(update_fields=['status', 'assigned_to', 'updated_at'])

        asset = assignment.asset
        asset.status    = AssetStatus.IDLE
        asset.save(update_fields=['status','updated_at'])

        AssetReturnRequestUtils._notify_requester(
            return_request,
            "Asset Return Request Approved",
            f"Your return request for asset {asset.name} ({asset.asset_code}) has been approved.",
        )

    @transaction.atomic
    @staticmethod
    def post_rejection_logic(task_object_id):
        return_request = AssetReturnRequest.objects.select_related(
            'assignment__asset'
        ).get(pk=task_object_id)

        return_request.status = ReturnRequestStatus.REJECTED
        return_request.save(update_fields=['status', 'updated_at'])

        AssetReturnRequestUtils._notify_requester(
            return_request,
            "Asset Return Request Rejected",
            f"Your return request for asset {return_request.assignment.asset.name} "
            f"({return_request.assignment.asset.asset_code}) has been rejected.",
        )

    @staticmethod
    def _notify_requester(return_request: AssetReturnRequest, title: str, description: str):
        requester = return_request.assignment.request.requester if return_request.assignment.request else None
        if not requester:
            return
        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': requester.employee_id,
            'company_id':  requester.company_reference_id,
            'link':        f"asset-management/my-asset-requests/{return_request.pk}?company={return_request.assignment.asset.company.pk}",
            'title':       title,
            'description': description,
        })

    def get_asset_return_request_history(self, pk):
        try:
            asset_return_request = SystemManager.validate_user_access(AssetReturnRequest,pk,self.user_companies)
            history_queryset = CRUDLog.objects.for_object(asset_return_request).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "asset_return_request_id":str(asset_return_request.pk),
                    "total_changes":0,
                    "message":"No history available for this asset return request",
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
                    entry["summary"] = "Asset Return Request created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Asset Return Request deleted"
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
                "asset_return_request_id":asset_return_request.pk,
                "assignment_id":asset_return_request.assignment.pk,
                "reason":asset_return_request.reason,
                "condition":asset_return_request.condition,
                "status":asset_return_request.get_status_display(),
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Asset Return Request")
            
            return response_data
        
        except AssetReturnRequest.DoesNotExist:
            logger.warning(f"Asset Return Request with ID {pk} does not exist.")
            raise ValidationError(f"Asset Return Request with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Asset Return Request history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Asset Return Request history: {str(e)}", exc_info=True)
            raise