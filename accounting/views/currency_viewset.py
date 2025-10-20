from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.base_viewset import BaseViewSet
from authentication.permissions import (
    IsAuthenticated,AllowAny
)

from ..models import Currency
from ..serializers import CurrencySerializer
from authentication.user_handler import UserHandler
from django.db.models import Sum, Count, Q
import logging

logger = logging.getLogger(__name__)


class CurrencyViewSet(BaseViewSet):
    
        
    queryset = Currency.objects.all().select_related('company')
    serializer_class = CurrencySerializer
    permission_classes = [IsAuthenticated]
    
    # Company field for multi-tenancy filtering
    company_field = 'company'

    
    def get_serializer_class(self):
        """
        Use different serializers for different actions
        """
        if self.action == 'summary':
            return CurrencySerializer
        return super().get_serializer_class()
    
    def list(self, request, *args, **kwargs):
        
        queryset = self.filter_queryset(self.get_queryset())
        serializer=self.get_serializer(queryset, many=True)
        return Response(serializer.data)
    
        