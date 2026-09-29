from django.core.exceptions import ValidationError
from django.db import transaction
from snapshot.models import CompanyModelSnapShot
from ..serializers.boq_header_lineitem_serializer import *
from ..models import BOQHeader,WorkBreakdown,Project
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from inventory_management.manage_inventory.serializers import UnitOfMeasureListSerializer
from django.utils.timezone import localtime
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination
from snapshot.serializers import CompanyModelSnapshotListSerializer
from inventory_management.models import UnitOfMeasure
from django.db.models import Q
from decimal import Decimal
from system_manager.utils.system_manager_utils import SystemManager
from project_management.models import WorkType
from system_manager.utils.metadata_builder import MetadataBuilder


import logging
logger = logging.getLogger(__name__)

class BOQHeaderLineItemsUtils:
    """Utils for BOQ Header Line Items operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def utility_informations(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        uom = self.request.query_params.get("uom","false")
        project = self.request.query_params.get("project","false")
        boq_header = self.request.query_params.get("boq_header","false")
        work_type = self.request.query_params.get("work_type","false")
        work_breakdown = self.request.query_params.get("work_breakdown","false")
        work_breakdown_hierarchy = self.request.query_params.get("work_breakdown_hierarchy","false")
        
        if static == "true":
            builder.add_serializer("companies",self.user_access_service_utils.get_user_company()[1],CompanyModelSnapshotListSerializer)
        if uom == "true":
            builder.add_unit_of_measure()
        if project == "true":
            builder.add_projects()
        if boq_header == "true":
            builder.add_boq_header()
        if work_type == "true":
            builder.add_work_type()
        if work_breakdown_hierarchy == "true":
            builder.add_work_breakdown_hierarchy()
        if work_breakdown == "true":
            builder.add_work_breakdown()

        return builder.build()
    
    def _get_boq_headers(self,company_id,project_code):
        try:
            data = []
            queryset = BOQHeader.objects.filter(project__project_type__company__id=company_id,project__project_code=project_code).order_by('-created_at')
            for item in queryset:
                data.append({
                    'pk':item.pk,
                    'title':item.title,
                    'code':item.code
                })
            return data
        except Exception:
            raise

    def _get_projects(self,company_id):
        try:
            data = []
            queryset = Project.objects.filter(project_type__company__id=company_id).order_by('-created_at')
            for item in queryset:
                data.append({
                    'pk':item.pk,
                    'name':item.project_name,
                    'code':item.project_code
                })
            return data
        except Exception:
            raise
    
    def _get_work_breakdown(self,work_type_id):
        try:
            data = []
            queryset = WorkBreakdown.objects.filter(work_type__id=work_type_id)
            for item in queryset:
                data.append({
                    'pk':item.pk,
                    'name':item.name,
                    'code':item.code
                })
            return data
        except Exception:
            raise 

    def _get_units(self,company_id):
        try:
            data = []
            queryset = UnitOfMeasure.objects.filter(company__id=company_id)
            for item in queryset:
                data.append({
                    'pk':item.pk,
                    'name':item.name,
                    'symbol':item.symbol
                })
            return data
        except Exception:
            raise
    
    def fetch_boq_header_line_items(self, boq_header_pk=None,boq_header_code=None,search=None):
        """Fetch boq headers line items"""
        try:
            headers = BOQHeader.objects.select_related('project__project_type__company')
            try:
                boq_header_instance = headers.get(pk=boq_header_pk)
            except BOQHeader.DoesNotExist:
                try:
                    boq_header_instance = headers.get(code=boq_header_code)
                except BOQHeader.DoesNotExist:
                    # A code that does not exist is the caller asking about the
                    # wrong thing, not this server breaking. Letting DoesNotExist
                    # escape made it a 500, and a 500 reads downstream as "the
                    # service is down" -- Nexora AI told a user its BOQ could not
                    # be listed because ERP was not responding, when in fact they
                    # had typed a line-item code where a BOQ code goes.
                    raise ValidationError(
                        f"BOQ Header {boq_header_code or boq_header_pk} was not found."
                    )
            
            SystemManager._check_user_company_permission(self.user_companies,boq_header_instance.project.project_type.company.pk)
            queryset = BOQHeaderLineItem.objects.select_related(
                'boq_header','work_breakdown'
            ).filter(boq_header = boq_header_instance)

            if search:
                q = Q(work_breakdown__code__icontains=search) | \
                    Q(work_breakdown__name__icontains=search) | \
                    Q(work_breakdown__work_type__work_type__icontains=search) | \
                    Q(description__icontains=search) | \
                    Q(code__icontains=search) | \
                    Q(item_name__icontains=search) | \
                    Q(reference_to_client_BOQ__icontains=search) | \
                    Q(unit__name__icontains=search)

                try:
                    number = Decimal(search)
                    q |= Q(quantity=number) | Q(estimated_cost=number)
                except:
                    pass

                queryset = queryset.filter(q)
            
            queryset = queryset.order_by('created_at')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = BOQHeaderLineItemsListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        
        except Exception:
            raise

    def fetch_company_boq_header_line_items(self,company_id,filters):
        """Fetch company boq headers line items"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,company_id)
            queryset = BOQHeaderLineItem.objects.filter(boq_header__project__project_type__company__id=company_id,
                                                        boq_header__project__project_location__in=self.user_locations)
            if filters:
                if filters.get('project_code'):
                    queryset = queryset.filter(boq_header__project__project_code = filters.get('project_code'))
                if filters.get('work_breakdown'):
                    queryset = queryset.filter(work_breakdown__id=filters.get('work_breakdown'))
                if filters.get('boq_header_code'):
                    queryset = queryset.filter(boq_header__code = filters.get('boq_header_code'))
                if filters.get('search'):
                    search = filters.get('search')
                    # A line is named four different ways depending on who is
                    # asking: by its own code (BOQI-...), by the reference the
                    # client's own BOQ gave it ("RHD 05/01/03(i)"), by its item
                    # name, or by its description. Leaving the client reference
                    # out meant a caller could be handed a list of references
                    # and then be told none of them existed.
                    queryset = queryset.filter(
                        Q(code__icontains = search)|
                        Q(item_name__icontains = search)|
                        Q(reference_to_client_BOQ__icontains = search)|
                        Q(description__icontains = search)|
                        Q(unit__name__icontains= search)|
                        Q(unit__symbol__icontains = search)
                    )
            
            queryset = queryset.order_by('-pk')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = BOQHeaderLineItemsListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        
        except Exception:
            raise

    def get_boq_header_line_item_detail(self, pk):
        """Get detailed information about a boq header line item"""
        try:
            boq_header_lineitems = SystemManager.validate_user_access(BOQHeaderLineItem,pk,self.user_companies,{"boq_header__project__project_type__company__in":self.user_companies})
            serializer = BOQHeaderLineItemsDetailSerializer(boq_header_lineitems)
            return serializer.data
        except BOQHeaderLineItem.DoesNotExist:
            raise ValidationError(f"BOQ Header Line Item with ID {pk} not found.")
        except Exception:
            raise
    
    @transaction.atomic
    def create_boq_header_line_items(self, payload):
        """Create a new boq header line item"""
        try:
            if not self.user_company:
                raise ValidationError("Permission Denied: No Company Found")
            SystemManager._check_user_company_permission(self.user_companies,self.user_company.pk)
            serializer = BOQHeaderLineItemsCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return BOQHeaderLineItemsDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_boq_header_line_item(self, boq_header_line_item, payload):
        """Update an existing boq header line item"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_header_line_item.boq_header.project.project_type.company.pk)
            previous_data = BOQHeaderLineItemsDetailSerializer(boq_header_line_item).data
            
            serializer = BOQHeaderLineItemsUpdateSerializer(boq_header_line_item, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = BOQHeaderLineItemsDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "BOQ Header Line Item updated successfully.", BOQHeaderLineItemsDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_boq_header_line_item(self, boq_header_line_item):
        """Delete a boq header line items"""
        try: 
            SystemManager._check_user_company_permission(self.user_companies,boq_header_line_item.boq_header.project.project_type.company.pk)
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=boq_header_line_item
            )
            
            boq_header_line_item.delete()
            return True, "BOQ Header Line Item deleted successfully."
        except Exception:
            raise

    def get_boq_header_line_items_history(self,pk):
        try:
            boq_header_lineitem=SystemManager.validate_user_access(BOQHeaderLineItem,pk,self.user_companies,{"boq_header__project__project_type__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(boq_header_lineitem).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "boq_header_title":boq_header_lineitem.boq_header.title,
                    "description":boq_header_lineitem.description,
                    "unit":UnitOfMeasureListSerializer(boq_header_lineitem.unit).data,
                    "quantity":boq_header_lineitem.quantity,
                    "rate":boq_header_lineitem.rate,
                    "estimated_cost":boq_header_lineitem.estimated_cost,
                    "total_changes":0,
                    "message":"No history available for this boq header",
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
                    entry["summary"] = "BOQ Header Line Item created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "BOQ Header Line Item deleted"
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
                "boq_header_title":boq_header_lineitem.boq_header.title,
                "description":boq_header_lineitem.description,
                "unit":UnitOfMeasureListSerializer(boq_header_lineitem.unit).data,
                "quantity":boq_header_lineitem.quantity,
                "rate":boq_header_lineitem.rate,
                "estimated_cost":boq_header_lineitem.estimated_cost,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for BOQ Header Line Item")
            
            return response_data
        
        except BOQHeaderLineItem.DoesNotExist:
            logger.warning(f"BOQ Header Line Item with ID {pk} does not exist.")
            raise ValidationError(f"BOQ Header Line Item  with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching BOQ Header Line Item history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching BOQ Header Line Item history: {str(e)}", exc_info=True)
            raise