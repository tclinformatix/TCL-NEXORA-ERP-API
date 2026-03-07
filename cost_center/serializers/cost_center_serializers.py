from rest_framework import serializers
from ..models import (CostCenter)


class CostCenterListSerializer(serializers.ModelSerializer):
    class Meta:
        model = CostCenter
        fields = ['id','cost_center_name']
        read_only_fields = ['id']