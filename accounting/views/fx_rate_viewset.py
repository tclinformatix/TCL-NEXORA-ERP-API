from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError

from ..utils.fx_rate_funcs import FxRateUtils
from ..utils.utils import AccountingUtils
from authentication.permissions import (
    IsAuthenticated
)
import logging

logger=logging.getLogger(__name__)

class FxRateViewset(viewsets.ViewSet):
        
    @property
    def fx_rate_funcs(self):
        return FxRateUtils(self.request)
    @property
    def accounting_utils(self):
        return AccountingUtils(self.request)
    
    @action(detail=False,methods=['POST'],url_path='create-fxrate',permission_classes=[IsAuthenticated])
    def create_fxrate(self,request):
        try:
            created_fxRate=self.fx_rate_funcs.create_fxrate()
            return Response(created_fxRate,status=status.HTTP_201_CREATED)
        except ValidationError as e:
            logger.warning(f"Validation error in create FxRate: {str(e)}")
            return Response(
                {"error": "Validation failed", "details": e.detail},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            logger.error(f"Integrity error in create FxRate: {str(e)}", exc_info=True)
            return Response(
                {"error": "Currency already exists or database constraint violated"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            logger.error(f"Database error in create FxRate: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while creating currency"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error while creating FxRate: {str(e)}",exc_info=True)
            return Response(
                {'error':"An unexpected error occured"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        