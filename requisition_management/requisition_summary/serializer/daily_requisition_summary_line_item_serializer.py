from rest_framework import serializers
from django.utils import timezone
from ..models import DailyRequisitionSummaryLineItem, DailyRequisitionSummaryHeader
from requisition_management.models import RequisitionLineItem


class DailyRequisitionSummaryLineItemListSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyRequisitionSummaryLineItem
        fields = [
            "id",
            "summary_header",
            "header_type",
            "requisition_line",
            "amount",
            "paid",
            "due",
            "approved_amount",
            "remarks",
        ]


class DailyRequisitionSummaryLineItemDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyRequisitionSummaryLineItem
        fields = [
            "id",
            "summary_header",
            "header_type",
            "requisition_line",
            "amount",
            "paid",
            "due",
            "approved_amount",
            "remarks",
        ]
        depth = 1


class DailyRequisitionSummaryLineItemCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyRequisitionSummaryLineItem
        fields = [
            "summary_header",
            "header_type",
            "requisition_line",
            "amount",
            "paid",
            "due",
            "approved_amount",
            "remarks",
        ]


class DailyRequisitionSummaryLineItemUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyRequisitionSummaryLineItem
        fields = [
            "header_type",
            "requisition_line",
            "amount",
            "paid",
            "due",
            "approved_amount",
            "remarks",
        ]


class AddLineItemToTodaySummarySerializer(serializers.Serializer):
    """
    Pass header_type and requisition_line_id.
    Finds or creates today's DailyRequisitionSummaryHeader for the line's project,
    then creates the DailyRequisitionSummaryLineItem under it.
    """

    header_type = serializers.ChoiceField(choices=DailyRequisitionSummaryLineItem._meta.get_field("header_type").choices)
    requisition_line = serializers.PrimaryKeyRelatedField(queryset=RequisitionLineItem.objects.all())

    def validate_requisition_line(self, line):
        if not line.project_work or not line.project_work.project:
            raise serializers.ValidationError("Requisition line must have a project work with an associated project.")
        return line

    def create(self, validated_data):
        requisition_line: RequisitionLineItem = validated_data["requisition_line"]
        header_type = validated_data["header_type"]
        project = requisition_line.project_work.project
        today = timezone.localdate()

        header, _ = DailyRequisitionSummaryHeader.objects.get_or_create(
            date=today,
            project=project,
            defaults={
                "particulars": "",
                "remarks": "",
            },
        )

        line_item = DailyRequisitionSummaryLineItem.objects.create(
            summary_header=header,
            header_type=header_type,
            requisition_line=requisition_line,
        )
        return line_item

    def to_representation(self, instance):
        return DailyRequisitionSummaryLineItemDetailSerializer(instance).data


class AddMultipleLineItemsToTodaySummarySerializer(serializers.Serializer):
    """
    Pass a single header_type and a list of requisition_line PKs.
    All lines must belong to the same project (via project_work → project).
    Finds or creates today's header for that project, then bulk-creates line items.
    """

    header_type = serializers.ChoiceField(
        choices=DailyRequisitionSummaryLineItem._meta.get_field("header_type").choices
    )
    requisition_lines = serializers.PrimaryKeyRelatedField(
        queryset=RequisitionLineItem.objects.all(),
        many=True,
    )

    def validate_requisition_lines(self, lines):
        if not lines:
            raise serializers.ValidationError("At least one requisition line is required.")

        for line in lines:
            if not line.project_work or not line.project_work.project:
                raise serializers.ValidationError(
                    f"Requisition line {line.pk} must have a project work with an associated project."
                )

        projects = {line.project_work.project_id for line in lines}
        if len(projects) > 1:
            raise serializers.ValidationError(
                "All requisition lines must belong to the same project."
            )

        return lines

    def create(self, validated_data):
        lines = validated_data["requisition_lines"]
        header_type = validated_data["header_type"]
        project = lines[0].project_work.project
        today = timezone.localdate()

        header, _ = DailyRequisitionSummaryHeader.objects.get_or_create(
            date=today,
            project=project,
            defaults={
                "particulars": "",
                "remarks": "",
            },
        )

        created = DailyRequisitionSummaryLineItem.objects.bulk_create([
            DailyRequisitionSummaryLineItem(
                summary_header=header,
                header_type=header_type,
                requisition_line=line,
            )
            for line in lines
        ])
        return created

    def to_representation(self, instance):
        return DailyRequisitionSummaryLineItemDetailSerializer(instance, many=True).data
