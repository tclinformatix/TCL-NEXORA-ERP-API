from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum, OuterRef, Subquery, DecimalField
from django.db.models.functions import Coalesce
from snapshot.models import CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ..serializers.boq_budgeting_line_serializer import *
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from django.utils.timezone import localtime
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination_utils import Pagination
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from inventory_management.models import Item,UnitOfMeasure,ItemCategory,ItemSubCategory
from inventory_management.manage_inventory.serializers import ItemCategoryListSerializer,ItemSubCategoryListSerializer
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.company_scope import require_project_access
from ...models import Project
from ...boq_management.models import BOQHeader,BOQHeaderLineItem
from ..models import BOQBudgetingHeader
import logging
logger = logging.getLogger(__name__)


class BOQBudgetingLineUtils:
    """Utils for BOQ Budgeting Line operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.erp_signatory_approval_util = ERPSignatoryApprovalUtils(self.request)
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
        """
        MetadataBuilder contract: ``?static=true`` -> ``boq_item_types`` and
        ``companies``; one flag per paged block, all with ``company_id``:
        ``item_category``, ``projects``, ``units``, ``item_sub_category``
        (``item_category_pk``), ``items`` (``item_subcategory_pk``), ``boq_headers``
        (``project_code``), ``boq_header_line_items`` (``boq_header_pk``),
        ``boq_budgeting_headers`` (``boq_header_line_item_pk``) and
        ``boq_budgeting_versions`` (``boq_budgeting_header_pk``).
        """
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        locations = self.user_locations
        if builder.wants('static'):
            builder.add_choices('boq_item_types', BOQBudgetingLine.BOQ_ITEM_TYPE)
            builder.add_companies(self.user_companies)
        if builder.wants('item_category'):
            builder.add_page('item_category',
                             ItemCategory.objects.filter(company__id=builder.require_company(), is_active=True).order_by('name'),
                             lambda objs: ItemCategoryListSerializer(objs, many=True).data, ['code', 'name'])
        if builder.wants('projects'):
            builder.add_list('projects',
                             Project.objects.filter(project_type__company__id=builder.require_company(),
                                                    project_location__in=locations).order_by('-created_at'),
                             ['project_code', 'project_name'], ['project_code', 'project_name'])
        if builder.wants('units'):
            builder.add_page('units', UnitOfMeasure.objects.filter(company__id=builder.require_company()).order_by('name'),
                             lambda objs: UnitOfMeasureListSerializer(objs, many=True).data, ['symbol', 'name'])
        if builder.wants('item_sub_category'):
            builder.add_page('item_sub_category',
                             ItemSubCategory.objects.filter(
                                 category__pk=builder.required_param('item_category_pk', 'Item category'),
                                 category__company__id=builder.require_company()).order_by('name'),
                             lambda objs: ItemSubCategoryListSerializer(objs, many=True).data, ['code', 'name'])
        if builder.wants('items'):
            builder.add_page('items',
                             Item.objects.filter(company__id=builder.require_company(), is_active=True,
                                                 sub_category__id=builder.required_param('item_subcategory_pk', 'Item sub category'))
                             .order_by('name'),
                             lambda objs: ItemListSerializer(objs, many=True).data, ['sku', 'name'])
        if builder.wants('boq_headers'):
            builder.add_page('boq_headers',
                             BOQHeader.objects.filter(project__project_type__company__id=builder.require_company(),
                                                      project__project_code=builder.require_project(),
                                                      project__project_location__in=locations).order_by('-created_at'),
                             lambda objs: [{'boq_header_pk': h.pk, 'boq_header_code': h.code, 'title': h.title}
                                           for h in objs],
                             ['code', 'title'])
        if builder.wants('boq_header_line_items'):
            builder.require_company()
            builder.add_page('boq_header_line_items',
                             BOQHeaderLineItem.objects.filter(
                                 boq_header__pk=builder.required_param('boq_header_pk', 'BOQ header'),
                                 boq_header__project__project_location__in=locations).order_by('-created_at'),
                             lambda objs: [{'boq_header_line_item_pk': l.pk, 'boq_header_line_item_code': l.code}
                                           for l in objs],
                             ['code', 'item_name'])
        if builder.wants('boq_budgeting_headers'):
            builder.require_company()
            builder.add_page('boq_budgeting_headers',
                             BOQBudgetingHeader.objects.filter(
                                 boq_header_line__pk=builder.required_param('boq_header_line_item_pk', 'BOQ header line item'),
                                 boq_header_line__boq_header__project__project_location__in=locations).order_by('-created_at'),
                             lambda objs: [{'boq_budgeting_header_pk': h.pk, 'title': h.title} for h in objs],
                             ['title'])
        if builder.wants('boq_budgeting_versions'):
            builder.require_company()
            builder.add_page('boq_budgeting_versions',
                             BOQBudgetVersion.objects.filter(
                                 budget_header__pk=builder.required_param('boq_budgeting_header_pk', 'BOQ budgeting header'),
                                 budget_header__boq_header_line__boq_header__project__project_location__in=locations)
                             .order_by('-version_no'),
                             lambda objs: [{'boq_budget_version_pk': v.pk, 'version_no': v.version_no} for v in objs])
        return builder.build()

    def _get_user_company(self):
        """Get the user's company from request"""
        try:
            company = self.user_access_service_utils.get_user_company()[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise
    
    def fetch_boq_budgeting_line(self, boq_budgeting_header = None, version_id=None,search=None):
        """Fetch boq budgeting line with optional filters"""
        try:
            from requisition_management.models import RequisitionLineItem
            queryset = BOQBudgetingLine.objects.select_related(
                'boq_budgeting_header','version_id','unit',
                'boq_item','boq_item__sub_category','boq_item__sub_category__category',
            ).order_by('created_at')
            vat = None
            if boq_budgeting_header:
                queryset = queryset.filter(boq_budgeting_header=boq_budgeting_header)
                vat = boq_budgeting_header.vat
            if version_id:
                queryset = queryset.filter(version_id=version_id)
            if search:
                queryset = queryset.filter(
                    Q(boq_item_type__icontains=search)|
                    Q(boq_item__name__icontains = search)|
                    Q(boq_item__sub_category__name__icontains = search)|
                    Q(boq_item__sub_category__category__name__icontains = search)
                    )

            # Annotate each line with the total committed requisition qty (see
            # BudgetUtils.COMMITTED_REQUISITION_STATUSES — includes RECIEVED, so a fully
            # delivered requisition keeps holding its budget).
            from project_management.budgeting_and_estimation.utils.utils import (
                COMMITTED_REQUISITION_STATUSES,
            )
            committed_sq = (
                RequisitionLineItem.objects
                .filter(
                    boq_budgeting_line=OuterRef('pk'),
                    requisition__requisition_status__in=COMMITTED_REQUISITION_STATUSES
                )
                .values('boq_budgeting_line')
                .annotate(total=Sum('requisition_quantity'))
                .values('total')[:1]
            )
            queryset = queryset.annotate(
                committed_quantity=Coalesce(
                    Subquery(committed_sq, output_field=DecimalField()),
                    Decimal('0')
                )
            )
                
            overall_totals = queryset.aggregate(
                total_cost=Sum('planned_cost'),
                total_quantity=Sum('planned_quantity')
            )

            overall_total_cost = overall_totals['total_cost'] or Decimal('0.00')
            overall_total_quantity = overall_totals['total_quantity'] or Decimal('0.00')
            
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = BOQBudgetingLineListSerializer(page, many=True)

            grouped_data = defaultdict(lambda: defaultdict(list))
            cost_break_down = {}
            total_cost = Decimal('0.00')
            total_quantity = Decimal('0.00')

            for obj, item_data in zip(page, serializer.data):
                item_type = obj.boq_item_type or "unknown"
                category_name = obj.boq_item.sub_category.category.name

                grouped_data[item_type][category_name].append(item_data)

                if item_type not in cost_break_down:
                    cost_break_down[item_type] = {
                        'total_cost': obj.planned_cost,
                        'total_quantity': obj.planned_quantity
                    }
                else:
                    cost_break_down[item_type]['total_cost'] += obj.planned_cost
                    cost_break_down[item_type]['total_quantity'] += obj.planned_quantity
                
                total_cost += obj.planned_cost
                total_quantity += obj.planned_quantity

            result = {}
            for item_type, categories in grouped_data.items():
                result[item_type] = [
                    {
                        category: {
                            'data': data,
                            'total_cost': sum(item.get('total_cost', 0) for item in data),
                            'total_quantity': sum(item.get('total_quantity', 0) for item in data)
                        }
                    }
                    for category, data in categories.items()
                ]

            final_result = {
                'item_types': [
                    {
                        item_type: result[item_type],
                        'total_cost': cost_break_down[item_type]['total_cost'],
                        'total_quantity': cost_break_down[item_type]['total_quantity']
                    }
                    for item_type in result
                ],
                'page_total': {
                    'total_cost': total_cost,
                    'total_quantity': total_quantity
                },
                'grand_total': { 
                    'total_cost': overall_total_cost,
                    'total_quantity': overall_total_quantity
                },
                'grand_total_before_vat_addition': overall_total_cost,
                'grand_total_after_vat_addition': Decimal(overall_total_cost + (overall_total_cost * (vat/100)))
                
            }

            return paginator.get_paginated_response(final_result)
            
        except Exception:
            raise

    def fetch_company_boq_budgeting_line(self,company_id,filters):
        """Fetch boq budgeting line with optional filters"""
        try:
            if not company_id:
                raise ValidationError("Company ID is required")
            SystemManager._check_user_company_permission(self.user_companies,company_id)
            queryset = BOQBudgetingLine.objects.select_related('boq_budgeting_header','version_id','boq_item','boq_item__sub_category__category',
                'unit').filter(boq_budgeting_header__boq_header_line__boq_header__project__project_type__company__id=company_id,
                               boq_budgeting_header__boq_header_line__boq_header__project__project_location__in=self.user_locations).order_by('-created_at')
            
            if filters.get('project_code'):
                queryset = queryset.filter(boq_budgeting_header__boq_header_line__boq_header__project__project_code=filters.get('project_code'))
            if filters.get('boq_header_pk'):
                queryset = queryset.filter(boq_budgeting_header__boq_header_line__boq_header__pk=filters.get('boq_header_pk'))
            if filters.get('boq_header_line_item_pk'):
                queryset = queryset.filter(boq_budgeting_header__boq_header_line__pk=filters.get('boq_header_line_item_pk'))
            if filters.get('boq_budgeting_header_id'):
                queryset = queryset.filter(boq_budgeting_header__id=filters.get('boq_budgeting_header_id'))
            if filters.get('version_id'):
                if not filters.get('boq_budgeting_header_id'):
                    raise ValidationError("To get version specific budget lines, BOQ Budgeting Header is required")
                queryset = queryset.filter(version_id=filters.get('version_id'),boq_budgeting_header__id=filters.get('boq_budgeting_header_id'))
            if filters.get('search'):
                queryset = queryset.filter(
                    Q(boq_item_type__icontains=filters.get('search'))|
                    Q(boq_item__name__icontains = filters.get('search'))|
                    Q(boq_item__sub_category__name__icontains = filters.get('search'))|
                    Q(boq_item__sub_category__category__name__icontains = filters.get('search'))
                )

            overall_totals = queryset.aggregate(
                total_cost=Sum('planned_cost'),
                total_quantity=Sum('planned_quantity')
            )

            overall_total_cost = overall_totals['total_cost'] or Decimal('0.00')
            overall_total_quantity = overall_totals['total_quantity'] or Decimal('0.00')
            
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = BOQBudgetingLineListSerializer(page, many=True)

            grouped_data = defaultdict(lambda: defaultdict(list))
            cost_break_down = {}
            total_cost = Decimal('0.00')
            total_quantity = Decimal('0.00')

            for obj, item_data in zip(page, serializer.data):
                item_type = obj.boq_item_type or "unknown"
                category_name = obj.boq_item.sub_category.category.name

                grouped_data[item_type][category_name].append(item_data)

                if item_type not in cost_break_down:
                    cost_break_down[item_type] = {
                        'total_cost': obj.planned_cost,
                        'total_quantity': obj.planned_quantity
                    }
                else:
                    cost_break_down[item_type]['total_cost'] += obj.planned_cost
                    cost_break_down[item_type]['total_quantity'] += obj.planned_quantity
                
                total_cost += obj.planned_cost
                total_quantity += obj.planned_quantity

            result = {}
            for item_type, categories in grouped_data.items():
                result[item_type] = [
                    {
                        category: {
                            'data': data,
                            'total_cost': sum(item.get('total_cost', 0) for item in data),
                            'total_quantity': sum(item.get('total_quantity', 0) for item in data)
                        }
                    }
                    for category, data in categories.items()
                ]

            final_result = {
                'item_types': [
                    {
                        item_type: result[item_type],
                        'total_cost': cost_break_down[item_type]['total_cost'],
                        'total_quantity': cost_break_down[item_type]['total_quantity']
                    }
                    for item_type in result
                ],
                'page_total': {
                    'total_cost': total_cost,
                    'total_quantity': total_quantity
                },
                'grand_total': { 
                    'total_cost': overall_total_cost,
                    'total_quantity': overall_total_quantity
                }
            }

            return paginator.get_paginated_response(final_result)
            
        except Exception:
            raise

    def get_boq_budgeting_line_detail(self, pk):
        """Get detailed information about a boq budgeting line"""
        try:
            boq_budgeting_line = SystemManager.validate_user_access(BOQBudgetingLine,pk,self.user_companies,{"boq_budgeting_header__boq_header_line__boq_header__project__project_type__company__in":self.user_companies})
            serializer = BOQBudgetingLineDetailSerializer(boq_budgeting_line)
            return serializer.data
        except BOQBudgetingLine.DoesNotExist:
            raise ValidationError(f"BOQ Budgeting Line with ID {pk} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_boq_budgeting_line(self, payload):
        """Create a new boq budgeting line"""
        try:
            serializer = BOQBudgetingLineCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            if instance.boq_budgeting_header.boq_header_line:
                require_project_access(self.user_companies, instance.boq_budgeting_header.boq_header_line.boq_header.project)
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return BOQBudgetingLineDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def record_manual_consumption(self, pk, payload):
        """
        Record consumption directly against a BOQ budgeting line, independent of the
        requisition / material-issue flow (manual budget adjustment). Mirrors
        `MaterialIssueBudgetService._adjust_boq_consumption`: signed quantity (positive
        consumes, negative releases), floor at 0, warn-only when over the planned quantity.
        Consumption is an actuals field — this deliberately does not enforce the
        version draft/signatory edit guard applied to the normal update path.
        """
        line = SystemManager.validate_user_access(
            BOQBudgetingLine, pk, self.user_companies,
            {"boq_budgeting_header__boq_header_line__boq_header__project__project_type__company__in": self.user_companies},
        )
        if line is None:
            raise ValidationError(f"BOQ Budgeting Line with ID {pk} not found.")
        SystemManager._check_user_company_permission(
            self.user_companies,
            line.boq_budgeting_header.boq_header_line.boq_header.project.project_type.company.pk,
        )

        raw_qty = payload.get('quantity')
        if raw_qty in (None, ''):
            raise ValidationError("Quantity is required.")
        try:
            quantity = Decimal(str(raw_qty)).quantize(Decimal('0.001'))
        except (InvalidOperation, TypeError):
            raise ValidationError("Quantity must be a valid number.")
        if quantity == Decimal('0'):
            raise ValidationError("Quantity cannot be zero.")
        note = (payload.get('note') or payload.get('reason') or '').strip()

        # Lock the row, adjust, floor at zero (mirrors the material-issue budget service).
        line = BOQBudgetingLine.objects.select_for_update().get(pk=line.pk)
        old_consumption = line.consumption or Decimal('0')
        new_consumption = (old_consumption + quantity).quantize(Decimal('0.001'))
        if new_consumption < Decimal('0'):
            new_consumption = Decimal('0')
        line.consumption = new_consumption
        line.save(update_fields=['consumption'])

        planned = line.planned_quantity or Decimal('0')
        over_budget = bool(planned and new_consumption > planned)
        if over_budget:
            logger.warning(
                'Manual consumption over budget: BOQ line %s consumption %s exceeds planned %s.',
                line.pk, new_consumption, planned,
            )

        operation = f"Manual consumption {quantity}" + (f" — {note}" if note else "")
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=line,
            changes={'consumption': {'old': str(old_consumption), 'new': str(new_consumption)}},
            operation=operation,
        )

        data = BOQBudgetingLineDetailSerializer(line).data
        # `available` comes from the serializer (planned − committed). It used to be
        # overwritten here with planned − consumption, which contradicted the same field on
        # every other endpoint — consumption is a SUBSET of committed, not an alternative to
        # it. `over_budget` below is the distinct "consumed more than planned" signal.
        data['over_budget'] = over_budget
        return data

    def can_edit_boq_budgeting_line_items(self,boq_budgeting_line: BOQBudgetingLine):
        try:
            return self.erp_signatory_approval_util.can_edit(boq_budgeting_line)
        except ValidationError:
            raise
        except Exception:
            raise 

    @transaction.atomic
    def update_boq_budgeing_line(self, boq_budgeting_line,payload):
        """Update an existing boq budgeting line"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_budgeting_line.boq_budgeting_header.boq_header_line.boq_header.project.project_type.company.pk)
            previous_data = BOQBudgetingLineDetailSerializer(boq_budgeting_line).data
            
            serializer = BOQBudgetingLineUpdateSerializer(boq_budgeting_line, data=payload, partial=True,context={'request':self.request})
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = BOQBudgetingLineDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "BOQ Budgeting Line updated successfully.", BOQBudgetingLineDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_boq_budgeting_line(self, boq_budgeting_line: BOQBudgetingLine):
        """Delete a boq budgeting line"""
        try:
            SystemManager._check_user_company_permission(self.user_companies,boq_budgeting_line.boq_budgeting_header.boq_header_line.boq_header.project.project_type.company.pk)
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=boq_budgeting_line
            )
            boq_budgeting_line.delete()
            return True, "BOQ Budgeting Line deleted successfully."
        except Exception:
            raise


    def get_boq_budgeting_line_history(self,pk):
        try:
            boq_budgeting_line=SystemManager.validate_user_access(BOQBudgetingLine,pk,self.user_companies,{"boq_budgeting_header__boq_header_line__boq_header__project__project_type__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(boq_budgeting_line).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":boq_budgeting_line.pk,
                    "boq_budgeting_header":boq_budgeting_line.boq_budgeting_header.title,
                    "version_id":boq_budgeting_line.version_id.version_no,
                    "boq_item":boq_budgeting_line.boq_item.name,
                    "planned_quantity":boq_budgeting_line.planned_quantity,
                    "unit":boq_budgeting_line.unit.name,
                    "planned_rate":boq_budgeting_line.planned_rate,
                    "planned_cost":boq_budgeting_line.planned_cost,
                    "consumption":boq_budgeting_line.consumption,
                    "total_changes":0,
                    "message":"No history available for this boq budgeting line",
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
                    entry["summary"] = "BOQ Budgeting Line created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "BOQ Budgeting Line deleted"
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
               "id":boq_budgeting_line.pk,
                "boq_budgeting_header":boq_budgeting_line.boq_budgeting_header.title,
                "version_id":boq_budgeting_line.version_id.version_no,
                "boq_item":boq_budgeting_line.boq_item.name,
                "planned_quantity":boq_budgeting_line.planned_quantity,
                "unit":boq_budgeting_line.unit.name,
                "planned_rate":boq_budgeting_line.planned_rate,
                "planned_cost":boq_budgeting_line.planned_cost,
                "consumption":boq_budgeting_line.consumption,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for BOQ Budgeting Line")
            
            return response_data
        
        except BOQBudgetingLine.DoesNotExist:
            logger.warning(f"BOQ Budgeting Line with ID {pk} does not exist.")
            raise ValidationError(f"BOQ Budgeting Line with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching BOQ Budgeting Line history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching BOQ Budgeting Line history: {str(e)}", exc_info=True)
            raise