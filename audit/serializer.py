from rest_framework import serializers
from .models import CRUDLog

class CRUDLogSerializer(serializers.ModelSerializer):
    """
    Serializer for CRUDLog model with human-readable fields
    """
    
    action_display = serializers.CharField(source='get_action_display', read_only=True)
    user_type_display = serializers.CharField(source='get_user_type_display', read_only=True)
    content_type_name = serializers.SerializerMethodField()
    changed_fields = serializers.SerializerMethodField()
    change_summary = serializers.CharField(source='get_change_summary', read_only=True)
    
    class Meta:
        model = CRUDLog
        fields = [
            'id',
            'user_type',
            'user_type_display',
            'user_id',
            'user_display_name',
            'content_type',
            'content_type_name',
            'object_id',
            'object_display_name',
            'action',
            'action_display',
            'operation',
            'changes',
            'changed_fields',
            'change_summary',
            'timestamp',
            'ip_address',
            'user_agent',
            'additional_context'
        ]
        read_only_fields = fields
    
    def get_content_type_name(self, obj):
        """
        Get human-readable content type name
        """
        return obj.content_type.model if obj.content_type else None
    
    def get_changed_fields(self, obj):
        """
        Get list of fields that were changed
        """
        return obj.get_changed_fields()


class CRUDLogSummarySerializer(serializers.Serializer):
    """
    Serializer for audit log summaries
    """
    
    total_changes = serializers.IntegerField()
    action_counts = serializers.DictField()
    unique_users_count = serializers.IntegerField(required=False)
    created_at = serializers.DateTimeField(required=False, allow_null=True)
    created_by = serializers.CharField(required=False, allow_null=True)
    last_modified_at = serializers.DateTimeField(required=False, allow_null=True)
    last_modified_by = serializers.CharField(required=False, allow_null=True)
    recent_changes = CRUDLogSerializer(many=True, required=False)