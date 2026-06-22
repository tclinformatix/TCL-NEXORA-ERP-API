from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history

from .utils import (
    StakeholderUtils, CommentUtils, MentionUtils, NotificationUtils,
    CommunicationPlanUtils, CommunicationActivityUtils,
)
from ..models import (
    Stakeholder, Comment, Mention, Notification,
    CommunicationPlan, CommunicationActivity,
)

import logging
logger = logging.getLogger(__name__)

FEATURE = 'stakeholder-management'


def _vmsg(e):
    if hasattr(e, "message_dict") and e.message_dict:
        return " | ".join(f"{f}: {'; '.join(str(m) for m in msgs)}" for f, msgs in e.message_dict.items())
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)


class StakeholderViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return StakeholderUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-stakeholders', permission_classes=[IsAuthenticated])
    def fetch_stakeholders(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching stakeholders. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-stakeholder', permission_classes=[IsAuthenticated])
    def get_stakeholder(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Stakeholder.DoesNotExist:
            return Response({'error': f"Stakeholder not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching stakeholder {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching stakeholder. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-stakeholder', permission_classes=[IsAuthenticated])
    def create_stakeholder(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating stakeholder. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-stakeholder', permission_classes=[IsAuthenticated])
    def update_stakeholder(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Stakeholder.DoesNotExist:
            return Response({'error': f"Stakeholder not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating stakeholder {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-stakeholder', permission_classes=[IsAuthenticated])
    def delete_stakeholder(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Stakeholder.DoesNotExist:
            return Response({'error': f"Stakeholder not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete stakeholder: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting stakeholder {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting stakeholder. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='interest-matrix', permission_classes=[IsAuthenticated])
    def interest_matrix(self, request):
        try:
            return Response(self.utils.interest_matrix(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building interest matrix. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-stakeholder-history', permission_classes=[IsAuthenticated])
    def get_stakeholder_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except Stakeholder.DoesNotExist:
            return Response({'error': f"Stakeholder not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching stakeholder history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching stakeholder history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='get-stakeholder-model-history', permission_classes=[IsAuthenticated])
    def get_stakeholder_model_history(self, request):
        try:
            return Response(get_model_class_history(Stakeholder), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching stakeholder model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


# ===================== Generic engagement services (cross-phase `pf/...`) =====================
class CommentViewSet(viewsets.ViewSet):
    """Generic threaded comments on any planning entity (`pf/comments`)."""

    FEATURE = FEATURE

    @property
    def utils(self):
        return CommentUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-comments', permission_classes=[IsAuthenticated])
    def fetch_comments(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching comments. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-comment', permission_classes=[IsAuthenticated])
    def get_comment(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except Comment.DoesNotExist:
            return Response({'error': f"Comment not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching comment {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching comment. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-comment', permission_classes=[IsAuthenticated])
    def create_comment(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating comment. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-comment', permission_classes=[IsAuthenticated])
    def update_comment(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except Comment.DoesNotExist:
            return Response({'error': f"Comment not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating comment {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-comment', permission_classes=[IsAuthenticated])
    def delete_comment(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except Comment.DoesNotExist:
            return Response({'error': f"Comment not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting comment {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting comment. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class MentionViewSet(viewsets.ViewSet):
    """The acting employee's @mentions (`pf/mentions`)."""

    FEATURE = FEATURE

    @property
    def utils(self):
        return MentionUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-mentions', permission_classes=[IsAuthenticated])
    def fetch_mentions(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching mentions. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='mark-read', permission_classes=[IsAuthenticated])
    def mark_read(self, request, pk=None):
        try:
            return Response(self.utils.mark_read(pk), status=STATUS.HTTP_200_OK)
        except Mention.DoesNotExist:
            return Response({'error': f"Mention not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error marking mention read {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class NotificationViewSet(viewsets.ViewSet):
    """The acting employee's notification ledger (`pf/notifications`)."""

    FEATURE = FEATURE

    @property
    def utils(self):
        return NotificationUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-notifications', permission_classes=[IsAuthenticated])
    def fetch_notifications(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching notifications. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='mark-read', permission_classes=[IsAuthenticated])
    def mark_read(self, request, pk=None):
        try:
            return Response(self.utils.mark_read(pk), status=STATUS.HTTP_200_OK)
        except Notification.DoesNotExist:
            return Response({'error': f"Notification not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error marking notification read {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


# ===================== Communication plans & activities =====================
class CommunicationPlanViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return CommunicationPlanUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-plans', permission_classes=[IsAuthenticated])
    def fetch_plans(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching communication plans. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-plan', permission_classes=[IsAuthenticated])
    def get_plan(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except CommunicationPlan.DoesNotExist:
            return Response({'error': f"Plan not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching plan. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-plan', permission_classes=[IsAuthenticated])
    def create_plan(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating plan. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-plan', permission_classes=[IsAuthenticated])
    def update_plan(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except CommunicationPlan.DoesNotExist:
            return Response({'error': f"Plan not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-plan', permission_classes=[IsAuthenticated])
    def delete_plan(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except CommunicationPlan.DoesNotExist:
            return Response({'error': f"Plan not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete plan: it is referenced by other records."}, status=STATUS.HTTP_400_BAD_REQUEST)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting plan {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting plan. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-plan-history', permission_classes=[IsAuthenticated])
    def get_plan_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except CommunicationPlan.DoesNotExist:
            return Response({'error': f"Plan not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching plan history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching plan history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='get-plan-model-history', permission_classes=[IsAuthenticated])
    def get_plan_model_history(self, request):
        try:
            return Response(get_model_class_history(CommunicationPlan), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching plan model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class CommunicationActivityViewSet(viewsets.ViewSet):
    FEATURE = FEATURE

    @property
    def utils(self):
        return CommunicationActivityUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-activities', permission_classes=[IsAuthenticated])
    def fetch_activities(self, request):
        try:
            plan_id = request.query_params.get('plan')
            if not plan_id:
                return Response({'error': "plan is required"}, status=STATUS.HTTP_400_BAD_REQUEST)
            return Response(self.utils.fetch(plan_id), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching activities. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-activity', permission_classes=[IsAuthenticated])
    def get_activity(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=STATUS.HTTP_200_OK)
        except CommunicationActivity.DoesNotExist:
            return Response({'error': f"Activity not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching activity {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching activity. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-activity', permission_classes=[IsAuthenticated])
    def create_activity(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating activity. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-activity', permission_classes=[IsAuthenticated])
    def update_activity(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except CommunicationActivity.DoesNotExist:
            return Response({'error': f"Activity not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating activity {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-activity', permission_classes=[IsAuthenticated])
    def delete_activity(self, request, pk=None):
        try:
            return Response({'message': self.utils.delete(pk)}, status=STATUS.HTTP_200_OK)
        except CommunicationActivity.DoesNotExist:
            return Response({'error': f"Activity not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting activity {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error deleting activity. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-activity-history', permission_classes=[IsAuthenticated])
    def get_activity_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except CommunicationActivity.DoesNotExist:
            return Response({'error': f"Activity not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching activity history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Error fetching activity history. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
