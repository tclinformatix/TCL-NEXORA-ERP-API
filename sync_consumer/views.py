from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from .authentication import ServiceAuthentication
from .webhook_service import WebhookService
import logging

logger = logging.getLogger(__name__)


@method_decorator(csrf_exempt, name='dispatch')
class WebhookReceiverView(APIView):
    """
    Receive webhook notifications from HRM
    Uses service authentication compatible with HRM's auth system
    """
    authentication_classes = [ServiceAuthentication]
    
    def post(self, request):
        """
        Handle webhook POST request
        
        Expected payload:
        {
            "entity_type": "company"|"location"|"employee",
            "entity_id": "123",
            "action": "created"|"updated"|"deleted",
            "data": {...},
            "timestamp": "1234567890"
        }
        """
        try:
            entity_type = request.data.get('entity_type')
            action = request.data.get('action')
            data = request.data.get('data')
            
            if not all([entity_type, action, data]):
                logger.warning("Webhook request missing required fields")
                return Response({
                    'success': False,
                    'error': 'Missing required fields'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            webhook_service = WebhookService()
            
            # Route to appropriate handler
            if entity_type == 'company':
                if action in ['created', 'updated']:
                    webhook_service.handle_company_update(data)
                elif action == 'deleted':
                    webhook_service.handle_company_delete(data)
            
            elif entity_type == 'location':
                if action in ['created', 'updated']:
                    webhook_service.handle_location_update(data)
                elif action == 'deleted':
                    webhook_service.handle_location_delete(data)
            
            elif entity_type == 'employee':
                if action in ['created', 'updated']:
                    webhook_service.handle_employee_update(data)
                elif action == 'deleted':
                    webhook_service.handle_employee_delete(data)
            
            else:
                logger.warning(f"Unknown entity type in webhook: {entity_type}")
                return Response({
                    'success': False,
                    'error': f'Unknown entity type: {entity_type}'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            logger.info(f"Webhook processed successfully: {entity_type} {action}")
            return Response({
                'success': True,
                'message': f'{entity_type} {action} processed successfully'
            })
        
        except Exception as e:
            logger.error(f"Webhook processing error: {str(e)}", exc_info=True)
            return Response({
                'success': False,
                'error': 'Webhook processing failed'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)