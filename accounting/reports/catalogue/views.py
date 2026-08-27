"""
Hub metadata endpoints.

    GET reports/catalogue/list/    the report catalogue (groups -> reports -> filters)
    GET reports/catalogue/utils/   small/static filter option sources for a company

Anything that can grow without bound (accounts, parties, cost centres, projects) lives instead
under ``reports/lookups/`` — see ``base.lookup_views``.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.error_flattener import flatten_error

from accounting.models import Account, JournalEntry
from accounting.subsidiary_ledger_management.models import SubsidiaryEntityType

from ..base.report_context import AccountingReportContext, DEPTH_CHOICES
from ..base.views import REPORT_FEATURE
from .registry import catalogue

logger = logging.getLogger(__name__)

DEPTH_OPTIONS = [
    {'id': 'summary', 'name': 'Summary (top level only)'},
    {'id': 'standard', 'name': 'Standard (2 levels)'},
    {'id': 'detailed', 'name': 'Detailed (3 levels)'},
    {'id': 'full', 'name': 'Full (down to every account)'},
]

COMPARATIVE_OPTIONS = [
    {'id': 'none', 'name': 'No comparison'},
    {'id': 'prior_period', 'name': 'Prior period'},
    {'id': 'prior_year', 'name': 'Prior year'},
]

GROUP_BY_OPTIONS = [
    {'id': 'journal', 'name': 'Voucher Type'},
    {'id': 'date', 'name': 'Date'},
    {'id': 'none', 'name': 'No grouping'},
]

PERIOD_GRAIN_OPTIONS = [
    {'id': 'month', 'name': 'Month'},
    {'id': 'quarter', 'name': 'Quarter'},
]


def _choices(source):
    return [{'id': value, 'name': label} for value, label in source]


class AccountingReportCatalogueViewSet(viewsets.ViewSet):

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='list', permission_classes=[IsAuthenticated])
    def list_catalogue(self, request):
        try:
            groups = catalogue()
            return Response({
                'groups': groups,
                'report_count': sum(len(group['reports']) for group in groups),
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build report catalogue: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            context = AccountingReportContext(request)

            payload = {
                'companies': CompanyModelSnapshotListSerializer(context.user_companies, many=True).data,
                # The same list again in the {id, name} shape every generic filter source uses.
                # `companies` above keeps the serializer's `company_name` because the hub's own
                # company selector reads it; ReportFilterPanel's `optionsFor` looks for `name`
                # and would otherwise render the consolidation picker as a column of UUIDs.
                'consolidation_companies': [
                    {'id': str(entry.pk), 'name': entry.company_name or str(entry.pk)}
                    for entry in context.user_companies
                ],
                'account_types': _choices(Account.ACCOUNT_TYPES),
                'voucher_statuses': _choices(JournalEntry.STATUS),
                'entity_types': _choices(SubsidiaryEntityType.choices),
                'depths': DEPTH_OPTIONS,
                'comparatives': COMPARATIVE_OPTIONS,
                'group_by_options': GROUP_BY_OPTIONS,
                'period_grains': PERIOD_GRAIN_OPTIONS,
                'coa_scopes': [],
                'fiscal_years': [],
            }

            company_id = request.query_params.get('company_id') or request.query_params.get('company')
            if company_id:
                # Both lists are per-company and bounded — a company runs a handful of charts and
                # a handful of fiscal years — so they belong here rather than behind a paginated
                # lookup. Resolving the company also enforces the user's access to it.
                company = context.resolve_company({'company_id': company_id})
                payload['coa_scopes'] = context.available_coa_scopes(company)
                payload['fiscal_years'] = [
                    {'id': str(year.id),
                     'name': (f'{year.start_date:%d %b %Y} → {year.end_date:%d %b %Y}'
                              + (' (active)' if year.is_active else '')
                              + (' — closed' if year.is_closed else ''))}
                    for year in context.company_fiscal_years(company)
                ]
            return Response(payload, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Failed to build report filter options: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


#: Re-exported for the depth filter's validation, so the option list and the parser cannot
#: drift apart.
assert set(DEPTH_CHOICES) == {option['id'] for option in DEPTH_OPTIONS}
