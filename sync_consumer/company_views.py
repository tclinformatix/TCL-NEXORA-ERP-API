"""
Service-authenticated read endpoint HRM calls to resolve its own numeric
company id to ERP's CompanyModelSnapShot uuid — e.g. so HRM can display both
ids together without ERP needing to know anything about HRM's internal pk.
"""

import logging

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status as STATUS
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from snapshot.models import CompanyModelSnapShot

from .authentication import ServiceAuthentication
from sync_consumer.authentication import IsVerifiedService

logger = logging.getLogger(__name__)


@method_decorator(csrf_exempt, name='dispatch')
class CompanyLookupView(APIView):
    """
    GET ?reference_id=<hrm company id>

    Returns the ERP CompanyModelSnapShot for that HRM company, if one has
    been synced yet.
    """
    authentication_classes = [ServiceAuthentication]
    # HMAC service auth (above) is the security control; there is no end-user.
    permission_classes = [IsVerifiedService]

    def get(self, request):
        reference_id = request.query_params.get('reference_id')
        if not reference_id:
            return Response(
                {'success': False, 'error': "'reference_id' query param is required."},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        company = CompanyModelSnapShot.objects.filter(
            reference_id=str(reference_id), reference_source='hrm'
        ).first()

        if not company:
            return Response(
                {'success': False, 'error': f"No company snapshot found for reference_id={reference_id}."},
                status=STATUS.HTTP_404_NOT_FOUND,
            )

        return Response({
            'success': True,
            'data': {
                'uuid': str(company.id),
                'reference_id': company.reference_id,
                'company_name': company.company_name,
            },
        }, status=STATUS.HTTP_200_OK)
