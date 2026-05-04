from rest_framework import serializers
from ..models import AssetReturnRequest
from ..serializers.asset_request.asset_request_serializer import AssetRequestListSerializer,AssetRequestDetailSerializer

class AssetReturnRequestListSerializer(serializers.ModelSerializer):
    assignment = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = AssetReturnRequest
        fields = ['pk','assignment','reason','condition','status']

    def get_assignment(self,obj):
        return AssetRequestListSerializer(obj.assignment).data
    
    def get_status(self,obj):
        return obj.get_status_display()
    
class AssetReturnRequestDetailsSerializer(serializers.ModelSerializer):
    assignment = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = AssetReturnRequest
        fields = ['pk','assignment','reason','condition','status','created_at',
                  'updated_at']
        
    def get_assignment(self,obj):
        return AssetRequestDetailSerializer(obj.assignment).data
    
    def get_status(self,obj):
        return obj.get_status_display()
    
class AssetReturnRequestCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = AssetReturnRequest
        fields = ['assignment','reason','condition']

    def validate_assignment(self,value):
        if not value:
            raise serializers.ValidationError("Assignment is required")
        return value
    
    def validate_reason(self,value):
        if not value:
            raise serializers.ValidationError("Reason is required")
        return value
    
    def validate_condition(self,val):
        if not val:
            raise serializers.ValidationError("Condition is required")
        return val

class AssetReturnRequestUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = AssetReturnRequest
        fields = ['reason','condition']
    
    def validate_reason(self,value):
        if not value:
            raise serializers.ValidationError("Reason is required")
        return value
    
    def validate_condition(self,val):
        if not val:
            raise serializers.ValidationError("Condition is required")
        return val
