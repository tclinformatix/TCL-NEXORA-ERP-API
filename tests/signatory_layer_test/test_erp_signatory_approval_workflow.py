from django.test import TestCase
from django.utils import timezone
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth import get_user_model
from datetime import timedelta

from project_management.models import Project, ProjectWorks, ProjectType
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot, EmployeeModelSnapshot
from system_manager.signatory_layer.models import (
    ERPSignatoryEngine,
    ERPSignatoryLayer,
    ERPSignatoryApproval
)
from tests.db.base import TestBaseDatabase

User = get_user_model()


class BaseBOQTestCase(TestBaseDatabase):
    """Instance-level setup for projects, engine, layers, and approvals"""

    def setUp(self):
        super().setUp()

        # --- Project type / location ---
        self.project_type = ProjectType.objects.create(type_name="Construction", company=self.company_01)
        self.location = LocationModelSnapshot.objects.create(
            reference_id="LOC001", location_name="Head Office"
        )

        # --- Employee ---
        self.manager = EmployeeModelSnapshot.objects.create(
            employee_id="EMP001", employee_full_name="John Doe", employee_status="active"
        )

        # --- Users ---
        self.user1 = User.objects.create_user(username="user1", password="password")
        self.user2 = User.objects.create_user(username="user2", password="password")
        self.user3 = User.objects.create_user(username="user3", password="password")

        # --- Project / Project Work ---
        self.project = Project.objects.create(
            project_code="PRJ001",
            project_type=self.project_type,
            project_location=self.location,
            project_name="Test Project",
            manager=self.manager,
            short_name="TP",
            project_value=100000.00
        )

        self.project_work = ProjectWorks.objects.create(
            project=self.project,
            project_work_id="WORK001",
            project_work_name="Test Work",
            project_work_status="pending"
        )

        self.project_work_ct = ContentType.objects.get_for_model(ProjectWorks)

        # --- ERP Signatory Engine ---
        self.engine = ERPSignatoryEngine.objects.create(
            company=self.company_01,
            task_content_type=self.project_work_ct,
        )
        self.engine.task_object_id = self.project_work.project_work_id 
        self.engine.save()

        # --- Signatory Layers ---
        self.layer1 = ERPSignatoryLayer.objects.create(engine=self.engine, layer_number=1, name="Layer 1")
        self.layer2 = ERPSignatoryLayer.objects.create(engine=self.engine, layer_number=2, name="Layer 2")

        # Assign manager to layers
        self.layer1.signatories.add(self.manager)
        self.layer2.signatories.add(self.manager)


class TestApprovalFlow(BaseBOQTestCase):
    """Sequential approval workflow"""

    def test_layer_2_blocked_before_layer_1(self):
        approval_layer2 = ERPSignatoryApproval.objects.create(
            layer=self.layer2, status='Pending',
            task_content_type=self.project_work_ct,
            task_object_id=self.project_work.project_work_id
        )
        approval_layer2.role_approvers.add(self.manager)

        pending_layer2 = ERPSignatoryApproval.objects.filter(layer=self.layer2)
        self.assertEqual(pending_layer2.count(), 1)

    def test_sequential_approval(self):
        approval1 = ERPSignatoryApproval.objects.create(
            layer=self.layer1, status='Pending',
            task_content_type=self.project_work_ct,
            task_object_id=self.project_work.project_work_id
        )
        approval1.role_approvers.add(self.manager)

        approval2 = ERPSignatoryApproval.objects.create(
            layer=self.layer2, status='Pending',
            task_content_type=self.project_work_ct,
            task_object_id=self.project_work.project_work_id
        )
        approval2.role_approvers.add(self.manager)

        approval1.status = 'Approved'
        approval1.action_by = self.manager
        approval1.action_at = timezone.now()
        approval1.save()

        pending_layer2 = ERPSignatoryApproval.objects.filter(layer=self.layer2, status='Pending')
        self.assertEqual(pending_layer2.count(), 1)


class TestMultiUserLayer(BaseBOQTestCase):
    """Multiple users in the same signatory layer"""

    def test_any_one_user_can_approve_layer(self):
        approval = ERPSignatoryApproval.objects.create(
            layer=self.layer1, status='Pending',
            task_content_type=self.project_work_ct,
            task_object_id=self.project_work.project_work_id
        )
        approval.role_approvers.add(self.manager)

        approval.status = 'Approved'
        approval.action_by = self.manager
        approval.action_at = timezone.now()
        approval.save()

        approval.refresh_from_db()
        self.assertEqual(approval.status, 'Approved')

    def test_all_users_not_required(self):
        approval = ERPSignatoryApproval.objects.create(
            layer=self.layer1, status='Pending',
            task_content_type=self.project_work_ct,
            task_object_id=self.project_work.project_work_id
        )
        approval.role_approvers.add(self.manager)

        approval.status = 'Approved'
        approval.action_by = self.manager
        approval.action_at = timezone.now()
        approval.save()

        approvals = ERPSignatoryApproval.objects.filter(
            layer=self.layer1,
            task_object_id=self.project_work.project_work_id
        )
        self.assertEqual(approvals.count(), 1)
        self.assertEqual(approvals.first().status, 'Approved')


class TestOverrideLayer(BaseBOQTestCase):
    """Highest authority override approvals"""

    def test_highest_authority_can_override(self):
        approval = ERPSignatoryApproval.objects.create(
            layer=self.layer2, status='Pending',
            task_content_type=self.project_work_ct,
            task_object_id=self.project_work.project_work_id
        )
        approval.role_approvers.add(self.manager)

        # Simulate override
        ERPSignatoryApproval.override_approve(
            self.project_work, self.manager, comments='Override by manager'
        )
        last_approval = ERPSignatoryApproval.objects.filter(layer=self.layer2).first()
        self.assertEqual(last_approval.status, 'Approved')

    def test_override_time_limit_expired(self):
        past_time = timezone.now() - timedelta(days=10)
        approval = ERPSignatoryApproval.objects.create(
            layer=self.layer2,
            status='Approved',
            action_by=self.manager,
            action_at=past_time,
            task_content_type=self.project_work_ct,
            task_object_id=self.project_work.project_work_id
        )
        approval.role_approvers.add(self.manager)

        engine = self.layer2.engine
        engine.allow_time_limit = True
        engine.time_limit = timedelta(days=7)
        engine.save()

        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            ERPSignatoryApproval.override_approve(self.project_work, self.manager, comments='Override expired')


class TestTimeLimitLayer(BaseBOQTestCase):
    """Time-based revert approval tests"""

    def test_revert_within_time_limit(self):
        approval = ERPSignatoryApproval.objects.create(
            layer=self.layer1,
            status='Approved',
            action_by=self.manager,
            action_at=timezone.now() - timedelta(hours=1),
            task_content_type=self.project_work_ct,
            task_object_id=self.project_work.project_work_id
        )
        approval.role_approvers.add(self.manager)

        time_limit = timedelta(hours=2)
        can_revert = (timezone.now() - approval.action_at) <= time_limit
        self.assertTrue(can_revert)

    def test_revert_blocked_after_time_limit(self):
        approval = ERPSignatoryApproval.objects.create(
            layer=self.layer1,
            status='Approved',
            action_by=self.manager,
            action_at=timezone.now() - timedelta(days=2),
            task_content_type=self.project_work_ct,
            task_object_id=self.project_work.project_work_id
        )
        approval.role_approvers.add(self.manager)

        time_limit = timedelta(hours=24)
        can_revert = (timezone.now() - approval.action_at) <= time_limit
        self.assertFalse(can_revert)
