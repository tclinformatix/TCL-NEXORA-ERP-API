from django.db import transaction
from django.utils import timezone
from snapshot.models import (
    CompanyModelSnapShot,
    LocationModelSnapshot,
    EmployeeModelSnapshot,
)
from audit.models import SyncAuditLog

class WebhookService:
    """
    Service to handle webhook notifications from HRM
    """
    
    def _create_audit_log(self, entity_type, entity_id):
        """Create audit log for webhook sync"""
        return SyncAuditLog.objects.create(
            sync_type='push',
            entity_type=entity_type,
            sync_status='failed',
            triggered_by='webhook',
            records_processed=1
        )
    
    def _complete_audit_log(self, audit_log, success, error_message=None):
        """Complete webhook audit log"""
        audit_log.completed_at = timezone.now()
        audit_log.duration_seconds = (
            audit_log.completed_at - audit_log.started_at
        ).total_seconds()
        
        if success:
            audit_log.sync_status = 'success'
            audit_log.records_updated = 1
        else:
            audit_log.sync_status = 'failed'
            audit_log.records_failed = 1
            audit_log.error_message = error_message
        
        audit_log.save()
    
    def handle_company_update(self, data):
        """Handle company update/create webhook"""
        audit_log = self._create_audit_log('company', data.get('id'))
        
        try:
            with transaction.atomic():
                reference_id = str(data['id'])
                is_active = data.get('status') == 'ACTIVE'
                
                snapshot_data = {
                    'company_name': data.get('name', ''),
                    'company_legal_name': data.get('legal_name', ''),
                    'company_short_name': data.get('short_name', ''),
                    'company_type': data.get('company_type', ''),
                    'company_status': data.get('status', ''),
                    'health': 'active' if is_active else 'inactive'
                }
                
                CompanyModelSnapShot.objects.update_or_create(
                    reference_id=reference_id,
                    reference_source='hrm',
                    defaults=snapshot_data
                )
                
                self._complete_audit_log(audit_log, True)
                return True
        
        except Exception as e:
            self._complete_audit_log(audit_log, False, str(e))
            raise
    
    def handle_company_delete(self, data):
        """Handle company delete webhook"""
        audit_log = self._create_audit_log('company', data.get('id'))
        
        try:
            with transaction.atomic():
                reference_id = str(data['id'])
                
                # Mark as inactive instead of deleting
                snapshot = CompanyModelSnapShot.objects.filter(
                    reference_id=reference_id,
                    reference_source='hrm'
                ).first()
                
                if snapshot:
                    snapshot.health = 'inactive'
                    snapshot.save()
                
                self._complete_audit_log(audit_log, True)
                return True
        
        except Exception as e:
            self._complete_audit_log(audit_log, False, str(e))
            raise
    
    def handle_location_update(self, data):
        """Handle location update/create webhook"""
        audit_log = self._create_audit_log('location', data.get('id'))
        
        try:
            with transaction.atomic():
                reference_id = str(data['id'])
                is_active = data.get('is_active', True)
                
                snapshot_data = {
                    'location_name': data.get('name', ''),
                    'location_type': data.get('location_type', ''),
                    'location_code': data.get('location_code', ''),
                    'city': data.get('city', ''),
                    'country': data.get('country', ''),
                    'company_reference_id': str(data.get('company_id', '')),
                    'company_name': data.get('company_name', ''),
                    'health': 'active' if is_active else 'inactive'
                }
                
                LocationModelSnapshot.objects.update_or_create(
                    reference_id=reference_id,
                    reference_source='hrm',
                    defaults=snapshot_data
                )
                
                self._complete_audit_log(audit_log, True)
                return True
        
        except Exception as e:
            self._complete_audit_log(audit_log, False, str(e))
            raise
    
    def handle_location_delete(self, data):
        """Handle location delete webhook"""
        audit_log = self._create_audit_log('location', data.get('id'))
        
        try:
            with transaction.atomic():
                reference_id = str(data['id'])
                
                snapshot = LocationModelSnapshot.objects.filter(
                    reference_id=reference_id,
                    reference_source='hrm'
                ).first()
                
                if snapshot:
                    snapshot.health = 'inactive'
                    snapshot.save()
                
                self._complete_audit_log(audit_log, True)
                return True
        
        except Exception as e:
            self._complete_audit_log(audit_log, False, str(e))
            raise
    
    def handle_employee_update(self, data):
        """Handle employee update/create webhook"""
        audit_log = self._create_audit_log('employee', data.get('employee_id'))
        
        try:
            with transaction.atomic():
                employee_id = data['employee_id']
                status = data.get('employee_status', 'Active')
                is_active = status == 'Active'
                
                # Parse joining date if exists
                joining_date = None
                if data.get('employee_joining_date'):
                    try:
                        from dateutil import parser
                        joining_date = parser.parse(data['employee_joining_date']).date()
                    except:
                        pass
                
                snapshot_data = {
                    'employee_full_name': data.get('employee_full_name', ''),
                    'employee_first_name': data.get('employee_first_name', ''),
                    'employee_last_name': data.get('employee_last_name', ''),
                    'employee_status': status,
                    'company_reference_id': str(data.get('company_id', '')) if data.get('company_id') else None,
                    'company_name': data.get('company_name', ''),
                    'appointment_location_id': str(data.get('appointment_location_id', '')) if data.get('appointment_location_id') else None,
                    'working_location_id': str(data.get('working_location_id', '')) if data.get('working_location_id') else None,
                    'employee_department_id':str(data.get('employee_department_id',None)),
                    'employee_department_name':str(data.get('employee_department_name',None)),
                    'employee_designation_id':str(data.get('employee_designation_id',None)),
                    'employee_designation_title':str(data.get('employee_designation_title',None)),
                    'employee_joining_date': joining_date,
                    'last_updated_at': timezone.now(),
                    'health': 'active' if is_active else 'inactive'
                }
                
                EmployeeModelSnapshot.objects.update_or_create(
                    employee_id=employee_id,
                    defaults=snapshot_data
                )
                
                self._complete_audit_log(audit_log, True)
                return True
        
        except Exception as e:
            self._complete_audit_log(audit_log, False, str(e))
            raise
    
    def handle_employee_delete(self, data):
        """Handle employee delete webhook"""
        audit_log = self._create_audit_log('employee', data.get('employee_id'))
        
        try:
            with transaction.atomic():
                employee_id = data['employee_id']
                
                snapshot = EmployeeModelSnapshot.objects.filter(
                    employee_id=employee_id
                ).first()
                
                if snapshot:
                    snapshot.health = 'inactive'
                    snapshot.employee_status = 'Terminated'
                    snapshot.last_updated_at = timezone.now()
                    snapshot.save()
                
                self._complete_audit_log(audit_log, True)
                return True
        
        except Exception as e:
            self._complete_audit_log(audit_log, False, str(e))
            raise