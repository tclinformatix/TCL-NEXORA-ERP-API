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
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.company_scope import require_project_access
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.utils import timezone
from ..models import DailyRequisitionSummaryHeader, DailyRequisitionSummaryLineItem, SummaryStatus
from ..serializer.daily_requisition_summary_header_serializer import (
    DailyRequisitionSummaryHeaderListSerializer,
    DailyRequisitionSummaryHeaderDetailSerializer,
    DailyRequisitionSummaryHeaderCreateSerializer,
    DailyRequisitionSummaryHeaderUpdateSerializer,
)
from django.core.cache import cache
from project_management.models import Project
import hashlib
from ..tasks.summary_task import (
    summarize_requisition, SUMMARIZING_CACHE_KEY, SUMMARIZING_CACHE_TTL,
    SUMMARIZE_PROGRESS_KEY, SUMMARIZE_PROGRESS_TTL, SUMMARY_ANALYTICS_VERSION_KEY, time_budget_for,
)
from .summarizer_analytics import SummarizerAnalytics, SUMMARY_ANALYTICS_TTL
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
        """MetadataBuilder contract: ``?static=true`` / ``?dates=true`` / ``?project=true``."""
        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
        if builder.wants('dates'):
            builder.add_list('dates',
                             DailyRequisitionSummaryHeader.objects.with_line_items()
                             .filter(project__project_type__company__id=builder.require_company())
                             .values('date').distinct().order_by('-date'),
                             ['date'])
        if builder.wants('project'):
            builder.add_list('project',
                             Project.objects.filter(project_type__company__id=builder.require_company())
                             .order_by('project_name'),
                             ['project_code', 'project_name'], ['project_code', 'project_name'])
        return builder.build()

    def list_headers(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")

            qs = DailyRequisitionSummaryHeader.objects.with_line_items().filter(
                project__project_type__company__id=company_id,
                project__project_location__in=self.user_locations,
            ).select_related("project")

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

            # Headers nobody has summarized yet stay off the sheet; they only count
            # towards what the Generate button has to do.
            unsummarized_count = qs.filter(is_summarized=False).count()
            qs = qs.filter(is_summarized=True)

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
                "unsummarized_count": unsummarized_count,
                # Hand-edited rows keep their badge but aren't work for the Generate button,
                # which never overwrites them.
                "stale_count": sum(
                    1 for row in serializer.data
                    if row.get("is_stale") and row.get("summary_status") != SummaryStatus.MANUAL
                ),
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
            serializer = DailyRequisitionSummaryHeaderCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            require_project_access(self.user_companies, instance.project)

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

            if "particulars" in serializer.validated_data and (updated.particulars or "").strip() != (old_data["particulars"] or "").strip():
                # Written by hand against the lines as they are now: keep it out of date-wide
                # runs, and don't flag it stale for lines it has already seen.
                updated.summary_status = SummaryStatus.MANUAL
                updated.summarized_at = timezone.now()
                updated.save(update_fields=["summary_status", "summarized_at", "updated_at"])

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
            force = str(self.request.data.get('force', '')).lower() in ('1', 'true', 'yes')
            header_ids = [int(pk) for pk in (self.request.data.get('header_ids') or []) if str(pk).isdigit()] or None
            if header_ids:
                header_ids = list(DailyRequisitionSummaryHeader.objects.filter(
                    pk__in=header_ids, date=date,
                    project__project_type__company__in=self.user_companies,
                    project__project_location__in=self.user_locations,
                ).values_list("pk", flat=True))
                if not header_ids:
                    raise ValidationError("None of the selected summaries belong to this date or to a project you can access.")
            total = DailyRequisitionSummaryHeader.objects.with_line_items().filter(date=date).count()
            if not total:
                raise ValidationError(f"There are no daily site requisitions on {date} to summarize.")
            item_count = DailyRequisitionSummaryLineItem.objects.filter(summary_header__date=date).count()
            budget = time_budget_for(item_count)
            # add() is atomic, so two clicks can't both start a run. The lock outlives the
            # task's hard limit, so a killed worker still releases it.
            if not cache.add(SUMMARIZING_CACHE_KEY.format(date=date), True, timeout=max(SUMMARIZING_CACHE_TTL, budget + 120)):
                raise ValidationError(f"Summarization for {date} is already in progress. Please wait until it completes.")
            cache.set(
                SUMMARIZE_PROGRESS_KEY.format(date=date),
                {"date": date, "status": "QUEUED", "total": len(header_ids) if header_ids else total, "items": item_count, "done": 0, "skipped": 0, "kept": 0,
                 "fallback": 0, "failed": 0, "current": [], "completed_ids": [], "message": ""},
                SUMMARIZE_PROGRESS_TTL,
            )
            try:
                task = summarize_requisition.apply_async(
                    args=[date],
                    kwargs={"force": force, "header_ids": header_ids, "time_budget": budget},
                    soft_time_limit=budget,
                    time_limit=budget + 60,
                )
            except Exception:
                cache.delete(SUMMARIZING_CACHE_KEY.format(date=date))
                cache.delete(SUMMARIZE_PROGRESS_KEY.format(date=date))
                raise
            logger.info(f"Summary for daily requisition summary header for date: {date} is being generated (force={force}).")
            return {"task_id": task.id, "status": "QUEUED", "message": f"Summary generation queued for date: {date}"}
        except Exception:
            raise

    def get_summarize_status(self):
        try:
            date = self.request.query_params.get('date')
            if not date:
                raise ValidationError("date is required.")
            progress = cache.get(SUMMARIZE_PROGRESS_KEY.format(date=date)) or {}
            running = bool(cache.get(SUMMARIZING_CACHE_KEY.format(date=date)))
            status = progress.get("status") or ("RUNNING" if running else "IDLE")
            if not running and status in ("QUEUED", "RUNNING"):
                # The lock expired without the task reporting back: the worker died.
                status = "FAILED"
                progress["message"] = progress.get("message") or "The summarizer stopped without reporting. Check the Celery worker."
            # Old clients read PENDING / SUCCESS.
            legacy = "PENDING" if running else "SUCCESS"
            return {**progress, "date": date, "status": legacy, "state": status, "is_running": running}
        except Exception:
            raise

    def summarizer_analytics(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            date = self.request.query_params.get("date") or timezone.localdate().isoformat()
            if str(company_id) not in {str(c.pk) for c in self.user_companies}:
                raise ValidationError("You do not have access to this company.")
            location_ids = sorted(str(getattr(loc, 'pk', loc)) for loc in self.user_locations)
            version = cache.get(SUMMARY_ANALYTICS_VERSION_KEY, 0)
            key = "summary_analytics:" + hashlib.sha1(
                f"{version}|{company_id}|{date}|{','.join(location_ids)}".encode()
            ).hexdigest()
            data = cache.get(key)
            if data is None:
                data = SummarizerAnalytics(company_id, self.user_locations).build(date)
                cache.set(key, data, SUMMARY_ANALYTICS_TTL)
            return data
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
