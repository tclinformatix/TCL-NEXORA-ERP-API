from rest_framework import serializers

from ..models import (
    Stakeholder, Comment, Mention, Notification,
    CommunicationPlan, CommunicationActivity,
    Meeting, MeetingAttendee, MeetingActionItem, DecisionLog,
    DocumentReview, DocumentSignature, StakeholderEscalation,
)
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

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


# ----------------- Meeting -----------------
class MeetingListSerializer(serializers.ModelSerializer):
    organizer_name = serializers.CharField(source='organizer.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    attendee_count = serializers.IntegerField(source='attendees.count', read_only=True)
    action_item_count = serializers.IntegerField(source='action_items.count', read_only=True)

    class Meta:
        model = Meeting
        fields = [
            'id', 'level', 'title', 'meeting_type', 'scheduled_at', 'duration_min',
            'status', 'project', 'project_name', 'organizer', 'organizer_name',
            'attendee_count', 'action_item_count', 'created_at',
        ]


class MeetingDetailSerializer(serializers.ModelSerializer):
    organizer_name = serializers.CharField(source='organizer.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = Meeting
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project', 'project_name',
            'title', 'meeting_type', 'scheduled_at', 'duration_min', 'location', 'link',
            'organizer', 'organizer_name', 'agenda', 'minutes', 'status',
            'created_by', 'created_at', 'updated_at',
        ]


class MeetingWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Meeting
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project',
            'title', 'meeting_type', 'scheduled_at', 'duration_min', 'location', 'link',
            'organizer', 'agenda', 'minutes', 'status',
        ]
        read_only_fields = ['id', 'company']
        extra_kwargs = {'title': {'required': False}, 'level': {'required': False}}


# ----------------- MeetingAttendee -----------------
class MeetingAttendeeSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    stakeholder_name = serializers.CharField(source='stakeholder.display_name', read_only=True)

    class Meta:
        model = MeetingAttendee
        fields = [
            'id', 'meeting', 'stakeholder', 'stakeholder_name', 'employee', 'employee_name',
            'attendance', 'role', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'meeting', 'created_at', 'updated_at']


# ----------------- MeetingActionItem -----------------
class MeetingActionItemSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    linked_risk_ref = serializers.CharField(source='linked_risk.risk_ref', read_only=True)
    linked_issue_ref = serializers.CharField(source='linked_issue.issue_ref', read_only=True)

    class Meta:
        model = MeetingActionItem
        fields = [
            'id', 'meeting', 'description', 'owner', 'owner_name', 'due_date', 'status',
            'linked_risk', 'linked_risk_ref', 'linked_issue', 'linked_issue_ref',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'meeting', 'created_at', 'updated_at']


# ----------------- DecisionLog -----------------
class DecisionLogListSerializer(serializers.ModelSerializer):
    decided_by_name = serializers.CharField(source='decided_by.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = DecisionLog
        fields = [
            'id', 'decision_ref', 'level', 'title', 'decision_type', 'status',
            'project', 'project_name', 'decided_by', 'decided_by_name', 'decision_date',
            'linked_meeting', 'superseded_by', 'created_at',
        ]


class DecisionLogDetailSerializer(serializers.ModelSerializer):
    decided_by_name = serializers.CharField(source='decided_by.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta:
        model = DecisionLog
        fields = [
            'id', 'company', 'decision_ref', 'level', 'portfolio', 'program', 'project', 'project_name',
            'title', 'description', 'rationale', 'decision_type', 'options_considered',
            'decided_by', 'decided_by_name', 'decision_date', 'status',
            'linked_meeting', 'superseded_by', 'impact',
            'created_by', 'created_at', 'updated_at',
            'can_submit',
            'signatory_details', 'signatory_history',
        ]

    def get_can_submit(self, obj):
        if obj.status == 'proposed':
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)


class DecisionLogWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = DecisionLog
        fields = [
            'id', 'company', 'decision_ref', 'level', 'portfolio', 'program', 'project',
            'title', 'description', 'rationale', 'decision_type', 'options_considered',
            'decided_by', 'decision_date', 'status', 'linked_meeting', 'impact',
        ]
        read_only_fields = ['id', 'company', 'decision_ref']
        extra_kwargs = {'title': {'required': False}, 'level': {'required': False}}


# ----------------- DocumentSignature -----------------
class DocumentSignatureSerializer(serializers.ModelSerializer):
    signer_name = serializers.CharField(source='signer.employee_full_name', read_only=True)

    class Meta:
        model = DocumentSignature
        fields = [
            'id', 'review', 'signer', 'signer_name', 'signature_status', 'signed_at',
            'signature_hash', 'ip_address', 'comments', 'created_at', 'updated_at',
        ]
        read_only_fields = fields


# ----------------- DocumentReview -----------------
class DocumentReviewListSerializer(serializers.ModelSerializer):
    initiated_by_name = serializers.CharField(source='initiated_by.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    signature_count = serializers.IntegerField(source='signatures.count', read_only=True)

    class Meta:
        model = DocumentReview
        fields = [
            'id', 'level', 'title', 'document_ref', 'version', 'review_type', 'status',
            'due_date', 'project', 'project_name', 'initiated_by', 'initiated_by_name',
            'signature_count', 'created_at',
        ]


class DocumentReviewDetailSerializer(serializers.ModelSerializer):
    initiated_by_name = serializers.CharField(source='initiated_by.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    signatures = DocumentSignatureSerializer(many=True, read_only=True)

    class Meta:
        model = DocumentReview
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project', 'project_name',
            'title', 'document_ref', 'version', 'review_type', 'status', 'due_date',
            'initiated_by', 'initiated_by_name', 'signatures',
            'created_by', 'created_at', 'updated_at',
        ]


class DocumentReviewWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocumentReview
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project',
            'title', 'document_ref', 'version', 'review_type', 'status', 'due_date', 'initiated_by',
        ]
        read_only_fields = ['id', 'company']
        extra_kwargs = {'title': {'required': False}, 'document_ref': {'required': False},
                        'level': {'required': False}}


# ----------------- StakeholderEscalation -----------------
class StakeholderEscalationSerializer(serializers.ModelSerializer):
    raised_by_name = serializers.CharField(source='raised_by.employee_full_name', read_only=True)
    escalated_to_name = serializers.CharField(source='escalated_to.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = StakeholderEscalation
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project', 'project_name',
            'raised_by', 'raised_by_name', 'escalated_to', 'escalated_to_name',
            'reason', 'severity', 'status', 'linked_decision', 'linked_meeting',
            'resolution', 'resolved_at', 'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'status', 'resolved_at', 'created_at', 'updated_at']
        extra_kwargs = {'reason': {'required': False}}
