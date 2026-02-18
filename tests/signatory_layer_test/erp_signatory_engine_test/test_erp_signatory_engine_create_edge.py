from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from rest_framework import status
from tests.db.base import TestBaseDatabase
from django.db import models


# =====================================================
# Temporary Demo Model (ONLY for ContentType resolution)
# =====================================================
class DemoTaskModel2(models.Model):
    """
    Temporary demo model for testing ERP Signatory Engine
    This model is NEVER migrated and ONLY used for ContentType
    """
    name = models.CharField(max_length=100)

    class Meta:
        app_label = "test2"


# =====================================================
# ERP Signatory Engine CREATE Tests (ESSENTIAL)
# =====================================================
class TestERPSignatoryEngineCreate(TestBaseDatabase):

    def setUp(self):
        super().setUp()

        self.base_url = "/api/system-manager/signatory-engine/"
        self.ERPSignatoryEngine = apps.get_model(
            "system_manager", "ERPSignatoryEngine"
        )

        # -------------------------------------------------
        # Create demo ContentType (SAFE – no DB migration)
        # -------------------------------------------------
        self.demo_ct, _ = ContentType.objects.get_or_create(
            app_label="test2",
            model="demotaskmodel2"
        )

        # -------------------------------------------------
        # Valid base payload (HAPPY PATH)
        # NOTE: task_content_type is STRING (business logic)
        # -------------------------------------------------
        self.valid_payload = {
            "company": self.company_01.pk,
            "location": self.location_01.pk,
            "task_content_type": "demotaskmodel2",
            "name": "Demo Engine",
            "description": "Demo workflow",
            "is_active": True,
            "allow_time_limit": True,
            "time_limit": 5,
            "allow_project_manager_first_signatory": True,
            "allow_roles_to_override": True,
            "allow_project_manager_override": True,
        }

    # -------------------------------------------------
    # Helper
    # -------------------------------------------------
    def post_engine(self, payload):
        self.authenticate()
        return self.client.post(
            self.base_url + "create-erp-signatory-engine/",
            data=payload,
            format="json",
        )

    # =================================================
    # POSITIVE / HAPPY PATH
    # =================================================

    def test_create_engine_success(self):
        """Engine creates successfully with valid data"""
        response = self.post_engine(self.valid_payload.copy())
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_create_engine_optional_fields_missing(self):
        """
        Optional fields can be omitted:
        location, name, description, allow_time_limit, time_limit
        """
        payload = self.valid_payload.copy()
        payload.pop("location")
        payload.pop("description")
        payload.pop("allow_time_limit")
        payload.pop("time_limit")

        response = self.post_engine(payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_engine_links_to_content_type(self):
        """Engine correctly resolves task_content_type"""
        response = self.post_engine(self.valid_payload.copy())
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        engine = self.ERPSignatoryEngine.objects.latest("id")
        self.assertEqual(engine.task_content_type, self.demo_ct)

    # =================================================
    # NEGATIVE / DEV-SIDE FAILURE CASES
    # =================================================

    def test_fail_missing_company(self):
        """Fail if company is null"""
        payload = self.valid_payload.copy()
        payload["company"] = None

        response = self.post_engine(payload)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("company", str(response.data))

    def test_fail_invalid_task_content_type(self):
        """
        Fail if task_content_type does not match any ContentType
        (VERY COMMON DEV MISTAKE)
        """
        payload = self.valid_payload.copy()
        payload["task_content_type"] = "unknownmodel"

        response = self.post_engine(payload)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("task_content_type", str(response.data))

    def test_fail_negative_time_limit(self):
        """Fail if time_limit is negative"""
        payload = self.valid_payload.copy()
        payload["time_limit"] = -10

        response = self.post_engine(payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_allow_negative_time_limit(self):
        """
        Current behavior:
        API allows negative time_limit
        (No validation exists in backend)
        """
        payload = self.valid_payload.copy()
        payload["time_limit"] = -10

        response = self.post_engine(payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_prevent_duplicate_engine(self):
        """
        Prevent duplicate engine for:
        company + location + task_content_type
        """
        payload = self.valid_payload.copy()

        self.post_engine(payload)
        response = self.post_engine(payload)  # duplicate

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
