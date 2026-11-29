"""
Procurement ``utils`` endpoints on the MetadataBuilder contract.

  * ``?static=true``  -> choices + ``companies`` only.
  * ``?<key>=true``   -> ``{"count", "next", "results"}`` for that key alone, paged by
                         ``<key>_page`` (20 a page) and searched with ``<key>_search``.
  * a list flag without ``company_id`` -> 400.
"""
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import Currency
from procurement.terms_and_conditions.models import TermsandConditions
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot
from supplier_management.models import Supplier


def _is_page(block):
    return isinstance(block, dict) and {"count", "next", "results"} <= set(block)


class ProcurementUtilsMetadataTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="PRC01", company_name="Procurement Test Co", company_short_name="PTC",
        )
        cls.location = LocationModelSnapshot.objects.create(
            reference_id="PRCLOC1", location_name="Head Office", company_reference_id="PRC01",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="PRCEMP1", employee_full_name="Karim Ahmed", employee_status="Active",
            company_reference_id="PRC01", working_location_id="PRCLOC1",
        )
        EmployeeModelSnapshot.objects.create(
            employee_id="PRCEMP2", employee_full_name="Elsewhere Person", employee_status="Active",
            company_reference_id="PRC01", working_location_id="ELSEWHERE",
        )
        for i in range(25):
            Supplier.objects.create(
                company=cls.company, supplier_name=f"Supplier {i:02d}", office_address="Dhaka",
                bank_name="Bank", branch_name="Main", account_name="Acc", account_no=str(i), bank_routing_no="9",
            )
        Currency.objects.create(company=cls.company, code="BDT", name="Taka", symbol="BDT")
        TermsandConditions.objects.create(company=cls.company, title="Standard", terms_and_conditions="Pay in 30 days",
                                          created_by=cls.employee)

    def setUp(self):
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION="Bearer test_procurement_token")
        for target, value in [
            ("authentication.client.HRMAuthClient.validate_token",
             {"user_id": "PRCEMP1", "username": "PRCEMP1", "email": "p@test.com"}),
            ("authentication.user_handler.UserHandler.prepare_user_data", {"user_id": "PRCEMP1"}),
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
        return self.client.get(path, params)

    @property
    def co(self):
        return str(self.company.pk)

    PO = "/api/procurement/utils/po/utils/"

    # ── contract, in depth ────────────────────────────────────────────────────

    def test_static_returns_only_choices_and_companies(self):
        r = self.get(self.PO, static="true")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(set(r.data), {"companies", "po_creation_type", "purchase_order_status"})

    def test_no_flags_returns_nothing(self):
        r = self.get(self.PO, company_id=self.co)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data, {})

    def test_suppliers_are_paged(self):
        r = self.get(self.PO, suppliers="true", company_id=self.co)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(set(r.data), {"suppliers"})
        self.assertEqual(r.data["suppliers"]["count"], 25)
        self.assertEqual(len(r.data["suppliers"]["results"]), 20)
        self.assertIn("suppliers_page=2", r.data["suppliers"]["next"])
        self.assertEqual(set(r.data["suppliers"]["results"][0]), {"id", "supplier_name", "country"})

    def test_second_page_and_search(self):
        r = self.get(self.PO, suppliers="true", company_id=self.co, suppliers_page=2)
        self.assertEqual(len(r.data["suppliers"]["results"]), 5)
        self.assertIsNone(r.data["suppliers"]["next"])
        r = self.get(self.PO, suppliers="true", company_id=self.co, suppliers_search="Supplier 07")
        names = [s["supplier_name"] for s in r.data["suppliers"]["results"]]
        self.assertIn("Supplier 07", names)
        self.assertLess(len(names), 25)

    def test_employees_are_scoped_to_the_users_locations(self):
        r = self.get(self.PO, employees="true", company_id=self.co)
        self.assertEqual([e["employee_id"] for e in r.data["employees"]["results"]], ["PRCEMP1"])

    def test_terms_keep_their_text(self):
        r = self.get(self.PO, terms_and_conditions="true", company_id=self.co)
        self.assertEqual(r.data["terms_and_conditions"]["results"][0]["terms_and_conditions"], "Pay in 30 days")

    def test_list_flag_without_company_is_a_400(self):
        r = self.get(self.PO, suppliers="true")
        self.assertEqual(r.status_code, 400, r.data)

    def test_requisition_lines_need_their_source(self):
        r = self.get(self.PO, requisition_lines="true", company_id=self.co, po_creation_type="from_requisition")
        self.assertNotIn("requisition_lines", r.data)

    # ── every endpoint answers its flags with pages ───────────────────────────

    ENDPOINTS = {
        "/api/procurement/utils/po/utils/": [
            "terms_and_conditions", "suppliers", "employees", "currencies", "raised_for_po",
            "requisitions", "rfq", "items", "uom",
        ],
        "/api/procurement/utils/requisition-raised-for-po/utils/": ["requisitions"],
        "/api/procurement/utils/rfq/utils/": [
            "suppliers", "raised_requisitions_for_po", "purchase_orders", "terms_and_conditions",
        ],
        "/api/procurement/utils/supplier-quotation/utils/": [
            "terms_and_conditions", "currencies", "rfqs", "suppliers",
        ],
        "/api/procurement/utils/comparision-cs/utils/": ["request_for_quotations"],
        "/api/procurement/utils/supplier-quotation-line-item/utils/": [],
        "/api/procurement/terms-and-conditions/utility-informations/": ["suppliers"],
        "/api/procurement/debit-note/utils/": ["grn", "suppliers"],
        "/api/procurement/procurement-accounting-config/utils/": ["accounts", "journal"],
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

    def test_accounts_without_config_return_the_placeholder_page(self):
        r = self.get("/api/procurement/procurement-accounting-config/utils/", accounts="true", company_id=self.co)
        self.assertEqual(r.data["accounts"]["results"][0]["id"], "-1")
