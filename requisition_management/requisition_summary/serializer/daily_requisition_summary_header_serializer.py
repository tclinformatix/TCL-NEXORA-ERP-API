from rest_framework import serializers
from ..models import DailyRequisitionSummaryHeader
from .daily_requisition_summary_line_item_serializer import DailyRequisitionSummaryLineItemListSerializer
from decimal import Decimal

class DailyRequisitionSummaryHeaderListSerializer(serializers.ModelSerializer):

    project_code = serializers.CharField(source="project.project_code", read_only=True)
    project_name = serializers.CharField(source="project.project_name", read_only=True)
    project_short_name = serializers.CharField(source="project.short_name", read_only=True)
    summary_status_display = serializers.CharField(source="get_summary_status_display", read_only=True)
    is_stale = serializers.SerializerMethodField()

    class Meta:
        model = DailyRequisitionSummaryHeader
        fields = [
            "id",
            "date",
            "project",
            "project_code",
            "project_name",
            "project_short_name",
            "particulars",
            "total_requisition_amount",
            "alread_paid_amount",
            "total_requisition_due_amount",
            "remarks",
            "summary_status",
            "summary_status_display",
            "summarized_at",
            "is_stale",
        ]

    def get_is_stale(self, obj):
        # Lines changed after the particulars were written.
        return bool(obj.lines_updated_at and (not obj.summarized_at or obj.lines_updated_at > obj.summarized_at))


class DailyRequisitionSummaryHeaderDetailSerializer(serializers.ModelSerializer):

    project_code = serializers.CharField(source="project.project_code", read_only=True)
    project_name = serializers.CharField(source="project.project_name", read_only=True)
    project_short_name = serializers.CharField(source="project.short_name", read_only=True)
    line_items = DailyRequisitionSummaryLineItemListSerializer(source="summary_header", many=True, read_only=True)

    class Meta:
        model = DailyRequisitionSummaryHeader
        fields = [
            "id",
            "date",
            "project",
            "project_code",
            "project_name",
            "project_short_name",
            "particulars",
            "total_requisition_amount",
            "alread_paid_amount",
            "total_requisition_due_amount",
            "remarks",
            "summary_status",
            "summarized_at",
            "line_items",
            "created_at",
            "updated_at"
        ]


class DailyRequisitionSummaryHeaderCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = DailyRequisitionSummaryHeader
        fields = [
            "date",
            "project",
            "particulars",
            "total_requisition_amount",
            "alread_paid_amount",
            "remarks",
        ]

    def validate(self, attrs):
        date = attrs.get("date")
        project = attrs.get("project")
        if DailyRequisitionSummaryHeader.objects.filter(date=date, project=project).exists():
            raise serializers.ValidationError(
                "A daily requisition summary header already exists for this project on this date."
            )
        
        total_requisition_amount = attrs.get("total_requisition_amount", Decimal('0.00'))
        already_paid_amount = attrs.get("alread_paid_amount", Decimal('0.00'))

        attrs["total_requisition_due_amount"] = (
            total_requisition_amount - already_paid_amount
        )

        if attrs["total_requisition_due_amount"] < Decimal('0.00'):
            raise serializers.ValidationError("Due amount cannot be negative")
        return attrs
    


class DailyRequisitionSummaryHeaderUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = DailyRequisitionSummaryHeader
        fields = [
            "particulars",
            "remarks",
        ]
