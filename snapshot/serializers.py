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
    
class LocationModelSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model=LocationModelSnapshot
        fields='__all__'

    #to serialize country
    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['country'] = str(instance.country) if instance.country else None
        return data