from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from rest_framework import status
from tests.db.base import TestBaseDatabase
from django.db import models


# --------------------------
# Temporary Demo Model
# --------------------------
class DemoTaskModel1(models.Model):
    """Temporary demo model for testing ERP Signatory Engine"""
    name = models.CharField(max_length=100)

    class Meta:
        app_label = "tests1"


# --------------------------
# Essential Tests
# --------------------------
class TestERPSignatoryEngineCreate(TestBaseDatabase):

    def setUp(self):
        super().setUp()
        self.base_url = "/api/system-manager/signatory-engine/"
        self.ERPSignatoryEngine = apps.get_model("system_manager", "ERPSignatoryEngine")

        # Create demo ContentType using get_or_create
        self.demo_ct, created = ContentType.objects.get_or_create(
            app_label="tests1",
            model="demotaskmodel1"  
        )

        # Base payload
        self.valid_payload = {
            "company": self.company_01.pk,
            "location": self.location_01.pk,
            "task_content_type": "demotaskmodel1",
            "name": "Demo Engine",
            "description": "Demo workflow",
            "is_active": True,
            "allow_time_limit": True,
            "time_limit": 5,
            "allow_project_manager_first_signatory": True,
            "allow_roles_to_override": True,
            "allow_project_manager_override": True
        }

    def post_engine(self, payload):
        self.authenticate()
        return self.client.post(
            self.base_url + "create-erp-signatory-engine/",
            data=payload,
            format="json"
        )

    # --------------------------
    # Minimal Important Tests
    # --------------------------

    def test_create_engine_success(self):
        """Successful creation with all fields"""
        response = self.post_engine(self.valid_payload.copy())
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_create_engine_optional_fields_missing(self):
        """Creation succeeds if optional fields omitted"""
        payload = self.valid_payload.copy()
        payload.pop("description")
        payload.pop("allow_time_limit")
        payload.pop("time_limit")
        response = self.post_engine(payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_create_fail_missing_mandatory_fields(self):
        """Fail if mandatory 'company' is missing"""
        payload = self.valid_payload.copy()
        payload["company"] = None
        response = self.post_engine(payload)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("company", response.data.get("error", {}))

    def test_create_fail_invalid_task_content_type(self):
        """Fail if task_content_type invalid"""
        payload = self.valid_payload.copy()
        payload["task_content_type"] = 9999
        response = self.post_engine(payload)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("task_content_type", response.data.get("error", {}))

    def test_prevent_duplicate_engine(self):
        """Prevent duplicate engine creation"""
        payload = self.valid_payload.copy()
        self.post_engine(payload)
        response = self.post_engine(payload) 
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("non_field_errors", response.data.get("error", {}))
