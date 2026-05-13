from rest_framework import serializers
from ..models import AssetStatusHistory
from django.utils.timezone import localtime

class AssetStatusHistoryDetailsSerializer(serializers.ModelSerializer):
    created_at = serializers.SerializerMethodField()
    class Meta:
        model = AssetStatusHistory
        fields = ["asset","current_status","created_at"]

    def get_created_at(self,obj):
        return localtime(obj.created_at).strftime("%d-%m-%Y %I:%M:%S %p")