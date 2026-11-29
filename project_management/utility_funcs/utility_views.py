from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
import logging
from ..project_type.utils import ProjectTypeUtils
from ..project.utils import ProjectUtils
from ..boq_management.boq_header.utils import BOQHeaderUtils
from ..boq_management.boq_header_lineitem.utils import BOQHeaderLineItemsUtils
from ..budgeting_and_estimation.boq_budgeting_header.utils import BOQBudgetingHeaderUtils
from ..budgeting_and_estimation.boq_budgeting_line.utils import BOQBudgetingLineUtils
from system_manager.error_flattener import flatten_error

logger=logging.getLogger(__name__)
class ProjectManagementUtilityViewset(viewsets.ViewSet):

    @property
    def project_type_utils(self):
        return ProjectTypeUtils(self.request)
    
    @property
    def project_utils(self):
        return ProjectUtils(self.request)

    @property
    def boq_header_utils(self):
        return BOQHeaderUtils(self.request)
    
    @property
    def boq_header_line_items_utils(self):
        return BOQHeaderLineItemsUtils(self.request)

    @property
    def boq_budgeting_header_utils(self):
        return BOQBudgetingHeaderUtils(self.request)
    
    @property
    def boq_budgeting_line_utils(self):
        return BOQBudgetingLineUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='project-type/utils',permission_classes=[IsAuthenticated])
    def get_project_type_utility_informations(self,request):
        try:
            informations=self.project_type_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching project type utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching project type utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
    
    @action(detail=False,methods=['GET'],url_path='project/utils',permission_classes=[IsAuthenticated])
    def get_project_utility_informations(self,request):
        try:
            informations=self.project_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching project utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching project utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
    
    @action(detail=False,methods=['GET'],url_path='project/employees',permission_classes=[IsAuthenticated])
    def search_project_employees(self,request):
        try:
            employees=self.project_utils.search_employees()
            return Response(data=employees,status=status.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error searching project employees: {message}",exc_info=True)
            return Response({'error':f"Error while searching project employees: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False,methods=['GET'],url_path='boq-header/utils',permission_classes=[IsAuthenticated])
    def get_boq_header_utility_informations(self,request):
        try:
            informations=self.boq_header_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching boq header utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching boq header utlity informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False,methods=['GET'],url_path='boq-header-line-items/utils',permission_classes=[IsAuthenticated])
    def get_boq_header_line_items_informations(self,request):
        try:
            informations=self.boq_header_line_items_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching boq header line item utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching boq header line item utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False,methods=['GET'],url_path='boq-budgeting-header/utils',permission_classes=[IsAuthenticated])
    def get_boq_budgeting_header_utility_informations(self,request):
        try:
            informations=self.boq_budgeting_header_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching boq budgeting header utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching boq budgeting header utlity informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False,methods=['GET'],url_path='boq-budgeting-line/utils',permission_classes=[IsAuthenticated])
    def get_boq_budgeting_line_utility_informations(self,request):
        try:
            informations=self.boq_budgeting_line_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching boq budgeting line utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching boq budgeting line utlity informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    