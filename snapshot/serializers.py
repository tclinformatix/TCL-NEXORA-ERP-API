from rest_framework import serializers
from .models import *

class CompanyModelSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model=CompanyModelSnapShot
        fields='__all__'