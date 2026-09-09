"""
Hub metadata endpoints.

    GET reports/catalogue/list/    the report catalogue (groups -> reports -> filters)
    GET reports/catalogue/utils/   filter option sources for a company

Gated on ``project-reports.view`` only. The catalogue lists financial reports as
well, but listing a report is not disclosing its contents — a user with only the
operational grant sees the financial cards greyed out (each report carries a
``financial`` flag) and is refused at the report's own endpoint. Gating the
catalogue on both grants would instead leave such a user with an empty hub and no
explanation.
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

from accounting.models import Account
from project_management.planning_and_forecasting.models.budget import COST_TYPE_CHOICES

from ..base.report_context import (
    GROUP_BY_OPTIONS, PROJECT_DATE_BASES, ProjectReportContext,
)
from ..base.views import FINANCIAL_REPORT_FEATURE, REPORT_FEATURE
from .registry import catalogue

logger = logging.getLogger(__name__)

PERIOD_OPTIONS = [
    {'id': 'day', 'name': 'Day'},
    {'id': 'week', 'name': 'Week'},
    {'id': 'month', 'name': 'Month'},
]

#: What the Project Cost Ledger counts as spend — see that report's docstring.
LEDGER_BASES = [
    {'id': 'cost', 'name': 'Cost accounts only (ties to the P&L)'},
    {'id': 'all', 'name': 'Full project ledger (every account type)'},
]

PROJECT_WORK_STATUSES = [
    {'id': value, 'name': label}
    for value, label in (
        ('pending', 'Pending'), ('planned', 'Planned'), ('in_progress', 'In Progress'),
        ('paused', 'Paused'), ('delayed', 'Delayed'), ('cancelled', 'Cancelled'),
        ('completed', 'Completed'), ('closed', 'Closed'),
    )
]

IPC_STATUSES = [
    {'id': value, 'name': label}
    for value, label in (
        ('draft', 'Draft'), ('submitted', 'Submitted'), ('certified', 'Certified'),
        ('invoiced', 'Invoiced'), ('received', 'Received'), ('rejected', 'Rejected'),
    )
]


class ProjectReportCatalogueViewSet(viewsets.ViewSet):

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='list', permission_classes=[IsAuthenticated])
    def list_catalogue(self, request):
        try:
            groups = catalogue()
            return Response({
                'groups': groups,
                'report_count': sum(len(group['reports']) for group in groups),
                'features': {
                    'operational': REPORT_FEATURE,
                    'financial': FINANCIAL_REPORT_FEATURE,
                },
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build report catalogue: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        try:
            context = ProjectReportContext(request)

            payload = {
                'companies': CompanyModelSnapshotListSerializer(
                    context.user_companies, many=True).data,
                'date_bases': [{'id': key, 'name': label}
                               for key, label in PROJECT_DATE_BASES.items()],
                'group_by_options': [{'id': key, 'name': label}
                                     for key, label in GROUP_BY_OPTIONS.items()],
                'periods': PERIOD_OPTIONS,
                'ledger_bases': LEDGER_BASES,
                'account_types': [{'id': value, 'name': label}
                                  for value, label in Account.ACCOUNT_TYPES],
                'cost_types': [{'id': value, 'name': label}
                               for value, label in COST_TYPE_CHOICES],
                'statuses': IPC_STATUSES,
                'project_work_statuses': PROJECT_WORK_STATUSES,
            }
            return Response(payload, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Failed to build report filter options: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
