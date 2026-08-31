"""
Shared ViewSets for project_management report exports.

Three flavours, because the module has two different kinds of report and they
are not gated the same way:

``ProjectReportViewSet``
    The 11 master-data list reports (Projects, Work Types, BOQ headers …). Each
    is gated on *its own* feature's ``view``/``export`` — the export button sits
    on the page the user is already allowed to see, so no separate reporting
    grant is needed. ``@require_hrm_permission`` can't express that as a static
    decorator (the feature varies per subclass while the three actions are
    defined once here), so the same ``HRMPermissionClient.check_user_permission``
    call the decorator itself makes is invoked directly, per-request, and
    ``__init_subclass__`` does the registry registration the decorator would
    otherwise have done at import time.

``ProjectAnalyticsReportViewSet`` / ``ProjectFinancialReportViewSet``
    The analytical hub. These use the ordinary decorator against one shared
    feature each, exactly like ``requisition-reports`` and ``accounting-reports``.
    The split is deliberate: a work-breakdown register and a project P&L are not
    the same disclosure. Margin, cost-per-account and profitability ranking sit
    behind ``project-financial-reports`` so that grant can be given to finance
    without also handing out every operational register — and withheld from site
    staff who legitimately need the material and progress reports.

⚠ Every ViewSet built on these must stay mounted in ``urls.py``.
``@require_hrm_permission`` registers its feature at *import* time and the
permission registry resolves the root URLConf to trigger that import — an
unmounted viewset silently vanishes from the registry, and every non-superuser
then gets a permanent 403 with nothing reporting why.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.client import HRMPermissionClient, resolve_hrm_user_id
from permission_manager.decorators import require_hrm_permission
from permission_manager.registry import register_requirement
from report_engine.views import SectionReportViewSetMixin
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)

#: Operational reports — registers, materials, progress, structure.
REPORT_FEATURE = 'project-reports'
#: Financial reports — P&L, cost, budget consumption, WIP, billing, margin.
FINANCIAL_REPORT_FEATURE = 'project-financial-reports'


class ProjectAnalyticsReportViewSet(SectionReportViewSetMixin, viewsets.ViewSet):
    """PDF (inline, opens in a new tab), Excel (download) and JSON preview."""

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='preview', permission_classes=[IsAuthenticated])
    def preview(self, request):
        return self.do_preview(request)

    @require_hrm_permission(REPORT_FEATURE, 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_hrm_permission(REPORT_FEATURE, 'export')
    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_excel(self, request):
        return self.do_export_excel(request)


class ProjectFinancialReportViewSet(SectionReportViewSetMixin, viewsets.ViewSet):
    """Same three endpoints, behind the financial grant — see the module docstring."""

    @require_hrm_permission(FINANCIAL_REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='preview', permission_classes=[IsAuthenticated])
    def preview(self, request):
        return self.do_preview(request)

    @require_hrm_permission(FINANCIAL_REPORT_FEATURE, 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_hrm_permission(FINANCIAL_REPORT_FEATURE, 'export')
    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_excel(self, request):
        return self.do_export_excel(request)


class ProjectReportViewSet(viewsets.ViewSet):
    """Per-feature gating for the master-data list reports — see the module
    docstring for why this one cannot use the decorator.

    Subclass contract::

        class WorkTypeReportViewSet(ProjectReportViewSet):
            report_class = WorkTypeReport
            permission_feature = 'work-type'
    """

    report_class = None
    #: The permission feature this report's export is gated on — set per subclass.
    permission_feature = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if cls.permission_feature:
            register_requirement(
                cls.permission_feature, ['view', 'export'],
                source=f'{cls.__module__}.{cls.__qualname__}',
            )

    @property
    def report(self):
        return self.report_class(self.request)

    @staticmethod
    def _params(request):
        return {key: value for key, value in request.query_params.items()}

    def _feature(self):
        return self.permission_feature or 'project-management'

    def _check_permission(self, request, action_name):
        # Unscoped, like every other `@require_hrm_permission` call site in this
        # codebase (none pass `company_field`): HRM's `Permission.company` is
        # keyed by HRM's own integer Company id, but `company_id` here is ERP's
        # `CompanyModelSnapShot` UUID — a different id space entirely, so forwarding
        # it as a scope filter can only ever fail to match. Company-level data
        # access is enforced separately, by `ProjectReportContext.resolve_company()`.
        allowed = HRMPermissionClient.check_user_permission(
            user_id=resolve_hrm_user_id(request.user),
            feature=self._feature(),
            action=action_name,
        )
        if allowed:
            return None
        return Response(
            {'error': f'Permission denied: {self._feature()}.{action_name}',
             'code': 'PERMISSION_DENIED', 'feature': self._feature(), 'action': action_name},
            status=STATUS.HTTP_403_FORBIDDEN,
        )

    def _run(self, handler, request, label):
        try:
            return handler(self._params(request))
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected %s: %s', label, message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error generating %s: %s', label, message, exc_info=True)
            return Response({'error': f'Error generating {label}. {message}'},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['GET'], url_path='preview', permission_classes=[IsAuthenticated])
    def preview(self, request):
        denied = self._check_permission(request, 'view')
        if denied:
            return denied
        result = self._run(self.report.preview, request, 'report preview')
        if isinstance(result, Response):
            return result
        return Response(result, status=STATUS.HTTP_200_OK)

    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_pdf(self, request):
        denied = self._check_permission(request, 'export')
        if denied:
            return denied
        return self._run(self.report.generate_pdf, request, 'report pdf')

    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_excel(self, request):
        denied = self._check_permission(request, 'export')
        if denied:
            return denied
        return self._run(self.report.generate_excel, request, 'report excel')
