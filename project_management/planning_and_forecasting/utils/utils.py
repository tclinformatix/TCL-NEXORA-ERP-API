from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
logger = logging.getLogger(__name__)

class UtilsViewSet(viewsets.ViewSet):

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            self.user_companies = self.user_access_service_utils.get_user_company()[1]
            builder = MetadataBuilder(self.request)
            static = self.request.query_params.get("static","false")
            if static == "true":
                builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
            return Response(builder.build(),status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching common utils. {message}", exc_info=True)
            return Response({'error': f"Unexpected error fetching common utils. {message}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)