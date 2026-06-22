from rest_framework import serializers

from ..models import (
    Stakeholder, Comment, Mention, Notification,
    CommunicationPlan, CommunicationActivity,
)


# ----------------- Stakeholder -----------------
class StakeholderListSerializer(serializers.ModelSerializer):
    display_name = serializers.CharField(read_only=True)
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = Stakeholder
        fields = [
            'id', 'level', 'stakeholder_kind', 'display_name', 'employee', 'employee_name',
            'external_name', 'external_org', 'project', 'project_name',
            'role', 'influence', 'interest', 'quadrant',
            'engagement_current', 'engagement_desired', 'sentiment', 'created_at',
        ]


class StakeholderDetailSerializer(serializers.ModelSerializer):
    display_name = serializers.CharField(read_only=True)
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    portfolio_name = serializers.CharField(source='portfolio.name', read_only=True)
    program_name = serializers.CharField(source='program.name', read_only=True)

    class Meta:
        model = Stakeholder
        fields = [
            'id', 'company', 'level', 'portfolio', 'portfolio_name', 'program', 'program_name',
            'project', 'project_name', 'stakeholder_kind', 'display_name',
            'employee', 'employee_name', 'external_name', 'external_org', 'external_email', 'external_phone',
            'role', 'influence', 'interest', 'quadrant',
            'engagement_current', 'engagement_desired', 'sentiment', 'notes',
            'created_by', 'created_at', 'updated_at',
        ]


class StakeholderWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Stakeholder
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project',
            'stakeholder_kind', 'employee', 'external_name', 'external_org',
            'external_email', 'external_phone', 'role', 'influence', 'interest',
            'engagement_current', 'engagement_desired', 'sentiment', 'notes',
        ]
        read_only_fields = ['id', 'company']
        extra_kwargs = {'level': {'required': False}}


# ----------------- Comment (generic) -----------------
class CommentSerializer(serializers.ModelSerializer):
    author_name = serializers.CharField(source='author.employee_full_name', read_only=True)
    entity_type = serializers.CharField(source='content_type.model', read_only=True)
    reply_count = serializers.IntegerField(source='replies.count', read_only=True)

    class Meta:
        model = Comment
        fields = [
            'id', 'entity_type', 'object_id', 'author', 'author_name', 'body',
            'parent_comment', 'reply_count', 'is_edited', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'object_id', 'author', 'is_edited', 'created_at', 'updated_at']


# ----------------- Mention (generic) -----------------
class MentionSerializer(serializers.ModelSerializer):
    mentioned_employee_name = serializers.CharField(source='mentioned_employee.employee_full_name', read_only=True)
    entity_type = serializers.CharField(source='content_type.model', read_only=True)

    class Meta:
        model = Mention
        fields = [
            'id', 'comment', 'entity_type', 'object_id', 'mentioned_employee',
            'mentioned_employee_name', 'created_by', 'is_read', 'created_at',
        ]
        read_only_fields = fields


# ----------------- Notification (ledger) -----------------
class NotificationSerializer(serializers.ModelSerializer):
    recipient_name = serializers.CharField(source='recipient_employee.employee_full_name', read_only=True)
    entity_type = serializers.CharField(source='content_type.model', read_only=True)

    class Meta:
        model = Notification
        fields = [
            'id', 'recipient_employee', 'recipient_name', 'title', 'body', 'category',
            'entity_type', 'object_id', 'link', 'channel', 'status',
            'sent_at', 'read_at', 'created_at',
        ]
        read_only_fields = fields


# ----------------- CommunicationPlan -----------------
class CommunicationPlanSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    activity_count = serializers.IntegerField(source='activities.count', read_only=True)

    class Meta:
        model = CommunicationPlan
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project', 'project_name',
            'name', 'objective', 'owner', 'activity_count',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']
        extra_kwargs = {'level': {'required': False}}


# ----------------- CommunicationActivity -----------------
class CommunicationActivitySerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    audience_count = serializers.IntegerField(source='audience.count', read_only=True)

    class Meta:
        model = CommunicationActivity
        fields = [
            'id', 'plan', 'title', 'audience', 'audience_count', 'channel', 'frequency',
            'owner', 'owner_name', 'format', 'next_due_date', 'status',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'plan', 'created_at', 'updated_at']
        extra_kwargs = {'audience': {'required': False}}
