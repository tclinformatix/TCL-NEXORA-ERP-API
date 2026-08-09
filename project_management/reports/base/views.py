"""
Shared ViewSet for project_management report exports.

Every report gets the same three endpoints with identical error handling, so a
report's own ``views.py`` is three lines::

    class WorkTypeReportViewSet(ProjectReportViewSet):
        report_class = WorkTypeReport
        permission_feature = 'work-type'

Each report is gated on *its own* feature's ``export`` permission rather than a
shared reporting permission — the export button sits on the page the user is
already allowed to view, so no separate reporting grant is needed (same
rationale as the Goods Receipt Note receipt in inventory_management).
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
from permission_manager.registry import register_requirement
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)


class ProjectReportViewSet(viewsets.ViewSet):
    """PDF (inline, opens in a new tab), Excel (download) and JSON preview.

    Each report is gated on *its own* feature's permission (``permission_feature``,
    set per subclass) rather than one shared reporting permission — the export
    button sits on the page the user is already allowed to view, so no separate
    reporting grant is needed. ``@require_hrm_permission`` can't be used here as a
    static decorator because the feature name varies per subclass while these
    three actions are defined once on the base class, so the same
    ``HRMPermissionClient.check_user_permission`` call the decorator itself makes
    is invoked directly, per-request, against ``permission_feature``.

    That bypass means the decorator's own ``register_requirement`` call never
    runs for these actions, and ``manage.py export_permission_registry`` would
    push HRM a feature list with no 'export' action to grant. ``__init_subclass__``
    registers it once per subclass, at class-definition (i.e. import) time —
    the same point ``@require_hrm_permission`` registers it — so every concrete
    report ends up in the registry exactly as if the decorator had been used.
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
