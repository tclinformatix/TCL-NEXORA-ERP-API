from rest_framework import serializers
from .models import *

class CompanyModelSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model=CompanyModelSnapShot
        fields='__all__'

    #to serialize country
    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['country'] = str(instance.country) if instance.country else None
        return data
    
class CompanyModelSnapshotListSerializer(serializers.ModelSerializer):
    class Meta:
        model=CompanyModelSnapShot
        fields=['id','reference_id','company_name']

    
class LocationModelSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model=LocationModelSnapshot
        fields='__all__'

    #to serialize country
    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['country'] = str(instance.country) if instance.country else None
        return data

class LocationModelSnapshotListSerializer(serializers.ModelSerializer):
    class Meta:
        model = LocationModelSnapshot
        fields = ['id','reference_id','location_name']

class EmployeeModelSnapshotListSerializer(serializers.ModelSerializer):

    class Meta:
        model = EmployeeModelSnapshot
        fields = ['employee_id','employee_full_name','employee_first_name',
                  'employee_last_name','company_name','employee_department_name','employee_designation_title']