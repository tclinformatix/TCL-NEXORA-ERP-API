import logging

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import AllowAny
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt

from .authentication import ServiceAuthentication
from .tasks import process_webhook_event

logger = logging.getLogger(__name__)

# entity types this consumer knows how to apply (must match WebhookService routes)
KNOWN_ENTITY_TYPES = {
    'company', 'location', 'employee',
    'skill', 'pay_rate', 'leave', 'attendance', 'shift',
    'hrm_task',
}


@method_decorator(csrf_exempt, name='dispatch')
class WebhookReceiverView(APIView):
    """
    Receive real-time webhook notifications from HRM.

    Validates the HMAC service signature (via ``ServiceAuthentication``), then
    hands the event to Celery and returns ``202 Accepted`` immediately so the HRM
    sender is never blocked on ERP's processing. If the event cannot be queued,
    a 5xx is returned so the HRM outbox retries (nothing is lost).
    """
    authentication_classes = [ServiceAuthentication]
    # HMAC service auth (above) is the security control; there is no end-user, so
    # override the project default of IsAuthenticated which would 403 the webhook.
    permission_classes = [AllowAny]

    def post(self, request):
        entity_type = request.data.get('entity_type')
        action = request.data.get('action')
        data = request.data.get('data')

        if not all([entity_type, action, data]):
            logger.warning("Webhook request missing required fields")
            return Response(
                {'success': False, 'error': 'Missing required fields'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if entity_type not in KNOWN_ENTITY_TYPES:
            # Acknowledge so HRM does not retry an event we intentionally ignore.
            logger.info("Ignoring unsupported webhook entity type: %s", entity_type)
            return Response(
                {'success': True, 'ignored': True, 'entity_type': entity_type},
                status=status.HTTP_202_ACCEPTED,
            )

        payload = {'entity_type': entity_type, 'action': action, 'data': data}
        try:
            process_webhook_event.delay(payload)
        except Exception as e:
            # Broker unreachable — tell HRM to retry rather than drop the event.
            logger.error("Failed to enqueue webhook event: %s", e, exc_info=True)
            return Response(
                {'success': False, 'error': 'Could not queue event'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response(
            {'success': True, 'queued': True, 'message': f'{entity_type} {action} accepted'},
            status=status.HTTP_202_ACCEPTED,
        )
