"""
Plumbing shared by the document viewsets of the sales and production modules: company-scoped
lookups, pagination in the standard envelope, error responses and audit history.

    class SalesOrderViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):
        def fetch(self, request):
            qs = self.scoped(SalesOrder).filter(...)
            return self.paginated(qs, SalesOrderListSerializer)
"""
import logging

from rest_framework import status as STATUS
from rest_framework.response import Response

from audit.utils import build_identifier_fields, get_model_class_history, get_object_audit_history
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error
from system_manager.utils.company_scope import company_path
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

logger = logging.getLogger(__name__)


class CompanyScopedViewSetMixin:
    pagination_class = CustomPageNumberPagination

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def user_companies(self):
        """Companies this user may act in (all of them, for a superuser)."""
        if not hasattr(self, '_user_companies'):
            _, self._user_companies = UserAccessServiceUtils(self.request).get_user_company()
        return self._user_companies

    @property
    def employee(self):
        from accounting.bank_management.utils.request_context import get_acting_employee
        if not hasattr(self, '_employee'):
            self._employee = get_acting_employee(self.request)
        return self._employee

    def scoped(self, model):
        """``model`` rows in the caller's companies, narrowed to ``?company=`` when given."""
        path = company_path(model)
        qs = model.objects.filter(**{f'{path}__in': self.user_companies})
        company = self.request.query_params.get('company') or self.request.query_params.get('company_id')
        if company:
            qs = qs.filter(**{f'{path}__id': company})
        return qs

    def get_scoped(self, model, pk, label=None):
        from django.core.exceptions import ValidationError
        path = company_path(model)
        obj = model.objects.filter(pk=pk, **{f'{path}__in': self.user_companies}).first()
        if obj is None:
            raise ValidationError(
                f'{label or model._meta.verbose_name.title()} not found, or not accessible for your company.')
        return obj

    def company_for(self, company_id):
        """The CompanyModelSnapShot ``company_id`` if the caller may act in it."""
        from django.core.exceptions import ValidationError
        company = next((c for c in self.user_companies if str(c.pk) == str(company_id)), None)
        if company is None:
            raise ValidationError('Select a company you have access to.')
        return company

    def paginated(self, queryset, serializer_class, context=None):
        page = self.paginator.paginate_queryset(queryset, self.request)
        data = serializer_class(page, many=True, context=context or {'request': self.request}).data
        return self.paginator.get_paginated_response(data)

    @staticmethod
    def error(exc, status=STATUS.HTTP_400_BAD_REQUEST):
        return Response({'error': flatten_error(exc)}, status=status)

    def object_history(self, obj, label):
        history = get_object_audit_history(obj=obj, identifier_fields=build_identifier_fields(obj), label=label)
        return Response(history, status=STATUS.HTTP_200_OK)

    def model_history(self, model):
        return Response(get_model_class_history(model_class=model, request=self.request), status=STATUS.HTTP_200_OK)

    @staticmethod
    def diff(before, after):
        """Field-level {field: {old, new}} between two serialised snapshots; unchanged fields are left out."""
        from audit.mixins import AuditLogMixin
        def rows(value):
            # Child rows replaced on save get new ids; compare what they say, not their keys.
            if isinstance(value, list):
                return [{k: v for k, v in row.items() if k != 'id'} if isinstance(row, dict) else row for row in value]
            return value

        # Timestamps always move on save; they are the log row's own timestamp, not a change.
        def strip(data):
            return {k: rows(v) for k, v in (data or {}).items() if not k.endswith('_at')}

        return AuditLogMixin()._get_changes(old_data=strip(before), new_data=strip(after))

    def audit(self, action, instance, operation, changes=None):
        """Write a CRUD audit row; never lets an audit failure break the request."""
        try:
            from audit.mixins import AuditLogMixin
            AuditLogMixin().log_action(self.request, action, instance, changes=changes, operation=operation)
        except Exception:
            logger.warning('Audit log failed for %s %s', action, instance, exc_info=True)
