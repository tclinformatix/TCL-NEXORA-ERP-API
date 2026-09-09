"""
Approval Center endpoints.

Read-only by design. Approving and rejecting stay on
`system-manager/signatory-layer-approval/`, where `approve()` re-runs
`can_be_actioned_by` inside a transaction. Two reasons to keep it that way: the
authorisation logic should have exactly one home, and a dashboard that could
mutate approvals would need every guard the engine already has, reimplemented
and kept in step.

Gated on a new `approval-center` feature rather than on each underlying module's
permission. The queue spans thirty-one entity types; requiring the union would
make it grantable to nobody, and requiring any-of would let a warehouse clerk's
`stock-adjustment:view` reveal the existence of pending vendor bills. The row
filter is what actually protects the data -- a caller only ever sees rows they
are personally a named approver on -- so the feature gates the *screen*, not the
data.
"""
import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from permission_manager.decorators import require_hrm_permission

from analytics.core import params as param_utils
from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError

from .service import ApprovalCenterService

logger = logging.getLogger(__name__)

FEATURE = 'approval-center'


class ApprovalCenterViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    def _service(self, request):
        return ApprovalCenterService(ERPAnalyticsContext.build(request))

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        try:
            return Response(self._service(request).summary())
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            logger.exception('Approval Center summary failed')
            return Response(
                {'error': 'The approval summary could not be built.',
                 'code': 'ProviderError'},
                status=500,
            )

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='queue')
    def queue(self, request):
        try:
            limit, offset = param_utils.get_pagination(request.query_params)
            content_type_id = param_utils.get_int(
                request.query_params, 'content_type', minimum=1,
            )
            sort = param_utils.get_str(
                request.query_params, 'sort', default='age', choices=('age', 'recent'),
            )
            return Response(self._service(request).queue(
                content_type_id=content_type_id, limit=limit, offset=offset, sort=sort,
            ))
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            logger.exception('Approval Center queue failed')
            return Response(
                {'error': 'The approval queue could not be built.',
                 'code': 'ProviderError'},
                status=500,
            )
