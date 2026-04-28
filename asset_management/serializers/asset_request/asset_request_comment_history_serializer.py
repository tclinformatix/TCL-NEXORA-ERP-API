from rest_framework import serializers
from ...models import AssetRequestCommentsHistory

class AssetRequestCommentsHistoryDetailsSerializer(serializers.ModelSerializer):
    created_by = serializers.SerializerMethodField()
    class Meta:
        model = AssetRequestCommentsHistory
        fields = ['id','asset_request','comment','created_at','created_by']

    def get_created_by(self,obj):
        if obj.created_by:
            return {
                'employee_id':obj.created_by.employee_id,
                'employee_full_name':obj.created_by.employee_full_name
            }