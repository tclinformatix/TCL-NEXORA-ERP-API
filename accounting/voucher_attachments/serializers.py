from rest_framework import serializers

from accounting.voucher_attachments.models import VoucherAttachment


class VoucherAttachmentSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    # Lets the page hide Approve/Reject on the viewer's own uploads (the server refuses them anyway).
    is_mine = serializers.SerializerMethodField()

    class Meta:
        model = VoucherAttachment
        fields = [
            'id', 'journal_entry', 'original_name', 'file_kind', 'content_type', 'size',
            'description', 'status', 'status_display',
            'uploaded_at', 'uploaded_by_id', 'uploaded_by_name',
            'reviewed_at', 'reviewed_by_id', 'reviewed_by_name', 'review_note',
            'is_mine',
        ]
        read_only_fields = fields

    def get_is_mine(self, obj):
        user_id = self.context.get('user_id')
        return bool(user_id) and obj.uploaded_by_id == user_id
