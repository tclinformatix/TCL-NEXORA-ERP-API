"""
Inventory ``utils`` endpoints on the MetadataBuilder contract.

Every inventory utils endpoint answers:
  * ``?static=true``      -> choices + ``companies`` only.
  * ``?<key>=true``       -> ``{"count", "next", "results"}`` for that key alone,
                             paged by ``<key>_page`` (20 a page) and searched.
  * a list flag without ``company_id`` -> 400 (not a 500, not a silent empty list).
"""
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from rest_framework.request import Request

from inventory_management.models import Item, UnitOfMeasure
from system_manager.utils.metadata_builder import MetadataBuilder

from .test_grn_workflow import GRNWorkflowBase

BASE = "/api/inventory-management"


def _is_page(block):
    return isinstance(block, dict) and {"count", "next", "results"} <= set(block)


class InventoryUtilsMetadataTests(GRNWorkflowBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # 25 extra units -> 26 in all, so the uom list spans two pages.
        UnitOfMeasure.objects.bulk_create([
            UnitOfMeasure(company=cls.company, name=f"Unit {i:02d}", symbol=f"u{i:02d}")
            for i in range(25)
        ])

    def setUp(self):
        super().setUp()
        patcher = patch(
            "system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_location",
            return_value=(None, []),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, path, **params):
        return self.client.get(f"{BASE}/{path}", params)

    @property
    def co(self):
        return str(self.company.pk)

    # ── contract on one endpoint, in depth ────────────────────────────────────

    def test_static_returns_only_choices_and_companies(self):
        r = self.get("uom-conversion/utils/", static="true")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(
            set(r.data),
            {"conversion_type", "variable_types", "operator_types", "allowed_functions", "companies"},
        )
        self.assertEqual(r.data["companies"][0]["id"], self.co)

    def test_list_flag_returns_a_page_and_nothing_else(self):
        r = self.get("uom-conversion/utils/", uom="true", company_id=self.co)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(set(r.data), {"uom"})
        self.assertEqual(r.data["uom"]["count"], 26)
        self.assertEqual(len(r.data["uom"]["results"]), 20)
        self.assertIn("uom_page=2", r.data["uom"]["next"])

    def test_second_page_holds_the_rest(self):
        r = self.get("uom-conversion/utils/", uom="true", company_id=self.co, uom_page=2)
        self.assertEqual(len(r.data["uom"]["results"]), 6)
        self.assertIsNone(r.data["uom"]["next"])

    def test_search_narrows_the_list(self):
        r = self.get("uom-conversion/utils/", uom="true", company_id=self.co, uom_search="Pieces")
        self.assertEqual(r.data["uom"]["count"], 1)
        self.assertEqual(r.data["uom"]["results"][0]["symbol"], "pcs")

    def test_list_flag_without_company_is_a_400(self):
        r = self.get("uom-conversion/utils/", uom="true")
        self.assertEqual(r.status_code, 400, r.data)

    def test_nothing_asked_nothing_returned(self):
        r = self.get("uom-conversion/utils/", company_id=self.co)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, {})

    # ── every endpoint answers its flags with pages ───────────────────────────

    ENDPOINTS = {
        "uom/utils/": [],
        "item-category/utils/": ["accounts", "item_categories", "item_sub_categories"],
        "item-subcategory/utils/": ["item_categories", "item_sub_categories"],
        "item/utils/": ["categories", "sub_categories", "uom", "tax_codes", "warehouse", "supplier"],
        "item-analytics/utils/": [],
        "batch/utils/": ["items"],
        "serial/utils/": ["items"],
        "warehouse/utils/": ["projects", "cost_centers"],
        "bin-location/utils/": ["warehouse"],
        "stock/balance/utils/": ["warehouses", "items"],
        "stock/ledger/utils/": ["warehouses", "items", "grns"],
        "stock/analytics/utils/": ["warehouses"],
        "quality-control/qc/utils/": ["grn"],
        "receiving/grn/utils/": ["purchase_orders", "warehouse", "currency", "requisitions_general"],
        "issue/material-issue/utils/": ["uom", "projects", "items", "batch"],
        "transfer/stock-transfer/utils/": ["warehouses", "items", "uom", "bin_location", "batch"],
        "adjustment/stock-adjustment/utils/": ["uom", "items", "warehouses", "cost_centers", "bin_location", "batch"],
        "adjustment/physical-count/utils/": ["warehouses", "items", "cost_center"],
        "adjustment/reason-account/utils/": ["accounts"],
        "opening/opening-stock/utils/": ["uom", "item", "cost_centers", "projects", "accounts", "bins", "batch"],
        "gl-reconciliation/reconciliation/utils/": ["periods", "warehouses", "cost_centers"],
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

    # ── behaviour carried over from the old endpoints ─────────────────────────

    def test_item_sub_categories_follow_the_category(self):
        r = self.get("item/utils/", sub_categories="true", company_id=self.co,
                     category_id=str(self.category.pk))
        self.assertEqual([s["id"] for s in r.data["sub_categories"]["results"]], [self.sub_category.pk])

    def test_grn_utils_lists_receivable_purchase_orders(self):
        r = self.get("receiving/grn/utils/", purchase_orders="true", company_id=self.co, purchase_orders_search="GRN-PO")
        self.assertEqual([p["po_no"] for p in r.data["purchase_orders"]["results"]], ["GRN-PO-TEST-001"])

    def test_grn_utils_keeps_po_lines_as_a_plain_list(self):
        r = self.get("receiving/grn/utils/", po_lines="true", company_id=self.co, po_id=str(self.po.pk))
        self.assertIsInstance(r.data["po_lines"], list)
        self.assertEqual(len(r.data["po_lines"]), 1)
        self.assertEqual(r.data["po_header"]["po_no"], "GRN-PO-TEST-001")

    def test_items_search_uses_item_search(self):
        Item.objects.create(company=self.company, sku="ZZ-1", sub_category=self.sub_category,
                            name="Zebra bolt", base_uom=self.uom, purchase_uom=self.uom, sale_uom=self.uom)
        r = self.get("batch/utils/", items="true", company_id=self.co, item_search="zebra")
        self.assertEqual([i["sku"] for i in r.data["items"]["results"]], ["ZZ-1"])


class AddRowsTests(SimpleTestCase):
    """``add_rows`` pages a Python list with the same envelope as ``add_queryset``."""

    def builder(self, **params):
        request = Request(RequestFactory().get("/x/", params))
        return MetadataBuilder(request, user_locations=[])

    def test_pages_and_next(self):
        b = self.builder()
        b.add_rows("rows", [{"name": f"r{i}"} for i in range(45)])
        self.assertEqual(b.data["rows"]["count"], 45)
        self.assertEqual(len(b.data["rows"]["results"]), 20)
        self.assertIn("rows_page=2", b.data["rows"]["next"])

    def test_last_page(self):
        b = self.builder(rows_page="3")
        b.add_rows("rows", [{"name": f"r{i}"} for i in range(45)])
        self.assertEqual(len(b.data["rows"]["results"]), 5)
        self.assertIsNone(b.data["rows"]["next"])

    def test_search_every_word(self):
        b = self.builder(rows_search="red bolt")
        b.add_rows("rows", [{"name": "Red bolt"}, {"name": "Red nut"}, {"name": "bolt"}],
                   search_fields=["name"])
        self.assertEqual(b.data["rows"]["results"], [{"name": "Red bolt"}])

    def test_bad_page_falls_back_to_one(self):
        b = self.builder(rows_page="abc")
        b.add_rows("rows", [{"name": "a"}])
        self.assertEqual(b.data["rows"]["results"], [{"name": "a"}])
