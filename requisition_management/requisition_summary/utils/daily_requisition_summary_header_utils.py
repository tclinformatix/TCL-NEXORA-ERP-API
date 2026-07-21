import logging
from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError
from django.db.models import Q, Sum
from django.utils.timezone import localtime
from system_manager.utils.system_manager_utils import SystemManager
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.utils import timezone
from ..models import DailyRequisitionSummaryHeader
from ..serializer.daily_requisition_summary_header_serializer import (
    DailyRequisitionSummaryHeaderListSerializer,
    DailyRequisitionSummaryHeaderDetailSerializer,
    DailyRequisitionSummaryHeaderCreateSerializer,
    DailyRequisitionSummaryHeaderUpdateSerializer,
)
from django.core.cache import cache
from project_management.models import Project
from ..tasks.summary_task import summarize_requisition, SUMMARIZING_CACHE_KEY, SUMMARIZING_CACHE_TTL
logger = logging.getLogger(__name__)


class DailyRequisitionSummaryHeaderUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_informations(self):
        try:
            informations = {}
            company_id = self.request.query_params.get('company_id')

            informations['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                informations['dates'] = self._get_dates(company_id)
                informations['project'] = self._get_project(company_id)

            return informations
        except Exception:
            raise

    def _get_dates(self,company_id):
        try:
            summary_header_dates = list(DailyRequisitionSummaryHeader.objects.filter(project__project_type__company__id=company_id).values('date'))
            return summary_header_dates
        except Exception:
            raise

    def _get_project(self,company_id):
        try:
            projects = list(Project.objects.filter(project_type__company__id=company_id).values('project_code','project_name'))
            return projects
        except Exception:
            raise

    def list_headers(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")

            qs = DailyRequisitionSummaryHeader.objects.filter(
                project__project_type__company__id=company_id,
                project__project_location__in=self.user_locations,
                is_summarized = True
            )

            project_id = self.request.query_params.get("project_id")
            date = self.request.query_params.get("date")
            search = self.request.query_params.get("search")

            if not date:
                date = timezone.localdate()

            if project_id:
                qs = qs.filter(project__project_code=project_id)
            if date:
                qs = qs.filter(date=date)
            if search:
                qs = qs.filter(
                    Q(particulars__icontains=search)
                    | Q(remarks__icontains=search)
                    | Q(project__project_name__icontains=search)
                    | Q(project__project_code__icontains=search)
                )

            totals = qs.aggregate(
                grand_total_requisition_amount=Sum("total_requisition_amount"),
                grand_already_paid_amount=Sum("alread_paid_amount"),
                grand_total_requisition_due_amount=Sum("total_requisition_due_amount"),
            )

            qs = qs.order_by("-date", "project")
            serializer = DailyRequisitionSummaryHeaderListSerializer(qs, many=True)
            return {
                "results": serializer.data,
                "grand_total_requisition_amount": totals["grand_total_requisition_amount"] or 0,
                "grand_already_paid_amount": totals["grand_already_paid_amount"] or 0,
                "grand_total_requisition_due_amount": totals["grand_total_requisition_due_amount"] or 0,
            }

        except Exception:
            raise

    def get_header(self, pk):
        try:
            instance = SystemManager.validate_user_access(DailyRequisitionSummaryHeader,pk,self.user_companies,{"project__project_type__company__in": self.user_companies})
        except DailyRequisitionSummaryHeader.DoesNotExist:
            raise ValidationError(f"Daily requisition summary header with id {pk} not found.")
        return DailyRequisitionSummaryHeaderDetailSerializer(instance).data

    @transaction.atomic
    def create_header(self):
        try:
            SystemManager._check_user_company_permission(self.user_companies, self.user_company.pk)
            serializer = DailyRequisitionSummaryHeaderCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action="CREATE", instance=instance)
            logger.info(
                f"Daily requisition summary header created: pk={instance.pk} "
                f"date={instance.date} project={instance.project_id}"
            )
            return DailyRequisitionSummaryHeaderDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def update_header(self, pk):
        try:
            try:
                instance = DailyRequisitionSummaryHeader.objects.get(pk=pk)
            except DailyRequisitionSummaryHeader.DoesNotExist:
                raise ValidationError(f"Daily requisition summary header with id {pk} not found.")

            SystemManager._check_user_company_permission(
                self.user_companies,
                instance.project.project_type.company.pk,
            )
            old_data = DailyRequisitionSummaryHeaderDetailSerializer(instance).data

            serializer = DailyRequisitionSummaryHeaderUpdateSerializer(
                instance, data=self.request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=DailyRequisitionSummaryHeaderDetailSerializer(updated).data,
            )
            self.audit_logger.log_action(
                request=self.request, action="UPDATE", instance=updated, changes=changes
            )
            logger.info(f"Daily requisition summary header updated: pk={pk}")
            return DailyRequisitionSummaryHeaderDetailSerializer(updated).data
        except Exception:
            raise

    @transaction.atomic
    def delete_header(self, pk):
        try:
            try:
                instance = DailyRequisitionSummaryHeader.objects.get(pk=pk)
            except DailyRequisitionSummaryHeader.DoesNotExist:
                raise ValidationError(f"Daily requisition summary header with id {pk} not found.")

            SystemManager._check_user_company_permission(
                self.user_companies,
                instance.project.project_type.company.pk,
            )
            instance_data = DailyRequisitionSummaryHeaderDetailSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action="DELETE", instance=instance, changes=instance_data
            )
            logger.info(f"Daily requisition summary header deleted: pk={pk}")
            instance.delete()
        except Exception:
            raise

    def summarize_daily_requisition(self):
        try:
            date = self.request.data.get('date')
            if not date:
                raise ValidationError("Date is required.")
            if cache.get(SUMMARIZING_CACHE_KEY.format(date=date)):
                raise ValidationError(f"Summarization for {date} is already in progress. Please wait until it completes.")
            DailyRequisitionSummaryHeader.objects.filter(date=date).update(is_summarized=False)
            logger.info(f"Summarized status set to false")
            cache.set(SUMMARIZING_CACHE_KEY.format(date=date), True, timeout=SUMMARIZING_CACHE_TTL)
            task = summarize_requisition.delay(date)
            logger.info(f"Summary for daily requisition summary header for date: {date} is being generated.")
            return {"task_id": task.id, "status": "PENDING", "message": f"Summary generation queued for date: {date}"}
        except Exception:
            raise

    def get_summarize_status(self):
        try:
            date = self.request.query_params.get('date')
            if not date:
                raise ValidationError("date is required.")
            is_generating = cache.get(SUMMARIZING_CACHE_KEY.format(date=date), default=False)
            if is_generating:
                return {"date": date, "status": "PENDING"}
            return {"date": date, "status": "SUCCESS"}
        except Exception:
            raise

    def get_header_history(self, pk):
        try:
            try:
                instance = DailyRequisitionSummaryHeader.objects.select_related("project").get(pk=pk)
            except DailyRequisitionSummaryHeader.DoesNotExist:
                raise ValidationError(f"Daily requisition summary header with id {pk} not found.")

            history_queryset = CRUDLog.objects.for_object(instance).order_by("-timestamp")

            if not history_queryset.exists():
                return {
                    "header_id": str(pk),
                    "date": str(instance.date),
                    "total_changes": 0,
                    "message": "No history available for this summary header.",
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
                    entry["summary"] = "Summary header created"
                elif log_entry.action == "DELETE":
                    entry["summary"] = "Summary header deleted"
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
                "header_id": str(pk),
                "date": str(instance.date),
                "project_id": instance.project_id,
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

            logger.info(f"Retrieved {len(formatted_history)} history records for summary header pk={pk}")
            return response_data

        except DailyRequisitionSummaryHeader.DoesNotExist:
            raise ValidationError(f"Daily requisition summary header with id {pk} not found.")
        except DatabaseError as e:
            logger.error(f"Database error fetching summary header history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching summary header history: {str(e)}", exc_info=True)
            raise
