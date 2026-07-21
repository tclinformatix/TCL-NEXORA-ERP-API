import logging
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError
from django.db.models import Q, Sum
from django.utils.timezone import localtime
from system_manager.utils.system_manager_utils import SystemManager
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from django.utils import timezone
from ..models import DailyRequisitionSummaryLineItem, DailyRequisitionSummaryHeader, RequisitionSummaryHeader
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ..serializer.daily_requisition_summary_line_item_serializer import (
    DailyRequisitionSummaryLineItemListSerializer,
    DailyRequisitionSummaryLineItemDetailSerializer,
    DailyRequisitionSummaryLineItemCreateSerializer,
    DailyRequisitionSummaryLineItemUpdateSerializer,
    AddLineItemToTodaySummarySerializer,
    AddMultipleLineItemsToTodaySummarySerializer,
)
from ...models import Requisition,RequisitionLineItem
from project_management.models import Project
from snapshot.models import EmployeeModelSnapshot
logger = logging.getLogger(__name__)


class DailyRequisitionSummaryLineItemUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _recalculate_header_totals(self, header: DailyRequisitionSummaryHeader):
        agg = DailyRequisitionSummaryLineItem.objects.filter(summary_header=header).aggregate(
            total_amount=Sum("amount"),
            total_paid=Sum("paid"),
            total_due=Sum("due"),
        )
        header.total_requisition_amount = agg["total_amount"] or Decimal("0.00")
        header.alread_paid_amount = agg["total_paid"] or Decimal("0.00")
        header.total_requisition_due_amount = agg["total_due"] or Decimal("0.00")
        header.save(update_fields=["total_requisition_amount", "alread_paid_amount", "total_requisition_due_amount"])

    HEADER_TYPE_ORDER = [
        RequisitionSummaryHeader.DISEL,
        RequisitionSummaryHeader.SUB_CONTRACTOR_FOODING,
        RequisitionSummaryHeader.BOQ_ITEM,
        RequisitionSummaryHeader.STAFF_MESS_FOODING,
        RequisitionSummaryHeader.OVERHEAD,
    ]

    def utility_informations(self):
        try:
            informations = {}
            company_id = self.request.query_params.get('company_id')
            project_id = self.request.query_params.get('project_code')
            requisition_id = self.request.query_params.get('requisition_id')
            requisition_line_id = self.request.query_params.get('requisition_line_id')

            informations['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            informations['header_type'] = dict(RequisitionSummaryHeader.choices)
            if company_id:
                informations['projects'] = self._get_project(company_id)
                if project_id:
                    informations['requisitions'] = self._get_requisitions(project_id)
                    if requisition_id:
                        informations['requisition_lines'] = self._get_requisition_lines(requisition_id)
            return informations
        except Exception:
            raise

    def _get_project(self,company_id):
        try:
            projects = list(Project.objects.filter(project_type__company__id=company_id).values('project_code','project_name'))
            return projects
        except Exception:
            raise

    def _get_requisitions(self,project_id):
        try:
            requisitions = list(Requisition.objects.filter(project__project_code=project_id).values('requisition_no','id'))
            return requisitions
        except Exception:
            raise

    def _get_requisition_lines(self,requistion_id):
        try:
            data = []
            lines = RequisitionLineItem.objects.select_related('requisition_item').filter(requisition__id=requistion_id)
            for item in lines:
                data.append({
                    'id':item.id,
                    'line_no':item.line_no,
                    'requisition_item':item.requisition_item.name,
                    'requisition_item_type':item.get_requisition_item_type_display(),
                    'amount':item.line_total
                })
            return data
            
        except Exception:
            raise

    def list_line_items(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                return ValidationError('Company ID is required')

            qs = DailyRequisitionSummaryLineItem.objects.filter(
                requisition_line__project_work__project__project_type__company__id=company_id,
                requisition_line__project_work__project__project_location__in=self.user_locations
            ).select_related('summary_header__project', 'requisition_line')

            header_id = self.request.query_params.get("summary_header_id")
            header_type = self.request.query_params.get("header_type")
            date = self.request.query_params.get("date")
            project_id = self.request.query_params.get("project_id")
            search = self.request.query_params.get("search")

            if not date:
                date = timezone.localdate()

            if header_id:
                qs = qs.filter(summary_header__id=header_id)
            if header_type:
                qs = qs.filter(header_type=header_type)
            if project_id:
                qs = qs.filter(summary_header__project__project_code=project_id)
            if date:
                qs = qs.filter(summary_header__date=date)
            if search:
                qs = qs.filter(
                    Q(header_type__icontains=search)
                    | Q(requisition_line__requisition__requisition_no__icontains=search)
                    | Q(summary_header__project__project_name__icontains=search)
                )

            qs = qs.order_by("summary_header__project__project_name")

            projects: dict = {}
            for item in qs:
                project = item.summary_header.project
                project_key = str(project.pk)
                if project_key not in projects:
                    projects[project_key] = {
                        "project_id": project_key,
                        "project_name": project.project_name,
                        "header_types": {},
                    }
                bucket = projects[project_key]["header_types"]
                if item.header_type not in bucket:
                    bucket[item.header_type] = {
                        "items": [],
                        "total_amount": Decimal("0.00"),
                        "total_paid": Decimal("0.00"),
                        "total_due": Decimal("0.00"),
                        "total_approved_amount": Decimal("0.00"),
                    }
                bucket[item.header_type]["items"].append(item)
                bucket[item.header_type]["total_amount"] += item.amount or Decimal("0.00")
                bucket[item.header_type]["total_paid"] += item.paid or Decimal("0.00")
                bucket[item.header_type]["total_due"] += item.due or Decimal("0.00")
                bucket[item.header_type]["total_approved_amount"] += item.approved_amount or Decimal("0.00")

            header_type_labels = dict(RequisitionSummaryHeader.choices)
            grand_total = {
                "total_amount": Decimal("0.00"),
                "total_paid": Decimal("0.00"),
                "total_due": Decimal("0.00"),
                "total_approved_amount": Decimal("0.00"),
            }
            result = []
            for project_data in projects.values():
                bucket = project_data["header_types"]
                ordered_types = [ht for ht in self.HEADER_TYPE_ORDER if ht in bucket]
                remaining = [ht for ht in bucket if ht not in self.HEADER_TYPE_ORDER]
                header_types_list = []
                for ht in ordered_types + remaining:
                    ht_data = bucket[ht]
                    header_types_list.append({
                        "header_type": ht,
                        "header_type_display": header_type_labels.get(ht, ht),
                        "line_items": DailyRequisitionSummaryLineItemListSerializer(ht_data["items"], many=True).data,
                        "total_amount": ht_data["total_amount"],
                        "total_paid": ht_data["total_paid"],
                        "total_due": ht_data["total_due"],
                        "total_approved_amount": ht_data["total_approved_amount"],
                    })
                    grand_total["total_amount"] += ht_data["total_amount"]
                    grand_total["total_paid"] += ht_data["total_paid"]
                    grand_total["total_due"] += ht_data["total_due"]
                    grand_total["total_approved_amount"] += ht_data["total_approved_amount"]
                result.append({
                    "project_id": project_data["project_id"],
                    "project_name": project_data["project_name"],
                    "header_types": header_types_list,
                })

            return {"data": result, "grand_total": grand_total}

        except Exception:
            raise

    def get_line_item(self, pk):
        try:
            instance = SystemManager.validate_user_access(DailyRequisitionSummaryLineItem,pk,self.user_companies,{"requisition_line__project_work__project__project_type__company__in":self.user_companies})
        except DailyRequisitionSummaryLineItem.DoesNotExist:
            raise ValidationError(f"Summary line item with id {pk} not found.")
        return DailyRequisitionSummaryLineItemDetailSerializer(instance).data

    def _get_employee_snapshot(self):
        return EmployeeModelSnapshot.objects.filter(employee_id=self.request.user.username).first()

    @transaction.atomic
    def create_line_item(self):
        try:
            SystemManager._check_user_company_permission(self.user_companies,self.user_company.pk)
            serializer = DailyRequisitionSummaryLineItemCreateSerializer(
                data=self.request.data
            )
            serializer.is_valid(raise_exception=True)
            instance = serializer.save(added_by=self._get_employee_snapshot())
            self._recalculate_header_totals(instance.summary_header)

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Summary line item created: pk={instance.pk} "
                f"header_type={instance.header_type}"
            )
            return DailyRequisitionSummaryLineItemDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def update_line_item(self, pk):
        try:
            try:
                instance = DailyRequisitionSummaryLineItem.objects.get(pk=pk)
            except DailyRequisitionSummaryLineItem.DoesNotExist:
                raise ValidationError(f"Summary line item with id {pk} not found.")
            
            SystemManager._check_user_company_permission(self.user_companies,instance.requisition_line.project_work.project.project_type.company.pk)
            old_data = DailyRequisitionSummaryLineItemDetailSerializer(instance).data

            serializer = DailyRequisitionSummaryLineItemUpdateSerializer(
                instance, data=self.request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()
            self._recalculate_header_totals(updated.summary_header)

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=DailyRequisitionSummaryLineItemDetailSerializer(updated).data,
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Summary line item updated: pk={pk}")
            return DailyRequisitionSummaryLineItemDetailSerializer(updated).data
        except Exception:
            raise

    @transaction.atomic
    def delete_line_item(self, pk):
        try:
            try:
                instance = DailyRequisitionSummaryLineItem.objects.get(pk=pk)
            except DailyRequisitionSummaryLineItem.DoesNotExist:
                raise ValidationError(f"Summary line item with id {pk} not found.")

            SystemManager._check_user_company_permission(self.user_companies,instance.requisition_line.project_work.project.project_type.company.pk)
            header = instance.summary_header
            instance_data = DailyRequisitionSummaryLineItemDetailSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request,
                action="DELETE",
                instance=instance,
                changes=instance_data,
            )
            logger.info(f"Summary line item deleted: pk={pk}")
            instance.delete()
            self._recalculate_header_totals(header)
        except Exception:
            raise

    @transaction.atomic
    def add_to_today_summary(self):
        try:
            serializer = AddLineItemToTodaySummarySerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save(added_by=self._get_employee_snapshot())
            self._recalculate_header_totals(instance.summary_header)

            self.audit_logger.log_action(
                request=self.request, action="CREATE", instance=instance
            )
            logger.info(
                f"Summary line item added to today's header: pk={instance.pk} "
                f"header_type={instance.header_type} "
                f"summary_header={instance.summary_header_id}"
            )
            return DailyRequisitionSummaryLineItemDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def add_multiple_to_today_summary(self):
        try:
            serializer = AddMultipleLineItemsToTodaySummarySerializer(
                data=self.request.data
            )
            serializer.is_valid(raise_exception=True)
            instances = serializer.save(added_by=self._get_employee_snapshot())

            if instances:
                self._recalculate_header_totals(instances[0].summary_header)

            for instance in instances:
                self.audit_logger.log_action(
                    request=self.request, action="CREATE", instance=instance
                )
            logger.info(
                f"{len(instances)} summary line items added to today's header "
                f"header_type={self.request.data.get('header_type')}"
            )
            return DailyRequisitionSummaryLineItemDetailSerializer(
                instances, many=True
            ).data
        except Exception:
            raise

    def get_line_item_history(self, pk):
        try:
            try:
                instance = DailyRequisitionSummaryLineItem.objects.select_related(
                    "summary_header", "requisition_line"
                ).get(pk=pk)
            except DailyRequisitionSummaryLineItem.DoesNotExist:
                raise ValidationError(f"Summary line item with id {pk} not found.")

            history_queryset = CRUDLog.objects.for_object(instance).order_by("-timestamp")

            if not history_queryset.exists():
                return {
                    "line_item_id": str(pk),
                    "header_type": instance.header_type,
                    "total_changes": 0,
                    "message": "No history available for this summary line item.",
                    "history": [],
                }

            formatted_history = []

            for log_entry in history_queryset:
                entry = {
                    "id": str(log_entry.id),
                    "timestamp": localtime(log_entry.timestamp).isoformat(),
                    "action": log_entry.action,
                    "action_type": log_entry.get_action_display(),
                    "performed_by": log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or log_entry.get_action_display(),
                    "ip_address": log_entry.ip_address or "Unknown",
                }

                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        old_value = change_data.get("old", "N/A")
                        new_value = change_data.get("new", "N/A")
                        changes_made.append({
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value),
                        })

                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)

                if log_entry.action == "CREATE":
                    entry["summary"] = "Summary line item created"
                elif log_entry.action == "DELETE":
                    entry["summary"] = "Summary line item deleted"
                elif log_entry.action == "UPDATE":
                    if changes_made:
                        changed_fields = [c["field"] for c in changes_made]
                        entry["summary"] = (
                            f"Updated {changed_fields[0]}"
                            if len(changed_fields) == 1
                            else f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                        )
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()

                formatted_history.append(entry)

            creation_log = history_queryset.filter(action="CREATE").first()
            last_modification = history_queryset.exclude(action="CREATE").first()

            response_data = {
                "line_item_id": str(pk),
                "header_type": instance.header_type,
                "summary_header_id": instance.summary_header_id,
                "requisition_line_id": instance.requisition_line_id,
                "total_changes": history_queryset.count(),
                "history": formatted_history,
            }

            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"

            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"

            logger.info(f"Retrieved {len(formatted_history)} history records for summary line item pk={pk}")
            return response_data

        except DailyRequisitionSummaryLineItem.DoesNotExist:
            raise ValidationError(f"Summary line item with id {pk} not found.")
        except DatabaseError as e:
            logger.error(f"Database error fetching summary line item history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching summary line item history: {str(e)}", exc_info=True)
            raise
