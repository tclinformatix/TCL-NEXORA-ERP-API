from rest_framework import serializers
from ..models import AssetCustodianHistory
from snapshot.serializers import EmployeeModelSnapshotListSerializer

class AssetCustodianHistoryDetailsSerializer(serializers.ModelSerializer):
    custodian_information = serializers.SerializerMethodField()

    class Meta:
        model = AssetCustodianHistory
        fields = [
            "asset","custodian","custodian_information","assigned_from","assigned_to"
        ]

    def get_custodian_information(self,obj):
        if obj.custodian:
            return EmployeeModelSnapshotListSerializer(obj.custodian).data
        return None

class AssetCustodianHistoryCreateUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = AssetCustodianHistory
        fields = ["asset","custodian","assigned_from","assigned_to"]