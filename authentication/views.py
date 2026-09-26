from django.shortcuts import render

from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from rest_framework import status, views, permissions
from rest_framework import viewsets
from rest_framework.decorators import action
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt

from sync_consumer.authentication import IsVerifiedService, ServiceAuthentication
from .session_context import revoke_sid

from .decorators import (
    require_auth, 
    require_permission, 
    require_staff, 
    require_superuser,
    require_group
)
# Health check (no auth required)
# @api_view(['GET'])
# def health_check(request):
#     """Health check endpoint"""
#     return Response({
#         'status': 'healthy',
#         'service': 'erp-service'
#     })

class ServiceHealthCheck(viewsets.ViewSet):
    permission_classes=[AllowAny]
    
    @action(detail=False,methods=['GET'])
    def health(self,request):
        return Response(status=status.HTTP_200_OK)

@api_view(['GET'])
@require_auth
def user_profile(request, *args, **kwargs):
    """Get current user profile"""
    return Response({
        'user_id': request.user.id,
        'username': request.user.username,
        'employee_id': request.user.employee_id,
        'is_admin': request.user.is_admin,
        'is_blocked': request.user.is_blocked,
        'is_verified': request.user.is_verified,
        'is_staff': request.user.is_staff,
        'is_active': request.user.is_active,
        'is_superuser': request.user.is_superuser,
        'permissions': request.user.permissions,
        'groups': request.user.groups
    })

@method_decorator(csrf_exempt, name='dispatch')
class SessionRevokedView(views.APIView):
    """
    POST /api/auth/session-revoked/  body: {"sid": "..."}  (HMAC-signed by HRM)

    HRM calls this when a login ends (logout, password change). Token
    validations cached for that login are refused from now on, and permission
    and access answers cached under its sid become unreachable.
    """
    authentication_classes = [ServiceAuthentication]
    permission_classes = [IsVerifiedService]

    def post(self, request):
        sid = (request.data.get('sid') or '').strip()
        if not sid or len(sid) > 64:
            return Response({'error': 'sid is required'}, status=status.HTTP_400_BAD_REQUEST)
        revoke_sid(sid)
        return Response({'revoked': True}, status=status.HTTP_200_OK)
