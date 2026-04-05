import json
import uuid
from typing import Dict,Optional,Any
from pathlib import Path

class BankingMigrationMapper:
    def __init__(self,mapping_file_path:str='data_migrator/mappings/bank_mappings.json'):
        
        """
        Initialize the mapper with a JSON file path.
        
        Args:
            mapping_file: Path to JSON file storing mappings
        """
        
        self.mapping_file_path=Path(mapping_file_path)
        # Banking entity mappings (what we're migrating)

        # Set mappings for bank migrations
        self.mappings:Dict[str,Dict[str,str]]={
            'banks':{},
            'bank_accounts':{}
        }
        
        # External mappings (already migrated, loaded separately)
        self.coa_mappings: Dict[str, str] = {}  # old AccCode → new code
        self.project_mappings: Dict[str, str] = {}  # old_project_id → new_uuid
        self.cost_center_mappings: Dict[str, str] = {}  # old_cost_center_id → new_uuid
        self.supplier_mappings: Dict[str, str] = {}  # old_supplier_id → new_uuid
        self.journal_mappings: Dict[str, str] = {}  # old_journal_id → new_uuid
        
    def _load_mappings(self):
        """Load existing mappings from JSON file if it exists"""
        if self.mapping_file_path.exists():
            try:
                with open(self.mapping_file_path,'r')as f:
                    loaded_data=json.load(f)
                    for key in self.mappings.keys():
                        if key in loaded_data:
                            self.mappings[key]=loaded_data[key]
                print(f"✅ Loaded existing mappings from {self.mapping_file_path._str}")
                self._print_mapping_stats()
            except Exception as e:
                print(f"⚠️  Error loading mappings: {e}. Starting with empty mappings.")
        else:
            print(f"ℹ️  No existing mapping file found. Creating new mapping file.")
    
    def  load_external_mappings(self, 
                               coa_file: str = None,
                               project_file: str = None,
                               cost_center_file: str = None,
                               supplier_file: str = None,
                               journal_file: str = None) -> None:
        """
        Load external mappings from already-migrated entities.
        
        Args:
            coa_file: Path to COA mapping file
            project_file: Path to project mapping file
            cost_center_file: Path to cost center mapping file
            supplier_file: Path to supplier mapping file
            journal_file: Path to journal mapping file
        """
        print("\n📂 Loading external mappings...")
        # Load COA mappings (old_id → new_code)
        if coa_file and Path(coa_file).exists():
            try:
                with open(coa_file, 'r') as f:
                    self.coa_mappings = json.load(f)
                print(f"  ✅ COA mappings: {len(self.coa_mappings)} records")
            except Exception as e:
                print(f"  ⚠️  Error loading COA mappings: {e}")
        
        # Load Project mappings
        if project_file and Path(project_file).exists():
            try:
                with open(project_file, 'r') as f:
                    data = json.load(f)
                    # Projects are at the root level with old_id → new_uuid
                    if 'projects' in data:
                        self.project_mappings = data['projects']
                    else:
                        # Check if it's a flat mapping
                        self.project_mappings = {k: v for k, v in data.items() 
                                                  if not isinstance(v, dict)}
                print(f"  ✅ Project mappings: {len(self.project_mappings)} records")
            except Exception as e:
                print(f"  ⚠️  Error loading project mappings: {e}")
        
        # Load Cost Center mappings
        if cost_center_file and Path(cost_center_file).exists():
            try:
                with open(cost_center_file, 'r') as f:
                    data = json.load(f)
                    if 'cost_center' in data:
                        self.cost_center_mappings = data['cost_center']
                    else:
                        self.cost_center_mappings = data
                print(f"  ✅ Cost Center mappings: {len(self.cost_center_mappings)} records")
            except Exception as e:
                print(f"  ⚠️  Error loading cost center mappings: {e}")
        
        # Load Supplier mappings
        if supplier_file and Path(supplier_file).exists():
            try:
                with open(supplier_file, 'r') as f:
                    data = json.load(f)
                    if 'suppliers' in data:
                        self.supplier_mappings = data['suppliers']
                    else:
                        self.supplier_mappings = data
                print(f"  ✅ Supplier mappings: {len(self.supplier_mappings)} records")
            except Exception as e:
                print(f"  ⚠️  Error loading supplier mappings: {e}")
        
        # Load Journal mappings
        if journal_file and Path(journal_file).exists():
            try:
                with open(journal_file, 'r') as f:
                    data = json.load(f)
                    if 'journals' in data:
                        self.journal_mappings = data['journals']
                    else:
                        self.journal_mappings = data
                print(f"  ✅ Journal mappings: {len(self.journal_mappings)} records")
            except Exception as e:
                print(f"  ⚠️  Error loading journal mappings: {e}")
        
        print()
    
    
    def add_mapping(self, entity_type: str, old_id: Any, new_uuid: uuid.UUID) -> None:
        """
        Add a mapping between old ID and new UUID.
        
        Args:
            entity_type: Type of entity (banks, bank_accounts, etc.)
            old_id: ID from old database (will be converted to string)
            new_uuid: UUID from new database
        """
        if entity_type not in self.mappings:
            raise ValueError(f"Invalid entity type: {entity_type}. "
                           f"Valid types: {list(self.mappings.keys())}")
        
        old_id_str = str(old_id)
        self.mappings[entity_type][old_id_str] = str(new_uuid)
        
    def get_new_uuid(self, entity_type: str, old_id: Any) -> Optional[uuid.UUID]:
        """
        Get new UUID for a given old ID.
        
        Args:
            entity_type: Type of entity
            old_id: ID from old database
            
        Returns:
            UUID if mapping exists, None otherwise
        """
        if entity_type not in self.mappings:
            return None
        
        old_id_str = str(old_id)
        uuid_str = self.mappings[entity_type].get(old_id_str)
        
        return uuid.UUID(uuid_str) if uuid_str else None

    def has_mapping(self, entity_type: str, old_id: Any) -> bool:
        """
        Check if a mapping exists for the given old ID.
        
        Args:
            entity_type: Type of entity
            old_id: ID from old database
            
        Returns:
            True if mapping exists, False otherwise
        """
        return self.get_new_uuid(entity_type, old_id) is not None
        
    def _save_mappings(self) -> None:
        """Persist current mappings to JSON file"""
        try:
            with open(self.mapping_file_path, 'w') as f:
                json.dump(self.mappings, f, indent=2)
            print(f"💾 Mappings saved to {self.mapping_file_path}")
        except Exception as e:
            print(f"❌ Error saving mappings: {e}")
        
    def _print_mapping_stats(self) -> None:
        """Print statistics about current mappings"""
        print("\n📊 Current Banking Mapping Statistics:")
        for entity_type, mapping_dict in self.mappings.items():
            print(f"  • {entity_type}: {len(mapping_dict)} records")
        print()
    
    # ==========================================================================
    # External Mapping Lookups
    # ==========================================================================
    
    def get_new_account_code(self, old_acc_code: Any) -> Optional[str]:
        """Get new account code for old AccCode from HeadGL"""
        old_code_str = str(old_acc_code)
        return self.coa_mappings.get(old_code_str)
    
    def get_project_uuid(self, old_project_id: Any) -> Optional[uuid.UUID]:
        """Get new project UUID for old project ID"""
        old_id_str = str(old_project_id)
        uuid_str = self.project_mappings.get(old_id_str)
        return uuid.UUID(uuid_str) if uuid_str else None
    
    def get_cost_center_uuid(self, old_cost_center_id: Any) -> Optional[uuid.UUID]:
        """Get new cost center UUID for old cost center ID"""
        old_id_str = str(old_cost_center_id)
        uuid_str = self.cost_center_mappings.get(old_id_str)
        return uuid.UUID(uuid_str) if uuid_str else None
    
    def get_supplier_uuid(self, old_supplier_id: Any) -> Optional[uuid.UUID]:
        """Get new supplier UUID for old supplier ID"""
        old_id_str = str(old_supplier_id)
        uuid_str = self.supplier_mappings.get(old_id_str)
        return uuid.UUID(uuid_str) if uuid_str else None
    
    def get_journal_uuid(self, old_journal_id: Any) -> Optional[uuid.UUID]:
        """Get new journal UUID for old journal ID"""
        old_id_str = str(old_journal_id)
        uuid_str = self.journal_mappings.get(old_id_str)
        return uuid.UUID(uuid_str) if uuid_str else None
       
    
    # ==========================================================================
    # Utility Methods
    # ==========================================================================
    
    def save(self) -> None:
        """Public method to save mappings"""
        self._save_mappings()
    
    def get_all_mappings(self, entity_type: str) -> Dict[str, str]:
        """
        Get all mappings for a specific entity type.
        
        Args:
            entity_type: Type of entity
            
        Returns:
            Dictionary of old_id -> new_uuid mappings
        """
        return self.mappings.get(entity_type, {})
    
    def clear_mappings(self, entity_type: Optional[str] = None) -> None:
        """
        Clear mappings for a specific entity type or all mappings.
        
        Args:
            entity_type: Type of entity to clear, or None to clear all
        """
        if entity_type:
            if entity_type in self.mappings:
                self.mappings[entity_type] = {}
                print(f"🗑️  Cleared mappings for {entity_type}")
        else:
            for key in self.mappings.keys():
                self.mappings[key] = {}
            print("🗑️  Cleared all banking mappings")
        
        self._save_mappings()
    
    def get_statistics(self) -> Dict[str, int]:
        """
        Get statistics about current mappings.
        
        Returns:
            Dictionary with counts per entity type
        """
        return {entity_type: len(mapping_dict) 
                for entity_type, mapping_dict in self.mappings.items()}
    
    def get_external_statistics(self) -> Dict[str, int]:
        """
        Get statistics about loaded external mappings.
        
        Returns:
            Dictionary with counts per external entity type
        """
        return {
            'coa': len(self.coa_mappings),
            'projects': len(self.project_mappings),
            'cost_centers': len(self.cost_center_mappings),
            'suppliers': len(self.supplier_mappings),
            'journals': len(self.journal_mappings),
        }

if __name__ == '__main__':
    # Test the mapper
    mapper = BankingMigrationMapper('test_banking_mappings.json')
    
    # Add some test mappings
    test_uuid = uuid.uuid4()
    mapper.add_mapping('banks', 1, test_uuid)
    mapper.add_mapping('bank_accounts', 1, test_uuid)
    
    # Test retrieval
    print(f"\nTest retrieval for Bank ID 1: {mapper.get_new_uuid('banks', 1)}")
    print(f"Has mapping for Bank ID 1: {mapper.has_mapping('banks', 1)}")
    
    # Save and show stats
    mapper.save()
    print("\nStatistics:", mapper.get_statistics())