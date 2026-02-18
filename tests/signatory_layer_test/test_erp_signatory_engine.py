from urllib import response
from django.apps import apps
from rest_framework import status
from django.contrib.contenttypes.models import ContentType
from tests.db.base import TestBaseDatabase
from django.db import models

# This file contain all CRUD tests for ERP Signatory Engine API.
class DemoTaskModel(models.Model):
    """Temporary demo model for testing ERP Signatory Engine"""
    name = models.CharField(max_length=100)

    class Meta:
        app_label = "tests"
        
class TestERPSignatoryEngineSet(TestBaseDatabase):
    """
    ERP Signatory Engine API Tests

    Covers:
    - Fetch (authenticated / unauthenticated)
    - Get detail
    - Create
    - Update
    - Delete
    - Delete blocked when layers exist
    """
    """Mandatory fields: company, task_content_type, is_active → validated to throw 400 if missing.

    Optional fields: location, name, description, allow_time_limit, time_limit, allow_project_manager_first_signatory, 
    allow_roles_to_override, allow_project_manager_override → can be omitted, creation still succeeds."""

    def setUp(self):
        super().setUp()

        # Base API path (as per your project)
        self.base_url = '/api/system-manager/signatory-engine/'

        # Dynamically load model
        self.ERPSignatoryEngine = apps.get_model(
            'system_manager', 'ERPSignatoryEngine'
        )
        # ContentType for engine
        self.content_type = ContentType.objects.get_for_model(
            self.fiscal_year_01
        )

        # Existing engine
        self.engine = self.ERPSignatoryEngine.objects.create(
            company=self.company_01,
            location=self.location_01,
            task_content_type=self.content_type,
            name="Approval",
            description="Approval workflow",
        )
        # Create demo ContentType
        self.demo_ct, created = ContentType.objects.get_or_create(
            app_label="tests",
            model="demotaskmodel"
        )
    # ======================================================
    # CREATE
    # ======================================================
    def test_create_signatory_engine(self):
        """POST create-erp-signatory-engine using demo ContentType"""
        self.authenticate()

        payload = {
            "company": self.company_01.pk,
            "location": self.location_01.pk,
            "task_content_type": "demotaskmodel",  
            "name": "Demo Approval Test",
            "description": "Demo workflow",
            "is_active": True
        }

        response = self.client.post(
            self.base_url + "create-erp-signatory-engine/",
            data=payload,
            format="json"
        )

        # Debug output if something goes wrong
        if response.status_code != status.HTTP_201_CREATED:
            print("Create response:", response.content)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            self.ERPSignatoryEngine.objects.filter(name=payload["name"]).exists()
        )
        
    def test_create_signatory_engine_validation_error(self):
        """POST create-erp-signatory-engine (missing required fields)"""
        self.authenticate()

        create_url = f"{self.base_url}create-erp-signatory-engine/"
        payload = {
            "name": "Invalid Engine"
        }

        response = self.client.post(
            create_url, payload, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


    # ======================================================
    # FETCH ALL
    # ======================================================
    def test_fetch_all_signatory_engine(self):
        """GET fetch-erp-signatory-engine (authenticated)"""
        self.authenticate()

        fetch_url = f"{self.base_url}fetch-erp-signatory-engine/"
        response = self.client.get(fetch_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)
        self.assertGreaterEqual(len(response.data), 1)

    def test_fetch_all_signatory_engine_unauthenticated(self):
        """GET fetch-erp-signatory-engine (unauthenticated)"""
        self.logout()

        fetch_url = f"{self.base_url}fetch-erp-signatory-engine/"
        response = self.client.get(fetch_url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # ======================================================
    # GET DETAIL
    # ======================================================
    def test_get_signatory_engine_detail(self):
        """GET get-erp-signatory-engine (valid pk)"""
        self.authenticate()

        detail_url = f"{self.base_url}{self.engine.pk}/get-erp-signatory-engine/"
        response = self.client.get(detail_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], self.engine.name)

    def test_get_signatory_engine_detail_not_found(self):
        """GET get-erp-signatory-engine (invalid pk)"""
        self.authenticate()

        detail_url = f"{self.base_url}get-erp-signatory-engine/"
        response = self.client.get(detail_url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


    # ======================================================
    # UPDATE
    # ======================================================
    def test_update_signatory_engine(self):
        """PATCH update-erp-signatory-engine"""
        self.authenticate()

        update_url = f"{self.base_url}{self.engine.pk}/update-erp-signatory-engine/"
        payload = {
            "description": "Updated description"
        }

        response = self.client.patch(
            update_url, payload, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.engine.refresh_from_db()
        self.assertEqual(self.engine.description, "Updated description")

    # ======================================================
    # DELETE
    # ======================================================
    def test_delete_signatory_engine(self):
        """DELETE delete-erp-signatory-engine (no layers)"""
        self.authenticate()

        delete_url = f"{self.base_url}{self.engine.pk}/delete-erp-signatory-engine/"
        response = self.client.delete(delete_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(
            self.ERPSignatoryEngine.objects.filter(
                pk=self.engine.pk
            ).exists()
        )

    def test_delete_signatory_engine_with_layers_fails(self):
        """DELETE delete-erp-signatory-engine (layers exist)"""
        self.authenticate()

        # Add a layer
        self.engine.layers.create(layer_number=1)

        delete_url = f"{self.base_url}{self.engine.pk}/delete-erp-signatory-engine/"
        response = self.client.delete(delete_url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Cannot delete", response.data["error"])
        
        
        
