"""
Approval Center endpoints.

Reachable by anyone who can open a dashboard: `approval-center:view` OR
`analytics:view`.

It was `approval-center:view` alone, and that is why the panel was missing for
most of the people it exists for. Being a NAMED SIGNATORY is what puts work in
this queue, and it is granted in the signatory engine, not in the permission
table -- so a manager sitting on eight approval layers, doing the approving all
day, opened the workspace to no Approval Center at all unless somebody had also
remembered to tick a separate feature for them. The screen was gated on
something unrelated to the thing that fills it.

Widening it is safe because the feature never protected the data in the first
place, as the paragraph this replaces already said: `PendingApprovalQuery`
returns only rows where the caller is a named approver on a live layer. A
warehouse clerk with no signatory rows now gets an empty panel instead of a 403,
and still cannot learn that a vendor bill exists.

Still read-only. Approving and rejecting stay on
`system-manager/signatory-layer-approval/`, where `approve()` re-runs
`can_be_actioned_by` inside a transaction. Two reasons to keep it that way: the
authorisation logic should have exactly one home, and a dashboard that could
mutate approvals would need every guard the engine already has, reimplemented
and kept in step.
"""
import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from permission_manager.decorators import require_any_permission

from analytics.core import params as param_utils
from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError

from .service import ApprovalCenterService

logger = logging.getLogger(__name__)

FEATURE = 'approval-center'

#: The workspace baseline. Everyone who can open a dashboard holds it, which is
#: the point -- see the module docstring.
ANALYTICS = 'analytics'

#: Either grant opens the screen; the row filter decides what is on it.
SEEN_BY = [(FEATURE, 'view'), (ANALYTICS, 'view')]


class ApprovalCenterViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    def _service(self, request):
        return ApprovalCenterService(ERPAnalyticsContext.build(request))

    @require_any_permission(SEEN_BY)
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

    @require_any_permission(SEEN_BY)
    @action(detail=False, methods=['GET'], url_path='queue')
    def queue(self, request):
        try:
            limit, offset = param_utils.get_pagination(request.query_params)
            content_type_id = param_utils.get_int(
                request.query_params, 'content_type', minimum=1,
            )
            # Which bridged HRM workflow, when `content_type` is the shared
            # `HRMTaskSnapshot`. Unconstrained by `choices` on purpose:
            # `HRMTaskType` rows are created by admins at runtime, so a fixed
            # list here would 400 on the next workflow somebody registers. An
            # unknown value simply matches nothing.
            task_type = param_utils.get_str(request.query_params, 'task_type')
            sort = param_utils.get_str(
                request.query_params, 'sort', default='age', choices=('age', 'recent'),
            )
            return Response(self._service(request).queue(
                content_type_id=content_type_id, task_type=task_type,
                limit=limit, offset=offset, sort=sort,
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
