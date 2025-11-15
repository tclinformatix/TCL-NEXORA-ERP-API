from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from typing import Dict, List, Optional, Tuple
from ..models import CompanyAccountingConfig, Account
import logging

logger = logging.getLogger(__name__)

class COAContextService:
    """
    Service to handle COA context resolution, validation, and filtering.
    Provides centralized logic for Single vs Multiple COA operations.
    """
    
    def __init__(self, company):
        self.company = company
        self.config = self._get_accounting_config()
    
    def _get_accounting_config(self) -> CompanyAccountingConfig:
        """Get or create accounting configuration for company"""
        try:
            config = CompanyAccountingConfig.objects.get(
                company=self.company
            )
            return config
        except CompanyAccountingConfig.DoesNotExist:
            raise
        
    def is_multiple_coa_enabled(self) -> bool:
        """Check if company uses multiple COA setup"""
        return self.config.coa_type == 'MULTIPLE'
    
    def get_entity_model_for_type(self, entity_type: str):
        """
        Get the Django model class for a given entity type.
        
        Args:
            entity_type: One of LOCATION, SISTER_CONCERN, PROJECT, DEPARTMENT, COST_CENTER
            
        Returns:
            Model class or None
        """
        from snapshot.models import LocationModelSnapshot
        from cost_center.models import CostCenter
        
        entity_model_map = {
            'LOCATION': LocationModelSnapshot,
            'COST_CENTER': CostCenter,
        }
        
        return entity_model_map.get(entity_type)
    