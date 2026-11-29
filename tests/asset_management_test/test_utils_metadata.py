"""
Asset-management ``utils`` endpoints on the MetadataBuilder contract.

  * ``?static=true``  -> choices + ``companies`` only.
  * ``?<key>=true``   -> ``{"count", "next", "results"}`` for that key alone, paged by
                         ``<key>_page`` (20 a page) and searched; rows keep the shape the
                         endpoint always returned (serializer / dict rows).
  * a list flag without ``company_id`` -> 400.
"""
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from asset_management.models import AssetCategory
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot

BASE = "/api/asset-management/utils"


def _is_page(block):
    return isinstance(block, dict) and {"count", "next", "results"} <= set(block)


class AssetUtilsMetadataTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="AST01", company_name="Asset Test Co", company_short_name="ATC",
        )
        cls.location = LocationModelSnapshot.objects.create(
            reference_id="ASTLOC1", location_name="Yard", company_reference_id="AST01",
        )
        EmployeeModelSnapshot.objects.create(
            employee_id="ASTEMP1", employee_full_name="Rahim Uddin", employee_status="Active",
            company_reference_id="AST01", working_location_id="ASTLOC1",
        )
        EmployeeModelSnapshot.objects.create(
            employee_id="ASTEMP2", employee_full_name="Other Place", employee_status="Active",
            company_reference_id="AST01", working_location_id="ELSEWHERE",
        )
        AssetCategory.objects.bulk_create([
            AssetCategory(company=cls.company, name=f"Category {i:02d}", code_prefix=f"C{i:02d}")
            for i in range(25)
        ])

    def setUp(self):
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer test_asset_token")
        for target, value in [
            ("authentication.client.HRMAuthClient.validate_token",
             {"user_id": "ASTEMP1", "username": "ASTEMP1", "email": "a@test.com"}),
            ("authentication.user_handler.UserHandler.prepare_user_data", {"user_id": "ASTEMP1"}),
            ("system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company",
             (self.company, [self.company])),
            ("system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_location",
             (self.location, [self.location])),
            ("permission_manager.client.HRMPermissionClient.check_user_permission", True),
        ]:
            p = patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def get(self, path, **params):
        return self.client.get(f"{BASE}/{path}", params)

    @property
    def co(self):
        return str(self.company.pk)

    # ── contract, in depth ────────────────────────────────────────────────────

    def test_static_returns_only_choices_and_companies(self):
        r = self.get("category/utils/", static="true")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(set(r.data), {
            "companies", "asset_field_choices", "asset_field_requirement_level",
            "asset_depreciation_method", "asset_depreciation_convention",
        })

    def test_categories_page_keeps_the_serializer_shape(self):
        r = self.get("sub-category/utils/", categories="true", company_id=self.co)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["categories"]["count"], 25)
        self.assertEqual(len(r.data["categories"]["results"]), 20)
        self.assertIn("categories_page=2", r.data["categories"]["next"])
        self.assertIn("code_prefix", r.data["categories"]["results"][0])

    def test_second_page_and_search(self):
        r = self.get("sub-category/utils/", categories="true", company_id=self.co, categories_page=2)
        self.assertEqual(len(r.data["categories"]["results"]), 5)
        self.assertIsNone(r.data["categories"]["next"])
        r = self.get("sub-category/utils/", categories="true", company_id=self.co, categories_search="Category 07")
        self.assertEqual([c["name"] for c in r.data["categories"]["results"]], ["Category 07"])

    def test_dict_rows_keep_their_keys(self):
        r = self.get("my-asset-request/utils/", categories="true", company_id=self.co, categories_search="C03")
        self.assertEqual(set(r.data["categories"]["results"][0]), {"id", "name"})
        r = self.get("asset-sub-category-approval-level/utils/", categories="true", company_id=self.co,
                     categories_search="C03")
        self.assertEqual(set(r.data["categories"]["results"][0]), {"pk", "name"})

    def test_employees_are_scoped_to_the_users_locations(self):
        r = self.get("asset/utils/", employees="true", company_id=self.co)
        self.assertEqual([e["employee_id"] for e in r.data["employees"]["results"]], ["ASTEMP1"])

    def test_approvers_are_any_company_employee(self):
        r = self.get("asset-sub-category-approval-level/utils/", employees="true", company_id=self.co)
        self.assertEqual(r.data["employees"]["count"], 2)

    def test_locations_list(self):
        r = self.get("asset-assignment/utils/", locations="true", company_id=self.co)
        self.assertEqual(r.data["locations"]["count"], 1)

    def test_list_flag_without_company_is_a_400(self):
        r = self.get("asset/utils/", asset_categories="true")
        self.assertEqual(r.status_code, 400, r.data)

    # ── every endpoint answers its flags with pages ───────────────────────────

    ENDPOINTS = {
        "category/utils/": [],
        "sub-category/utils/": ["categories"],
        "asset/utils/": ["asset_categories", "locations", "projects", "employees"],
        "my-asset-request/utils/": ["projects", "categories"],
        "asset-request/utils/": ["projects", "categories", "assets", "locations", "employees"],
        "asset-sub-category-approval-level/utils/": ["employees", "categories"],
        "asset-assignment/utils/": ["assets", "locations", "projects", "employees", "approved_asset_request"],
        "my-asset-return-request/utils/": ["categories"],
        "asset-return-request/utils/": ["categories"],
        "asset-meter-log/utils/": ["assets"],
        "asset-fuel-log/utils/": ["assets", "suppliers"],
        "asset-work-log/utils/": ["assets", "projects", "cost_centers", "operators"],
        "asset-maintainance-plan/utils/": ["assets"],
    }

    def test_every_endpoint_serves_static(self):
        for path in self.ENDPOINTS:
            with self.subTest(path=path):
                r = self.get(path, static="true")
                self.assertEqual(r.status_code, 200, r.data)
                self.assertIn("companies", r.data)

    def test_every_list_flag_is_paginated(self):
        for path, keys in self.ENDPOINTS.items():
            for key in keys:
                with self.subTest(path=path, key=key):
                    r = self.get(path, **{key: "true", "company_id": self.co})
                    self.assertEqual(r.status_code, 200, r.data)
                    self.assertEqual(set(r.data), {key})
                    self.assertTrue(_is_page(r.data[key]), r.data[key])

    def test_dependent_lists_need_their_parent(self):
        category = AssetCategory.objects.filter(company=self.company).first()
        r = self.get("asset/utils/", asset_sub_categories="true", company_id=self.co)
        self.assertNotIn("asset_sub_categories", r.data)
        r = self.get("asset/utils/", asset_sub_categories="true", company_id=self.co, category_id=str(category.pk))
        self.assertTrue(_is_page(r.data["asset_sub_categories"]))
