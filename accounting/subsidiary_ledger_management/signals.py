"""
Signals for auto-creating SubsidiaryEntity when operational entities are created.

This module provides Django signals that automatically create a corresponding
SubsidiaryEntity record when Supplier, Customer, Employee, Project, or Equipment
objects are created.

USAGE:
------
Import this module in your app's ready() method in apps.py:

    class YourAppConfig(AppConfig):
        name = 'your_app'
        
        def ready(self):
            import accounting.subsidiary_ledger_management.signals  # noqa

Or import directly in your models.py at the bottom of the file.
"""

import logging
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from django.contrib.contenttypes.models import ContentType

from accounting.subsidiary_ledger_management.models import SubsidiaryEntity, SubsidiaryEntityType

logger = logging.getLogger(__name__)

def get_entity_type_for_model(model_name: str) -> str | None:
    """
    Map model name to SubsidiaryEntityType.
    Add your model mappings here.
    """
    # Map model names (lowercase) to entity types
    # Adjust these mappings based on your actual model names
    MODEL_TO_ENTITY_TYPE = {
        'supplier': SubsidiaryEntityType.SUPPLIER,
        # The `Supplier` model was renamed in place to `Vendor` (its
        # `__name__` is now 'Vendor'); it maps to the same SUPPLIER entity
        # type so GL/journal subledger resolution is unchanged. 'supplier' is
        # kept above for safety against any historically-named senders.
        'vendor': SubsidiaryEntityType.SUPPLIER,
        'customer': SubsidiaryEntityType.CUSTOMER,
        'employee': SubsidiaryEntityType.EMPLOYEE,
        # HRM employees live in ERP as `snapshot.EmployeeModelSnapshot`, which is
        # what `auto_register_signals()` actually connects. Without this key the
        # lookup below missed, the post_save handler returned at its
        # `if not entity_type` guard, and no EMPLOYEE SubsidiaryEntity was ever
        # created. 'employee' is kept above for any directly-named sender.
        'employeemodelsnapshot': SubsidiaryEntityType.EMPLOYEE,
        'project': SubsidiaryEntityType.PROJECT,
        'equipment': SubsidiaryEntityType.EQUIPMENT,
    }
    return MODEL_TO_ENTITY_TYPE.get(model_name.lower())

def get_entity_display_info(instance) -> tuple[str, str]:
    """
    Extract code and display_name from operational entity instance.
    Customize this based on your model field names.
    """
    code = ''
    display_name = ''
    
    # Try common field names for code
    for field in ['code', 'vendor_code', 'supplier_code', 'customer_code', 'employee_id',
                  'project_code', 'equipment_code', 'entity_code']:
        if hasattr(instance, field):
            code = getattr(instance, field, '') or ''
            if code:
                break
    
    # Try common field names for display name
    for field in ['name', 'display_name', 'vendor_name', 'supplier_name', 'customer_name',
                  'employee_full_name', 'project_name', 'equipment_name',
                  'full_name', 'title']:
        if hasattr(instance, field):
            display_name = getattr(instance, field, '') or ''
            if display_name:
                break
    
    return str(code), str(display_name)

def get_company_from_instance(instance):
    """
    Get the company from an operational entity instance.
    Handles:
    - Direct ForeignKey (e.g., Supplier.company)
    - Nested ForeignKey (e.g., Project.project_type.company)
    - Reference ID lookup (e.g., EmployeeModelSnapshot.company_reference_id)
    """
    from snapshot.models import CompanyModelSnapShot
    
    # 1. Try direct ForeignKey field
    company = getattr(instance, 'company', None)
    if company and isinstance(company, CompanyModelSnapShot):
        return company
    
    # 2. Try nested ForeignKey paths
    nested_paths = [
        ('project_type', 'company'),
        ('department', 'company'),
        ('location', 'company'),
    ]
    for path in nested_paths:
        try:
            obj = instance
            for attr in path:
                obj = getattr(obj, attr, None)
                if obj is None:
                    break
            if obj and isinstance(obj, CompanyModelSnapShot):
                return obj
        except AttributeError:
            continue
    
    # 3. Try reference ID lookup (for snapshot models like EmployeeModelSnapshot)
    company_ref_id = getattr(instance, 'company_reference_id', None)
    if company_ref_id:
        try:
            # The snapshot model holds the HRM company id in `reference_id`;
            # filtering on `company_reference_id` raised FieldError, which the
            # bare except below swallowed, so this branch always returned None.
            company = CompanyModelSnapShot.objects.filter(
                reference_id=company_ref_id
            ).first()
            if company:
                return company
        except Exception:
            pass
    
    return None

def create_subsidiary_entity_for_instance(instance, entity_type: str):
    """
    Create a SubsidiaryEntity for the given operational entity instance.
    """
    try:
        company = get_company_from_instance(instance)
        if not company:
            logger.warning(
                f"Could not determine company for {instance.__class__.__name__} "
                f"with pk={instance.pk}. Skipping SubsidiaryEntity creation."
            )
            return None
        
        content_type = ContentType.objects.get_for_model(instance)
        object_id = str(instance.pk)
        
        # Check if entity already exists
        existing = SubsidiaryEntity.objects.filter(
            company=company,
            content_type=content_type,
            object_id=object_id
        ).first()
        
        if existing:
            logger.debug(
                f"SubsidiaryEntity already exists for {instance.__class__.__name__} "
                f"pk={instance.pk}"
            )
            return existing
        
        code, display_name = get_entity_display_info(instance)
        
        entity = SubsidiaryEntity.objects.create(
            company=company,
            entity_type=entity_type,
            content_type=content_type,
            object_id=object_id,
            code=code,
            display_name=display_name,
            is_active=True
        )
        
        logger.info(
            f"Created SubsidiaryEntity {entity.id} for {instance.__class__.__name__} "
            f"pk={instance.pk}"
        )
        return entity
        
    except Exception as e:
        logger.error(
            f"Failed to create SubsidiaryEntity for {instance.__class__.__name__} "
            f"pk={instance.pk}: {str(e)}"
        )
        return None

def update_subsidiary_entity_for_instance(instance):
    """
    Update the SubsidiaryEntity when the operational entity is updated.
    """
    try:
        content_type = ContentType.objects.get_for_model(instance)
        object_id = str(instance.pk)
        
        entity = SubsidiaryEntity.objects.filter(
            content_type=content_type,
            object_id=object_id
        ).first()
        
        if entity:
            code, display_name = get_entity_display_info(instance)
            
            # Only update if values changed
            if entity.code != code or entity.display_name != display_name:
                entity.code = code
                entity.display_name = display_name
                entity.save(update_fields=['code', 'display_name', 'updated_at'])
                
                logger.info(
                    f"Updated SubsidiaryEntity {entity.id} for {instance.__class__.__name__} "
                    f"pk={instance.pk}"
                )
        
    except Exception as e:
        logger.error(
            f"Failed to update SubsidiaryEntity for {instance.__class__.__name__} "
            f"pk={instance.pk}: {str(e)}"
        )

def subsidiary_entity_post_save_handler(sender, instance, created, **kwargs):
    """
    Generic post_save handler for operational entities.
    """
    model_name = sender.__name__
    entity_type = get_entity_type_for_model(model_name)
    
    if not entity_type:
        return
    
    if created:
        create_subsidiary_entity_for_instance(instance, entity_type)
    else:
        update_subsidiary_entity_for_instance(instance)
        

def subsidiary_entity_post_delete_handler(sender, instance, **kwargs):
    """
    Generic post_delete handler - deactivate the SubsidiaryEntity.
    We don't delete the SubsidiaryEntity because it may be referenced in journal lines.
    """
    try:
        content_type = ContentType.objects.get_for_model(instance)
        object_id = str(instance.pk)
        
        # Deactivate instead of delete
        SubsidiaryEntity.objects.filter(
            content_type=content_type,
            object_id=object_id
        ).update(is_active=False)
        
        logger.info(
            f"Deactivated SubsidiaryEntity for deleted {instance.__class__.__name__} "
            f"pk={instance.pk}"
        )
        
    except Exception as e:
        logger.error(
            f"Failed to deactivate SubsidiaryEntity for {instance.__class__.__name__} "
            f"pk={instance.pk}: {str(e)}"
        )

def register_subsidiary_entity_signals(model_class):
    """
    Register signals for a specific model class.
    
    Usage:
        from accounting.subsidiary_ledger_management.signals import register_subsidiary_entity_signals
        from myapp.models import Supplier, Customer
        
        register_subsidiary_entity_signals(Supplier)
        register_subsidiary_entity_signals(Customer)
    """
    post_save.connect(
        subsidiary_entity_post_save_handler,
        sender=model_class,
        dispatch_uid=f"subsidiary_entity_post_save_{model_class.__name__}"
    )
    post_delete.connect(
        subsidiary_entity_post_delete_handler,
        sender=model_class,
        dispatch_uid=f"subsidiary_entity_post_delete_{model_class.__name__}"
    )
    logger.info(f"Registered SubsidiaryEntity signals for {model_class.__name__}")

def unregister_subsidiary_entity_signals(model_class):
    """
    Unregister signals for a specific model class.
    """
    post_save.disconnect(
        subsidiary_entity_post_save_handler,
        sender=model_class,
        dispatch_uid=f"subsidiary_entity_post_save_{model_class.__name__}"
    )
    post_delete.disconnect(
        subsidiary_entity_post_delete_handler,
        sender=model_class,
        dispatch_uid=f"subsidiary_entity_post_delete_{model_class.__name__}"
    )
    logger.info(f"Unregistered SubsidiaryEntity signals for {model_class.__name__}")

def auto_register_signals():
    """
     Auto-register signals for known operational entity models.
     Call this in your app's ready() method.
    """
    try:
        # `Vendor` is the renamed `Supplier` model (its __name__ is 'Vendor',
        # which `get_entity_type_for_model` maps to SUPPLIER).
        from supplier_management.models import Vendor
        register_subsidiary_entity_signals(Vendor)
    except ImportError:
        pass
    try:
        from snapshot.models import EmployeeModelSnapshot
        register_subsidiary_entity_signals(EmployeeModelSnapshot)
    except ImportError:
        pass
    try:
        from customer_management.models import Customer
        register_subsidiary_entity_signals(Customer)
    except ImportError:
        pass
    
