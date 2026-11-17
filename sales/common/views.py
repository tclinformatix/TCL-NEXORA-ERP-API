"""
Request plumbing shared by the sales document viewsets. Each viewset keeps its own decorated
actions (the permission feature is part of the decorator) and calls these helpers, the same way
``customer_management.views._MasterViewSet`` is used.
"""
from django.db import transaction
from django.db.models import Q
from rest_framework import status as STATUS, viewsets
from rest_framework.response import Response

from permission_manager.utils import has_permission
from system_manager.utils.document_api import CompanyScopedViewSetMixin

TRUE = ('true', '1', 'yes')


class SalesDocumentViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):
    model = None
    feature = ''
    label = ''
    number_field = ''
    list_serializer = None
    detail_serializer = None
    write_serializer = None
    select_related = ('company', 'customer', 'currency', 'price_list', 'payment_term', 'salesperson')
    filter_fields = ('status', 'customer', 'salesperson', 'project')

    # ── helpers ─────────────────────────────────────────────────────────────────────────────────
    def can(self, action):
        """A permission probed inside an action (override gates), checked like the decorators do."""
        return has_permission(self.request.user, self.feature, action)

    def respond(self, document, message=None, status=STATUS.HTTP_200_OK):
        document = self.model.objects.get(pk=document.pk)
        body = {'data': self.detail_serializer(document, context={'request': self.request}).data}
        if message:
            body['message'] = message
        return Response(body, status=status)

    def snapshot(self, document):
        return self.detail_serializer(self.model.objects.get(pk=document.pk)).data

    def list_queryset(self):
        p = self.request.query_params
        qs = self.scoped(self.model).select_related(*self.select_related)
        if p.get('search'):
            term = p['search'].strip()
            qs = qs.filter(Q(**{f'{self.number_field}__icontains': term})
                           | Q(customer__customer_name__icontains=term)
                           | Q(customer_reference__icontains=term))
        for field in self.filter_fields:
            if p.get(field):
                values = p[field].split(',')
                qs = qs.filter(**{f'{field}__in': values})
        if p.get('date_from'):
            qs = qs.filter(document_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(document_date__lte=p['date_to'])
        return qs

    def _write(self, request, pk=None, save=None, **extra_context):
        """Validate the payload and hand ``validated_data`` to ``save(document, data)``."""
        try:
            if pk is None:
                company = self.company_for(request.data.get('company'))
                document = self.model(company=company)
                before = None
            else:
                document = self.get_scoped(self.model, pk)
                company = document.company
                before = self.snapshot(document)
            serializer = self.write_serializer(
                instance=document if pk else None, data=request.data, partial=pk is not None,
                context={'company': company, 'request': request, **extra_context})
            serializer.is_valid(raise_exception=True)
            with transaction.atomic():
                document = save(document, dict(serializer.validated_data))
            if before is None:
                self.audit('CREATE', document, operation=f'create {self.label}')
                return self.respond(document, f'{self.label.capitalize()} created.', STATUS.HTTP_201_CREATED)
            self.audit('UPDATE', document, operation=f'update {self.label}',
                       changes=self.diff(before, self.snapshot(document)))
            return self.respond(document, f'{self.label.capitalize()} updated.')
        except Exception as exc:
            return self.error(exc)

    def _transition(self, pk, func, message, operation, audit_action='UPDATE'):
        """Run ``func(document)`` (a service call) and answer with the refreshed document."""
        try:
            document = self.get_scoped(self.model, pk)
            before = self.snapshot(document)
            result = func(document) or document
            self.audit(audit_action, result, operation=operation, changes=self.diff(before, self.snapshot(result)))
            return self.respond(result, message)
        except Exception as exc:
            return self.error(exc)

    def _delete(self, pk, allowed_statuses):
        try:
            document = self.get_scoped(self.model, pk)
            if document.status not in allowed_statuses:
                raise ValueError(f'Only a draft {self.label} can be deleted. Cancel it instead.')
            links = getattr(document, 'intercompany_links', None)
            if links is not None and links.exists():
                # Mirrored from a sister company's debit note: cancelling records why on the link.
                raise ValueError(f'This {self.label} was raised from an inter-company debit note. '
                                 'Cancel it instead, so the other company sees why.')
            self.audit('DELETE', document, operation=f'delete {self.label}')
            with transaction.atomic():
                document.lines.all().delete()
                document.delete()
            return Response({'message': f'{self.label.capitalize()} deleted.'})
        except Exception as exc:
            return self.error(exc)
