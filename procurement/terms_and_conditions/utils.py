from system_manager.utils.metadata_builder import MetadataBuilder
import logging
from django.core.exceptions import ValidationError
from django.db import transaction, DatabaseError
from django.db.models import Q
from django.utils.timezone import localtime
from system_manager.utils.system_manager_utils import SystemManager
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from .models import TermsandConditions
from .serializer import (
    TermsandConditionsListSerializer,
    TermsandConditionsDetailSerializer,
    TermsandConditionsCreateSerializer,
    TermsandConditionsUpdateSerializer,
)
from system_manager.utils.pagination_utils import Pagination
from supplier_management.models import Supplier
logger = logging.getLogger(__name__)


class TermsandConditionsUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def utility_informations(self):
        """MetadataBuilder contract: ``?static=true`` / ``?suppliers=true``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
        if builder.wants('suppliers'):
            builder.add_list('suppliers', Supplier.objects.filter(company__id=builder.require_company()).order_by('supplier_name'),
                             ['id', 'supplier_name'], ['supplier_name', 'vendor_code'])
        return builder.build()

    def list_terms(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required.")

            qs = TermsandConditions.objects.filter(company__id=company_id)

            search = self.request.query_params.get('search')
            is_active = self.request.query_params.get('is_active')

            if search:
                qs = qs.filter(
                    Q(title__icontains=search)
                    | Q(terms_and_conditions__icontains=search)
                )
            if is_active is not None:
                qs = qs.filter(is_active=is_active.lower() in ('true', '1'))

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = TermsandConditionsListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    def get_terms(self, pk):
        try:
            instance = SystemManager.validate_user_access(
                TermsandConditions, pk, self.user_companies,
                {'company__in': self.user_companies},
            )
        except TermsandConditions.DoesNotExist:
            raise ValidationError(f"Terms and Conditions with id {pk} not found.")
        return TermsandConditionsDetailSerializer(instance).data

    @transaction.atomic
    def create_terms(self):
        try:
            serializer = TermsandConditionsCreateSerializer(
                data=self.request.data,
                context={'request': self.request},
            )
            serializer.is_valid(raise_exception=True)
            SystemManager._check_user_company_permission(
                self.user_companies, serializer.validated_data['company'].pk)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
            logger.info(f"Terms and Conditions created: pk={instance.pk} title={instance.title}")
            return TermsandConditionsDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def update_terms(self, pk):
        try:
            try:
                instance = TermsandConditions.objects.get(pk=pk)
            except TermsandConditions.DoesNotExist:
                raise ValidationError(f"Terms and Conditions with id {pk} not found.")

            SystemManager._check_user_company_permission(
                self.user_companies,
                instance.company.pk,
            )
            old_data = TermsandConditionsDetailSerializer(instance).data

            serializer = TermsandConditionsUpdateSerializer(
                instance, data=self.request.data, partial=True,
                context={'request': self.request},
            )
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()

            changes = self.audit_logger._get_changes(
                old_data=old_data,
                new_data=TermsandConditionsDetailSerializer(updated).data,
            )
            self.audit_logger.log_action(
                request=self.request, action='UPDATE', instance=updated, changes=changes,
            )
            logger.info(f"Terms and Conditions updated: pk={pk}")
            return TermsandConditionsDetailSerializer(updated).data
        except Exception:
            raise

    @transaction.atomic
    def delete_terms(self, pk):
        try:
            try:
                instance = TermsandConditions.objects.get(pk=pk)
            except TermsandConditions.DoesNotExist:
                raise ValidationError(f"Terms and Conditions with id {pk} not found.")

            SystemManager._check_user_company_permission(
                self.user_companies,
                instance.company.pk,
            )
            instance_data = TermsandConditionsDetailSerializer(instance).data
            self.audit_logger.log_action(
                request=self.request, action='DELETE', instance=instance, changes=instance_data,
            )
            logger.info(f"Terms and Conditions deleted: pk={pk}")
            instance.delete()
        except Exception:
            raise

    def get_terms_history(self, pk):
        try:
            try:
                instance = TermsandConditions.objects.select_related('company').get(pk=pk)
            except TermsandConditions.DoesNotExist:
                raise ValidationError(f"Terms and Conditions with id {pk} not found.")

            history_queryset = CRUDLog.objects.for_object(instance).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    'terms_id': str(pk),
                    'title': instance.title,
                    'total_changes': 0,
                    'message': 'No history available for this Terms and Conditions.',
                    'history': [],
                }

            formatted_history = []

            for log_entry in history_queryset:
                entry = {
                    'id': str(log_entry.id),
                    'timestamp': localtime(log_entry.timestamp).isoformat(),
                    'action': log_entry.action,
                    'action_type': log_entry.get_action_display(),
                    'performed_by': log_entry.user_display_name,
                    'user_type': log_entry.get_user_type_display_verbose(),
                    'description': log_entry.operation or log_entry.get_action_display(),
                    'ip_address': log_entry.ip_address or 'Unknown',
                }

                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        old_value = change_data.get('old', 'N/A')
                        new_value = change_data.get('new', 'N/A')
                        changes_made.append({
                            'field': field_name,
                            'field_name': _format_field_name(field_name),
                            'old_value': str(old_value),
                            'new_value': str(new_value),
                            'display': _format_change_display(field_name, old_value, new_value),
                        })

                entry['changes_made'] = changes_made
                entry['changes_count'] = len(changes_made)

                if log_entry.action == 'CREATE':
                    entry['summary'] = 'Terms and Conditions created'
                elif log_entry.action == 'DELETE':
                    entry['summary'] = 'Terms and Conditions deleted'
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        entry['summary'] = (
                            f"Updated {changed_fields[0]}"
                            if len(changed_fields) == 1
                            else f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                        )
                    else:
                        entry['summary'] = 'Updated (no changes recorded)'
                else:
                    entry['summary'] = log_entry.get_action_display()

                formatted_history.append(entry)

            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()

            response_data = {
                'terms_id': str(pk),
                'title': instance.title,
                'total_changes': history_queryset.count(),
                'history': formatted_history,
            }

            if creation_log:
                response_data['created_at'] = localtime(creation_log.timestamp).isoformat()
                response_data['created_by'] = creation_log.user_display_name
                response_data['created_by_type'] = creation_log.get_user_type_display_verbose()
                response_data['created_by_ip'] = creation_log.ip_address or "Unknown"

            if last_modification:
                response_data['last_modified_at'] = localtime(last_modification.timestamp).isoformat()
                response_data['last_modified_by'] = last_modification.user_display_name
                response_data['last_modified_by_type'] = last_modification.get_user_type_display_verbose()
                response_data['last_modified_by_ip'] = last_modification.ip_address or "Unknown"

            logger.info(f"Retrieved {len(formatted_history)} history records for Terms and Conditions pk={pk}")
            return response_data

        except TermsandConditions.DoesNotExist:
            raise ValidationError(f"Terms and Conditions with id {pk} not found.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Terms and Conditions history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Terms and Conditions history: {str(e)}", exc_info=True)
            raise
