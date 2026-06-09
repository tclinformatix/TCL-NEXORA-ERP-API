
from audit.mixins import AuditLogMixin
from django.contrib.contenttypes.models import ContentType
from snapshot.serializers import CompanyModelSnapshotSerializer
from accounting.models import CompanyAccountingConfig
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import LocationModelSnapshot,CompanyModelSnapShot
from project_management.models import Project
from cost_center.models import CostCenter
from django.db.models import F

import logging
logger = logging.getLogger(__name__)

class COAEntityUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def get_contents_by_coa_type(self,coa_entity_type):
        contents = []


        entity_model_map = {
            'Location/Branch': LocationModelSnapshot,
            'Sister Concern': CompanyModelSnapShot,
            'Project': Project,
            'Cost Center':CostCenter
        }

        model_class = entity_model_map.get(coa_entity_type)
        if model_class:
            ct = ContentType.objects.get_for_model(model_class)
            contents.append({
                'id': ct.id,
                'model_name': ct.model 
            })

        return contents
    
    def get_contents(self, coa_entity_type):
        return self.get_contents_by_coa_type(coa_entity_type)

    def get_instances_by_coa_type(self, coa_entity_type):
        try:
            if coa_entity_type == 'Sister Concern':
                _, allowed = self.user_access_service_utils.get_user_company()
                return list(CompanyModelSnapShot.objects.filter(id__in=[c.id for c in allowed])
                            .annotate(coa_entity_id=F('id'), coa_entity_name=F('company_name'))
                            .values('coa_entity_id', 'coa_entity_name'))

            elif coa_entity_type == 'Location/Branch':
                _, allowed = self.user_access_service_utils.get_user_location()
                return list(LocationModelSnapshot.objects.filter(id__in=[l.id for l in allowed])
                            .annotate(coa_entity_id=F('id'), coa_entity_name=F('location_name'))
                            .values('coa_entity_id', 'coa_entity_name'))

            elif coa_entity_type == 'Project':
                return list(Project.objects.all()
                            .annotate(coa_entity_id=F('project_code'), coa_entity_name=F('project_name'))
                            .values('coa_entity_id', 'coa_entity_name'))

            elif coa_entity_type == 'Cost Center':
                return list(CostCenter.objects.all()
                            .annotate(coa_entity_id=F('id'), coa_entity_name=F('cost_center_name'))
                            .values('coa_entity_id', 'coa_entity_name'))

            return []
        except Exception as e:
            logger.error(f"Error getting instances by COA type: {str(e)}", exc_info=True)
            raise
        
    def utils(self):
        try:
            information = {}

            coa_entity_type_request = self.request.query_params.get('coa_entity_type',None) # Project/ Sister Concern/ Location
            
            coa_entity_type = [label for key, label in CompanyAccountingConfig.COA_ENTITY_TYPE_CHOICES]
            information['coa_entity_type'] = coa_entity_type

            if coa_entity_type_request:
                instances = self.get_instances_by_coa_type(coa_entity_type_request)
                information['coa_entity_instances'] = instances
            
            return information
            
        except Exception as e:
            logger.error(f"Error getting Utility Informations from COA Entity Utils: {str(e)}",exc_info=True)
            raise