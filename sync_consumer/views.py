import logging

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import AllowAny
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt

from .authentication import ServiceAuthentication
from sync_consumer.authentication import IsVerifiedService
from .tasks import process_webhook_batch, process_webhook_event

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
    permission_classes = [IsVerifiedService]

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


#: Upper bound on events per batch, so one request stays a small Celery message.
MAX_BATCH_EVENTS = 500


@method_decorator(csrf_exempt, name='dispatch')
class WebhookBatchReceiverView(APIView):
    """
    Receive many HRM webhook events in one signed request.

    HRM used to POST each change on its own: a bulk attendance recompute meant
    thousands of requests a minute, each paying ERP's auth, a Celery hop and a DB
    connection. Validation and acknowledgement match ``WebhookReceiverView`` —
    ``202`` once queued, ``5xx`` if not, so HRM's outbox retries the whole batch.
    """
    authentication_classes = [ServiceAuthentication]
    permission_classes = [IsVerifiedService]

    def post(self, request):
        events = request.data.get('events')
        if not isinstance(events, list) or not events:
            return Response(
                {'success': False, 'error': "'events' must be a non-empty list"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(events) > MAX_BATCH_EVENTS:
            return Response(
                {'success': False, 'error': f'At most {MAX_BATCH_EVENTS} events per batch'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        accepted, ignored = [], 0
        for event in events:
            if not isinstance(event, dict):
                return Response(
                    {'success': False, 'error': 'Every event must be an object'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            entity_type, action, data = event.get('entity_type'), event.get('action'), event.get('data')
            if not all([entity_type, action, data]):
                return Response(
                    {'success': False, 'error': 'Missing required fields in an event'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if entity_type not in KNOWN_ENTITY_TYPES:
                ignored += 1
                continue
            accepted.append({'entity_type': entity_type, 'action': action, 'data': data})

        if accepted:
            try:
                process_webhook_batch.delay(accepted)
            except Exception as e:
                logger.error("Failed to enqueue webhook batch: %s", e, exc_info=True)
                return Response(
                    {'success': False, 'error': 'Could not queue events'},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

        return Response(
            {'success': True, 'queued': len(accepted), 'ignored': ignored},
            status=status.HTTP_202_ACCEPTED,
        )
