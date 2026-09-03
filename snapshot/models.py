import uuid
from django.db import models
from django_countries.fields import CountryField

# Create your models here.
DATA_SOURCE=(
        ('hrm',"HRM"),
)
HEALTH_CHOICES=(
        ('active','ACTIVE'),
        ('inactive','INACTIVE')
    )

class CompanyModelSnapShot(models.Model):
    id=models.UUIDField(primary_key=True,null=False,blank=False,default=uuid.uuid4)
    reference_id=models.CharField(null=False,blank=False,max_length=50)
    reference_source=models.CharField(null=False,blank=False,default='hrm',choices=DATA_SOURCE)
    
    # Enhanced fields for better reference
    company_name = models.CharField(max_length=255, blank=True, null=True)
    company_legal_name = models.CharField(max_length=255, blank=True, null=True)
    company_short_name = models.CharField(max_length=50, blank=True, null=True)
    company_type = models.CharField(max_length=30, blank=True, null=True)
    company_status = models.CharField(max_length=20, blank=True, null=True)
    
    # Address
    address_line1 = models.CharField(max_length=255, blank=True)
    address_line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state_province = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = CountryField(blank=True, null=True)
    
    health=models.CharField(null=False,default='active',choices=HEALTH_CHOICES)
    
    last_synced_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name='Company Model Snapshot'
        verbose_name_plural='Company Model Snapshots'
        indexes = [
            models.Index(fields=['reference_id', 'reference_source']),
            models.Index(fields=['health']),
        ]
    
    def __str__(self):
        return f"{self.company_name or 'Unknown'} (Ref. ID: {self.reference_id}) | {self.health}"

    
class LocationModelSnapshot(models.Model):
    id=models.UUIDField(primary_key=True,null=False,blank=False,default=uuid.uuid4)
    reference_id=models.CharField(null=False,blank=False,max_length=50)
    reference_source=models.CharField(null=False,blank=False,default='hrm',choices=DATA_SOURCE)
    
    # Enhanced fields for better reference
    location_name = models.CharField(max_length=255, blank=True, null=True)
    location_type = models.CharField(max_length=10, blank=True, null=True)
    location_code = models.CharField(max_length=20, blank=True, null=True)
    city = models.CharField(max_length=100, blank=True, null=True)
    country = models.CharField(max_length=100, blank=True, null=True)
    
    # Reference to parent company snapshot
    company_reference_id = models.CharField(max_length=50, blank=True, null=True)
    company_name = models.CharField(max_length=255, blank=True, null=True)

    health=models.CharField(null=False,default='active',choices=HEALTH_CHOICES)

    last_synced_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name='Location Model Snapshot'
        verbose_name_plural='Location Model Snapshots'
        indexes = [
            models.Index(fields=['reference_id', 'reference_source']),
            models.Index(fields=['location_code']),
            models.Index(fields=['company_reference_id']),
            models.Index(fields=['health']),
        ]
    
    def __str__(self):
        return f"{self.location_name or 'Unknown'} ({self.location_code}) | {self.health}"

class EmployeeModelSnapshot(models.Model):
    employee_id = models.CharField(
        max_length=20,
        null=False,
        blank=False,
        primary_key=True,
        verbose_name="Snapshot Employee ID"
    )
    employee_full_name=models.CharField(max_length=100,null=False,blank=False)
    employee_first_name = models.CharField(max_length=100, blank=True, null=True)
    employee_last_name = models.CharField(max_length=100, blank=True, null=True)
    employee_status = models.CharField(
        max_length=20,
        null=False,
        blank=False,
        verbose_name="Employment Status"
    )
    
    # Enhanced fields for better reference
    company_reference_id = models.CharField(max_length=50, blank=True, null=True)
    company_name = models.CharField(max_length=255, blank=True, null=True)
    appointment_location_id = models.CharField(max_length=50, blank=True, null=True)
    working_location_id = models.CharField(max_length=50, blank=True, null=True)
    # HRM pays this employee against this location when set - the same fallback rule the
    # payroll engine itself uses (salary location, else working location) to decide which
    # run someone belongs to. Payroll's cost-centre resolver must charge the same location
    # HRM paid against, or an employee can be run under one site and billed to another's
    # cost centre. Blank for any employee synced before this field existed; the resolver
    # falls back to working_location_id in that case.
    salary_location_id = models.CharField(max_length=50, blank=True, null=True)

    employee_joining_date = models.DateField(blank=True, null=True)

    employee_department_id = models.CharField(max_length=50, blank=True, null=True)
    employee_department_name = models.CharField(max_length=255, blank=True, null=True)

    employee_designation_id = models.CharField(max_length=50, blank=True, null=True)
    employee_designation_title = models.CharField(max_length=255, blank=True, null=True)
    
    last_updated_at=models.DateTimeField(null=True,blank=True)
    last_synced_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    health=models.CharField(null=False,default='active',choices=HEALTH_CHOICES)

    
    class Meta:
        verbose_name="Employee Model Snapshot"
        verbose_name_plural="Employee Model Snapshots"
        indexes = [
            models.Index(fields=['employee_status']),
            models.Index(fields=['company_reference_id']),
            models.Index(fields=['health']),
        ]
    
    def __str__(self):
        return f"{self.employee_full_name} ({self.employee_id}) | {self.employee_status}"