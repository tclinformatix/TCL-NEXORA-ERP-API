
from audit.mixins import AuditLogMixin
from django.contrib.contenttypes.models import ContentType
from snapshot.serializers import CompanyModelSnapshotSerializer
from accounting.models import CompanyAccountingConfig
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import LocationModelSnapshot,CompanyModelSnapShot
from project_management.models import Project
from cost_center.models import CostCenter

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

    def get_instances_by_content_type(self, coa_entity_content_type_id):
        try:
            ct = ContentType.objects.get(id=coa_entity_content_type_id)
            model_class = ct.model_class()

            model_fields_map = {
                'locationmodelsnapshot': ['id', 'location_name'],
                'companymodelsnapshot': ['id', 'company_name'],
                'project': ['id', 'name'],
                'costcenter': ['id', 'name'],
            }
            fields_to_fetch = model_fields_map.get(ct.model, ['id'])

            # Build queryset FIRST
            if ct.model == 'companymodelsnapshot':
                _, allowed = self.user_access_service_utils.get_user_company()
                allowed_ids = [c.id for c in allowed]
                queryset = model_class.objects.filter(id__in=allowed_ids)

            elif ct.model == 'locationmodelsnapshot':
                _, allowed = self.user_access_service_utils.get_user_location()
                allowed_ids = [l.id for l in allowed]
                queryset = model_class.objects.filter(id__in=allowed_ids)

            else:
                queryset = model_class.objects.all()

            return list(queryset.values(*fields_to_fetch))

        except ContentType.DoesNotExist:
            return []
        
    def utils(self):
        try:
            information = {}

            coa_entity_type_request = self.request.query_params.get('coa_entity_type',None) # Project/ Sister Concern/ Location
            coa_entity_content_type_request_id = self.request.query_params.get('coa_entity_content_type_id',None) # Entity specific like if company then TCL company instance
            
            coa_entity_type = [label for key, label in CompanyAccountingConfig.COA_ENTITY_TYPE_CHOICES]
            information['coa_entity_type'] = coa_entity_type

            if coa_entity_type_request:
                contents = self.get_contents_by_coa_type(coa_entity_type_request)
                information['coa_entity_content_type'] = contents
            
            if coa_entity_content_type_request_id:
                instances = self.get_instances_by_content_type(coa_entity_content_type_request_id)
                information['coa_entity_instances'] = instances

            
            return information
            
        except Exception as e:
            logger.error(f"Error getting Utility Informations from COA Entity Utils: {str(e)}",exc_info=True)
            raise