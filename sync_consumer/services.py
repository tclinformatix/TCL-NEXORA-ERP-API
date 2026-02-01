from datetime import datetime
from django.db import transaction
from django.utils import timezone
from snapshot.models import (
    CompanyModelSnapShot,
    LocationModelSnapshot,
    EmployeeModelSnapshot,
)
from audit.models import SyncAuditLog
from .utils import HRMServiceClient
from dateutil import parser


class SyncService:
    """
    Core service for syncing data from HRM to ERP
    """
    
    def __init__(self):
        self.client = HRMServiceClient()
    
    def _create_audit_log(self, sync_type, entity_type, triggered_by='manual'):
        """Create a new audit log entry"""
        return SyncAuditLog.objects.create(
            sync_type=sync_type,
            entity_type=entity_type,
            sync_status='failed',  # Default to failed, will update on success
            triggered_by=triggered_by
        )
    
    def _complete_audit_log(self, audit_log, status, stats, error_message=None, error_details=None):
        """Complete audit log with results"""
        audit_log.completed_at = timezone.now()
        audit_log.duration_seconds = (
            audit_log.completed_at - audit_log.started_at
        ).total_seconds()
        audit_log.sync_status = status
        audit_log.records_processed = stats.get('processed', 0)
        audit_log.records_created = stats.get('created', 0)
        audit_log.records_updated = stats.get('updated', 0)
        audit_log.records_failed = stats.get('failed', 0)
        audit_log.error_message = error_message
        audit_log.error_details = error_details
        audit_log.save()
    
    def sync_companies(self, triggered_by='manual'):
        """
        Sync all companies from HRM
        
        Returns:
            dict: Sync statistics
        """
        audit_log = self._create_audit_log('pull', 'company', triggered_by)
        stats = {'processed': 0, 'created': 0, 'updated': 0, 'failed': 0}
        errors = []
        
        try:
            # Fetch data from HRM
            response = self.client.get('sync_provider/companies/')
            if not response:
                raise Exception("Failed to fetch companies from HRM")
            
            data = response.json()
            companies = data.get('data', [])
            
            # Process each company
            for company_data in companies:
                stats['processed'] += 1
                
                try:
                    with transaction.atomic():
                        reference_id = str(company_data['id'])
                        is_active = company_data.get('status') == 'ACTIVE'
                        
                        # Prepare snapshot data
                        snapshot_data = {
                            'company_name': company_data.get('name', ''),
                            'company_legal_name': company_data.get('legal_name', ''),
                            'company_short_name': company_data.get('short_name', ''),
                            'company_type': company_data.get('company_type', ''),
                            'company_status': company_data.get('status', ''),
                            'address_line1': company_data.get('address_line1', ''),
                            'address_line2': company_data.get('address_line2', ''),
                            'city': company_data.get('city', ''),
                            'state_province': company_data.get('state_province', ''),
                            'postal_code': company_data.get('postal_code', ''),
                            'country': company_data.get('country', ''),
                            'health': 'active' if is_active else 'inactive'
                        }
                        
                        # Check if snapshot exists
                        snapshot, created = CompanyModelSnapShot.objects.update_or_create(
                            reference_id=reference_id,
                            reference_source='hrm',
                            defaults=snapshot_data
                        )
                        
                        if created:
                            stats['created'] += 1
                        else:
                            stats['updated'] += 1
                
                except Exception as e:
                    stats['failed'] += 1
                    error_detail = f"Company {company_data.get('id')}: {str(e)}"
                    errors.append(error_detail)
                    print(f"Failed to process {error_detail}")
            
            # Determine overall status
            if stats['failed'] == 0:
                status = 'success'
            elif stats['failed'] < stats['processed']:
                status = 'partial'
            else:
                status = 'failed'
            
            self._complete_audit_log(
                audit_log, 
                status, 
                stats,
                error_details={'errors': errors} if errors else None
            )
            return stats
        
        except Exception as e:
            self._complete_audit_log(
                audit_log, 
                'failed', 
                stats, 
                error_message=str(e),
                error_details={'errors': errors} if errors else None
            )
            raise
    
    def sync_locations(self, triggered_by='manual'):
        """
        Sync all locations from HRM
        
        Returns:
            dict: Sync statistics
        """
        audit_log = self._create_audit_log('pull', 'location', triggered_by)
        stats = {'processed': 0, 'created': 0, 'updated': 0, 'failed': 0}
        errors = []
        
        try:
            response = self.client.get('sync_provider/locations/')
            
            if not response:
                raise Exception("Failed to fetch locations from HRM")
            
            data = response.json()
            locations = data.get('data', [])
            
            for location_data in locations:
                stats['processed'] += 1
                
                try:
                    with transaction.atomic():
                        reference_id = str(location_data['id'])
                        is_active = location_data.get('is_active', True)
                        
                        snapshot_data = {
                            'location_name': location_data.get('name', ''),
                            'location_type': location_data.get('location_type', ''),
                            'location_code': location_data.get('location_code', ''),
                            'city': location_data.get('city', ''),
                            'country': location_data.get('country', ''),
                            'company_reference_id': str(location_data.get('company_id', '')),
                            'company_name': location_data.get('company_name', ''),
                            'health': 'active' if is_active else 'inactive'
                        }
                        
                        snapshot, created = LocationModelSnapshot.objects.update_or_create(
                            reference_id=reference_id,
                            reference_source='hrm',
                            defaults=snapshot_data
                        )
                        
                        if created:
                            stats['created'] += 1
                        else:
                            stats['updated'] += 1
                
                except Exception as e:
                    stats['failed'] += 1
                    error_detail = f"Location {location_data.get('id')}: {str(e)}"
                    errors.append(error_detail)
                    print(f"Failed to process {error_detail}")
            
            if stats['failed'] == 0:
                status = 'success'
            elif stats['failed'] < stats['processed']:
                status = 'partial'
            else:
                status = 'failed'
            
            self._complete_audit_log(
                audit_log, 
                status, 
                stats,
                error_details={'errors': errors} if errors else None
            )
            return stats
        
        except Exception as e:
            self._complete_audit_log(
                audit_log, 
                'failed', 
                stats, 
                error_message=str(e),
                error_details={'errors': errors} if errors else None
            )
            raise
    
    def sync_employees(self, triggered_by='manual'):
        """
        Sync all employees from HRM
        
        Returns:
            dict: Sync statistics
        """
        audit_log = self._create_audit_log('pull', 'employee', triggered_by)
        stats = {'processed': 0, 'created': 0, 'updated': 0, 'failed': 0}
        errors = []
        
        try:
            response = self.client.get('sync_provider/employees/')
            
            if not response:
                raise Exception("Failed to fetch employees from HRM")
            
            data = response.json()
            employees = data.get('data', [])
            
            for employee_data in employees:
                stats['processed'] += 1
                
                try:
                    with transaction.atomic():
                        employee_id = employee_data['employee_id']
                        full_name = employee_data.get('employee_full_name', '')
                        status = employee_data.get('employee_status', 'Active')
                        is_active = status == 'Active'
                        
                        # Parse joining date if exists
                        joining_date = None
                        if employee_data.get('employee_joining_date'):
                            try:
                                joining_date = parser.parse(employee_data['employee_joining_date']).date()
                            except:
                                pass
                        
                        snapshot_data = {
                            'employee_full_name': full_name,
                            'employee_first_name': employee_data.get('employee_first_name', ''),
                            'employee_last_name': employee_data.get('employee_last_name', ''),
                            'employee_status': status,
                            'company_reference_id': str(employee_data.get('company_id', '')) if employee_data.get('company_id') else None,
                            'company_name': employee_data.get('company_name', ''),
                            'appointment_location_id': str(employee_data.get('appointment_location_id', '')) if employee_data.get('appointment_location_id') else None,
                            'working_location_id': str(employee_data.get('working_location_id', '')) if employee_data.get('working_location_id') else None,
                            'employee_joining_date': joining_date,
                            'employee_department_id':str(employee_data.get('employee_department_id',None)),
                            'employee_department_name':str(employee_data.get('employee_department_name',None)),
                            'employee_designation_id':str(employee_data.get('employee_designation_id',None)),
                            'employee_designation_title':str(employee_data.get('employee_designation_title',None)),
                            'last_updated_at': timezone.now(),
                            'health': 'active' if is_active else 'inactive'
                        }
                        
                        snapshot, created = EmployeeModelSnapshot.objects.update_or_create(
                            employee_id=employee_id,
                            defaults=snapshot_data
                        )
                        
                        if created:
                            stats['created'] += 1
                        else:
                            stats['updated'] += 1
                
                except Exception as e:
                    stats['failed'] += 1
                    error_detail = f"Employee {employee_data.get('employee_id')}: {str(e)}"
                    errors.append(error_detail)
                    print(f"Failed to process {error_detail}")
            
            if stats['failed'] == 0:
                status = 'success'
            elif stats['failed'] < stats['processed']:
                status = 'partial'
            else:
                status = 'failed'
            
            self._complete_audit_log(
                audit_log, 
                status, 
                stats,
                error_details={'errors': errors} if errors else None
            )
            return stats
        
        except Exception as e:
            self._complete_audit_log(
                audit_log, 
                'failed', 
                stats, 
                error_message=str(e),
                error_details={'errors': errors} if errors else None
            )
            raise
    
    def sync_all(self, triggered_by='manual'):
        """
        Sync all entities (companies, locations, employees)
        
        Returns:
            dict: Combined sync statistics
        """
        results = {
            'companies': None,
            'locations': None,
            'employees': None,
            'overall_success': False
        }
        
        try:
            results['companies'] = self.sync_companies(triggered_by)
            results['locations'] = self.sync_locations(triggered_by)
            results['employees'] = self.sync_employees(triggered_by)
            results['overall_success'] = True
        except Exception as e:
            print(f"Full sync failed: {str(e)}")
            results['overall_success'] = False
        
        return results