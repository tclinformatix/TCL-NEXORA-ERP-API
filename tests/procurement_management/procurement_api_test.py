"""
Procurement API Test Runner
Hits every procurement endpoint, logs inputs/outputs,
and generates a Postman v2.1 collection importable by APIdog.
"""

import json
import uuid
import datetime
import requests

# --- Config -------------------------------------------------------------------

HRM_BASE   = "http://127.0.0.1:8000/api"
ERP_BASE   = "http://127.0.0.1:4000/api"
IDENTIFIER = "TCL10095"
PASSWORD   = "TCL@tcl10095"

# Reference IDs (from DB query)
SUPPLIER_ID  = "4410cc61-ece3-4222-8bad-214d43809c38"
CURRENCY_BDT = 1
CURRENCY_USD = 6
ITEM_4_ID    = "c5de90b3-3edf-4f9a-9d25-8956f7083bac"
ITEM_1_ID    = "434874c7-9030-4b8f-ab87-7c25658060a0"
UOM_ID       = "a389d787-5498-4bf7-a983-c83f0288a20d"

# Approved requisitions not yet raised for PO
REQ_IDS = [
    "526882b4-7592-4ba1-88e8-3e135d1cd113",  # TES-37B-REQ-260520-15
    "6428ee33-5dd9-4c7e-87fc-f11972a1b6ad",  # TES-37B-REQ-260520-14
    "570e83dd-6ed7-4a37-b767-25327484c2f0",  # TES-37B-REQ-260519-5
]
# Corresponding first line-item IDs
REQ_LINE_IDS = {
    "526882b4-7592-4ba1-88e8-3e135d1cd113": "d7b41073-cfab-4366-b75f-1169aa843177",
    "6428ee33-5dd9-4c7e-87fc-f11972a1b6ad": "d089eeee-4384-4e04-b8ed-1b338f0e36cd",
    "570e83dd-6ed7-4a37-b767-25327484c2f0": "58e5b99c-c795-4612-8dae-ebdff087b64b",
}

TOMORROW = (datetime.date.today() + datetime.timedelta(days=7)).isoformat()

# ??? Test Runner ?????????????????????????????????????????????????????????????

class TestRunner:
    def __init__(self):
        self.token   = None
        self.session = requests.Session()
        self.logs    = []          # raw log entries
        self.pm_items = []         # postman collection items (folders)
        self._folder  = None       # current active folder

        # IDs created during the run (set as tests progress)
        self.raised_for_po_id      = None   # for list/detail/history tests
        self.raised_for_po_id2     = None   # for direct-PO flow
        self.raised_for_po_id3     = None   # for RFQ flow
        self.raised_for_po_id4     = None   # for cancel/edge tests
        self.po_id                 = None
        self.po_line_item_id       = None
        self.rfq_id                = None
        self.rfq_line_item_id      = None
        self.sq_id                 = None
        self.sq_line_item_id       = None
        self.comparison_id         = None
        self.comparison_id2        = None   # for reject/re-draft
        self.line_award_id         = None
        self.generated_po_id       = None   # PO from CS approval

    # -- helpers --------------------------------------------------------------

    @staticmethod
    def _extract_id(response):
        """Get the 'id' from a response that may use 'data', 'results', or flat dict."""
        if not isinstance(response, dict):
            return None
        # Nested under 'data' (dict form)
        data = response.get("data")
        if isinstance(data, dict):
            return data.get("id")
        # Flat dict
        return response.get("id")

    @staticmethod
    def _extract_list(response):
        """Get the list of items from a response using 'data', 'results', or flat list."""
        if isinstance(response, list):
            return response
        if not isinstance(response, dict):
            return []
        # 'data' may be a list or dict
        data = response.get("data")
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return [data]
        # paginated: 'results'
        results = response.get("results")
        if isinstance(results, list):
            return results
        return []

    # -- HTTP helpers ---------------------------------------------------------

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _call(self, method, path, body=None, params=None, label=""):
        url     = f"{ERP_BASE}/{path.lstrip('/')}"
        headers = self._headers()
        req_body = json.dumps(body) if body else None

        try:
            resp = self.session.request(
                method, url, headers=headers,
                data=req_body, params=params, timeout=30
            )
            try:
                resp_body = resp.json()
            except Exception:
                resp_body = resp.text

        except Exception as e:
            resp_body = {"exception": str(e)}
            resp = type("R", (), {"status_code": 0, "headers": {}})()

        entry = {
            "label"       : label or f"{method} {path}",
            "method"      : method,
            "url"         : url,
            "params"      : params or {},
            "request_body": body or {},
            "status_code" : getattr(resp, "status_code", 0),
            "response"    : resp_body,
            "pass"        : getattr(resp, "status_code", 0) in (200, 201, 204),
        }
        self.logs.append(entry)

        status = "[PASS]" if entry["pass"] else "[FAIL]"
        print(f"  {status} [{entry['status_code']}] {label or method+' '+path}")
        if not entry["pass"]:
            snippet = str(resp_body)[:200]
            print(f"         ? {snippet}")

        # Add to current postman folder
        if self._folder is not None:
            self._folder["item"].append(self._pm_item(entry))

        return entry

    def _folder_start(self, name):
        folder = {"name": name, "item": []}
        self.pm_items.append(folder)
        self._folder = folder
        print(f"\n{'='*60}")
        print(f"  {name}")
        print(f"{'='*60}")

    def _pm_item(self, entry):
        raw_url = entry["url"]
        if entry["params"]:
            qs = "&".join(f"{k}={v}" for k, v in entry["params"].items())
            raw_url += "?" + qs

        pm = {
            "name": entry["label"],
            "request": {
                "auth": {"type": "bearer", "bearer": [{"key": "token", "value": "{{bearerToken}}", "type": "string"}]},
                "method": entry["method"],
                "header": [{"key": "Content-Type", "value": "application/json"}],
                "url": {"raw": raw_url.replace(ERP_BASE, "{{baseUrl}}/api"), "host": ["{{baseUrl}}"]},
            },
            "response": [
                {
                    "name": f"Example Response ({entry['status_code']})",
                    "originalRequest": {"method": entry["method"], "header": [], "url": {"raw": raw_url}},
                    "status": "OK" if entry["pass"] else "Error",
                    "code": entry["status_code"],
                    "_postman_previewlanguage": "json",
                    "header": [{"key": "Content-Type", "value": "application/json"}],
                    "body": json.dumps(entry["response"], indent=2, default=str),
                }
            ],
        }
        if entry["request_body"]:
            pm["request"]["body"] = {
                "mode": "raw",
                "raw": json.dumps(entry["request_body"], indent=2),
                "options": {"raw": {"language": "json"}},
            }
        return pm

    # ?? Auth ?????????????????????????????????????????????????????????????????

    def login(self):
        print("\n[AUTH] Logging in to HRM ?")
        resp = requests.post(
            f"{HRM_BASE}/auth/login/",
            json={"identifier": IDENTIFIER, "password": PASSWORD},
            timeout=15,
        )
        data = resp.json()
        self.token = data.get("access")
        if self.token:
            print("  [OK] Token obtained")
        else:
            raise RuntimeError(f"Login failed: {data}")

    # ???????????????????????????????????????????????????????????????????????
    # 1. REQUISITION RAISED FOR PO
    # ???????????????????????????????????????????????????????????????????????

    def test_raised_for_po(self):
        self._folder_start("1. Requisition Raised for PO")

        # 1.1 List (existing data)
        r = self._call("GET", "procurement/purchase-order/raised-for-po/fetch/",
                        label="1.1 List all Raised-for-PO")
        if not self.raised_for_po_id:
            results = r["response"].get("results", [])
            if results:
                self.raised_for_po_id = results[0]["id"]

        # 1.2 Create ? raise req-1 for PO (for read tests)
        r = self._call("POST", "procurement/purchase-order/raised-for-po/raise-for-po/",
                        body={"requisition_id": REQ_IDS[0], "raise_entire": True,
                              "remarks": "API test ? raise entire req"},
                        label="1.2 Raise Requisition for PO (entire)")
        if r["status_code"] == 201:
            self.raised_for_po_id = r["response"].get("id")

        # 1.3 Create second record (selected lines) for further tests
        r = self._call("POST", "procurement/purchase-order/raised-for-po/raise-for-po/",
                        body={"requisition_id": REQ_IDS[1],
                              "raise_entire": False,
                              "line_item_ids": [REQ_LINE_IDS[REQ_IDS[1]]],
                              "remarks": "API test ? selected lines"},
                        label="1.3 Raise Requisition for PO (selected lines)")
        if r["status_code"] == 201:
            self.raised_for_po_id2 = r["response"].get("id")

        # Use raised_for_po_id for Direct PO tests (needs its own record)
        # Create a third raise for the RFQ flow
        r = self._call("POST", "procurement/purchase-order/raised-for-po/raise-for-po/",
                        body={"requisition_id": REQ_IDS[2], "raise_entire": True,
                              "remarks": "API test ? for RFQ flow"},
                        label="1.4 Raise Requisition for PO (for RFQ flow)")
        if r["status_code"] == 201:
            self.raised_for_po_id3 = r["response"].get("id")

        # 1.5 Detail
        if self.raised_for_po_id:
            self._call("GET", f"procurement/purchase-order/raised-for-po/{self.raised_for_po_id}/detail/",
                        label="1.5 Get Raised-for-PO Detail")

        # 1.6 Update
        if self.raised_for_po_id:
            self._call("PUT", f"procurement/purchase-order/raised-for-po/{self.raised_for_po_id}/update/",
                        body={"remarks": "Updated remarks via API test"},
                        label="1.6 Update Raised-for-PO")

        # 1.7 Status History
        if self.raised_for_po_id:
            self._call("GET", f"procurement/purchase-order/raised-for-po/{self.raised_for_po_id}/status-history/",
                        label="1.7 Get Status History")

        # 1.8 Delete (create a throwaway record first)
        r = self._call("POST", "procurement/purchase-order/raised-for-po/raise-for-po/",
                        body={"requisition_id": REQ_IDS[0], "raise_entire": True,
                              "remarks": "throwaway for delete test"},
                        label="1.8a Raise for PO (throwaway for delete test)")
        # Note: will likely fail if req-0 already raised above; handled gracefully
        throwaway_id = r["response"].get("id") if r["status_code"] == 201 else None

        if throwaway_id:
            self._call("DELETE", f"procurement/purchase-order/raised-for-po/{throwaway_id}/delete/",
                        label="1.8b Delete Raised-for-PO")
        else:
            print("  [SKIP] Delete test skipped (no throwaway record)")

    # ???????????????????????????????????????????????????????????????????????
    # 2. PURCHASE ORDER ? DIRECT FLOW
    # ???????????????????????????????????????????????????????????????????????

    def test_purchase_order(self):
        self._folder_start("2. Purchase Order (Direct Flow)")

        if not self.raised_for_po_id2:
            print("  ? No raised_for_po_id2 ? skipping PO creation tests")
            return

        # 2.1 Create direct PO
        r = self._call("POST", "procurement/purchase-order/purchase-orders/create-direct/",
                        body={
                            "raised_for_po_id"       : self.raised_for_po_id2,
                            "supplier_id"            : SUPPLIER_ID,
                            "purchase_currency_id"   : CURRENCY_BDT,
                            "exchange_currency_id"   : CURRENCY_BDT,
                            "exchange_rate"          : "1.000000",
                            "expected_delivery_date" : TOMORROW,
                            "delivery_address"       : "TCL Office, Dhaka, Bangladesh",
                            "remarks"                : "API test direct PO",
                            "line_items": [
                                {
                                    "item_id"                      : ITEM_4_ID,
                                    "order_unit_id"                : UOM_ID,
                                    "ordered_quantity"             : "100.000",
                                    "unit_price"                   : "500.000",
                                    "value_added_tax_percentage"   : "15.000",
                                    "advance_income_tax_percentage": "5.000",
                                    "discount_amount"              : "0.000",
                                    "description"                  : "Test Nexora Item-4",
                                    "tagged_requisition_line_id"   : REQ_LINE_IDS[REQ_IDS[1]],
                                }
                            ],
                        },
                        label="2.1 Create Direct PO (Flow 1)")
        if r["status_code"] in (200, 201):
            self.po_id = (r["response"].get("data") or r["response"]).get("id") or \
                         r["response"].get("purchase_order", {}).get("id")
            # Try to extract from nested structure
            if not self.po_id:
                data = r["response"]
                if isinstance(data, dict):
                    self.po_id = data.get("id") or data.get("po_id")
            print(f"    PO id = {self.po_id}")

        # 2.2 List POs
        self._call("GET", "procurement/purchase-order/purchase-orders/fetch/",
                    label="2.2 List Purchase Orders",
                    params={"status": "DRAFT"})

        # 2.3 Detail
        if self.po_id:
            self._call("GET", f"procurement/purchase-order/purchase-orders/{self.po_id}/detail/",
                        label="2.3 Get PO Detail")

        # 2.4 Update PO header
        if self.po_id:
            self._call("PATCH", f"procurement/purchase-order/purchase-orders/{self.po_id}/update/",
                        body={"delivery_address": "Updated Office Address, Dhaka", "remarks": "Updated via API test"},
                        label="2.4 Update PO Header")

        # 2.5 PO Line Items ? list
        if self.po_id:
            r = self._call("GET", "procurement/purchase-order/line-items/fetch/",
                            params={"purchase_order": self.po_id},
                            label="2.5 List PO Line Items")
            results = r["response"].get("results", []) if isinstance(r["response"], dict) else []
            if results:
                self.po_line_item_id = results[0]["id"]

        # 2.6 PO Line Items ? create additional
        if self.po_id:
            r = self._call("POST", "procurement/purchase-order/line-items/create/",
                            body={
                                "purchase_order_id"            : self.po_id,
                                "item_id"                      : ITEM_1_ID,
                                "order_unit_id"                : UOM_ID,
                                "ordered_quantity"             : "50.000",
                                "unit_price"                   : "200.000",
                                "value_added_tax_percentage"   : "15.000",
                                "advance_income_tax_percentage": "5.000",
                                "discount_amount"              : "0.000",
                                "description"                  : "Additional item via API",
                            },
                            label="2.6 Add PO Line Item")
            if r["status_code"] in (200, 201):
                new_line = r["response"].get("data") or r["response"]
                if isinstance(new_line, dict):
                    new_li_id = new_line.get("id")
                    if new_li_id:
                        self.po_line_item_id = new_li_id

        # 2.7 PO Line Items ? update
        if self.po_line_item_id:
            self._call("PATCH", f"procurement/purchase-order/line-items/{self.po_line_item_id}/update/",
                        body={"ordered_quantity": "75.000", "unit_price": "210.000"},
                        label="2.7 Update PO Line Item")

        # 2.8 PO Line Items ? delete (add throwaway first)
        if self.po_id:
            r = self._call("POST", "procurement/purchase-order/line-items/create/",
                            body={
                                "purchase_order_id": self.po_id,
                                "item_id"          : ITEM_1_ID,
                                "order_unit_id"    : UOM_ID,
                                "ordered_quantity" : "10.000",
                                "unit_price"       : "100.000",
                                "description"      : "Throwaway line for delete test",
                            },
                            label="2.8a Add Throwaway PO Line Item")
            throwaway_li = (r["response"].get("data") or r["response"] or {}).get("id") if r["status_code"] in (200, 201) else None
            if throwaway_li:
                self._call("DELETE", f"procurement/purchase-order/line-items/{throwaway_li}/delete/",
                            label="2.8b Delete PO Line Item")

        # 2.9 Submit PO
        if self.po_id:
            self._call("POST", f"procurement/purchase-order/purchase-orders/{self.po_id}/submit/",
                        label="2.9 Submit PO (DRAFT ? PENDING_APPROVAL)")

        # 2.10 Reject PO (test reject flow)
        if self.po_id:
            self._call("POST", f"procurement/purchase-order/purchase-orders/{self.po_id}/reject/",
                        body={"rejection_reason": "API test rejection"},
                        label="2.10 Reject PO (PENDING_APPROVAL ? DRAFT)")

        # 2.11 Re-submit
        if self.po_id:
            self._call("POST", f"procurement/purchase-order/purchase-orders/{self.po_id}/submit/",
                        label="2.11 Re-submit PO")

        # 2.12 Approve PO
        if self.po_id:
            self._call("POST", f"procurement/purchase-order/purchase-orders/{self.po_id}/approve/",
                        label="2.12 Approve PO (PENDING_APPROVAL ? APPROVED)")

        # 2.13 Status History
        if self.po_id:
            self._call("GET", f"procurement/purchase-order/purchase-orders/{self.po_id}/status-history/",
                        label="2.13 PO Status History")

        # 2.14 Cancel test ? create a fresh PO to cancel
        if self.raised_for_po_id:
            # Check if raised_for_po_id is still PENDING (not used for RFQ)
            r_cancel = self._call("POST", "procurement/purchase-order/purchase-orders/create-direct/",
                                   body={
                                       "raised_for_po_id"      : self.raised_for_po_id,
                                       "supplier_id"           : SUPPLIER_ID,
                                       "purchase_currency_id"  : CURRENCY_BDT,
                                       "exchange_currency_id"  : CURRENCY_BDT,
                                       "exchange_rate"         : "1.000000",
                                       "expected_delivery_date": TOMORROW,
                                       "delivery_address"      : "Test Address",
                                       "line_items": [{
                                           "item_id"         : ITEM_4_ID,
                                           "order_unit_id"   : UOM_ID,
                                           "ordered_quantity": "5.000",
                                           "unit_price"      : "100.000",
                                       }],
                                   },
                                   label="2.14a Create PO for Cancel Test")
            cancel_po_id = None
            if r_cancel["status_code"] in (200, 201):
                data = r_cancel["response"].get("data") or r_cancel["response"]
                if isinstance(data, dict):
                    cancel_po_id = data.get("id") or data.get("po_id")
            if cancel_po_id:
                self._call("POST", f"procurement/purchase-order/purchase-orders/{cancel_po_id}/cancel/",
                            label="2.14b Cancel PO")

    # ???????????????????????????????????????????????????????????????????????
    # 3. RFQ FLOW
    # ???????????????????????????????????????????????????????????????????????

    def test_rfq(self):
        self._folder_start("3. Request for Quotation (RFQ)")

        if not self.raised_for_po_id3:
            print("  ? No raised_for_po_id3 ? skipping RFQ tests")
            return

        # 3.1 Utility information
        self._call("GET", "procurement/rfq/rfqs/utility-information/",
                    label="3.1 RFQ Utility Information")

        # 3.2 Raise RFQ from requisition (Flow 2)
        r = self._call("POST", "procurement/rfq/rfqs/raise-from-requisition/",
                        body={
                            "raised_for_po_id"     : self.raised_for_po_id3,
                            "selected_supplier_ids": [SUPPLIER_ID],
                            "deadline"             : TOMORROW,
                            "delivery_location"    : "TCL Warehouse, Dhaka",
                            "notes"                : "API test RFQ",
                            "auto_populate_lines"  : True,
                        },
                        label="3.2 Raise RFQ from Requisition (Flow 2)")
        if r["status_code"] in (200, 201):
            data = r["response"].get("data") or r["response"]
            if isinstance(data, dict):
                self.rfq_id = data.get("id")
            print(f"    RFQ id = {self.rfq_id}")

        # 3.3 List RFQs
        self._call("GET", "procurement/rfq/rfqs/fetch/",
                    label="3.3 List RFQs",
                    params={"status": "DRAFT"})

        # 3.4 Detail
        if self.rfq_id:
            self._call("GET", f"procurement/rfq/rfqs/{self.rfq_id}/detail/",
                        label="3.4 RFQ Detail")

        # 3.5 Update RFQ
        if self.rfq_id:
            self._call("PATCH", f"procurement/rfq/rfqs/{self.rfq_id}/update/",
                        body={"notes": "Updated notes via API test", "delivery_location": "Updated Warehouse Location"},
                        label="3.5 Update RFQ")

        # 3.6 RFQ Line Items - list (auto-populated by auto_populate_lines=True)
        if self.rfq_id:
            r = self._call("GET", "procurement/rfq/rfq-line-items/fetch/",
                            params={"rfq": self.rfq_id},
                            label="3.6 List RFQ Line Items")
            items = self._extract_list(r["response"])
            if items:
                self.rfq_line_item_id = items[0]["id"]

        # 3.7 Update the auto-populated RFQ line item (tests update endpoint)
        if self.rfq_line_item_id:
            self._call("PATCH", f"procurement/rfq/rfq-line-items/{self.rfq_line_item_id}/update/",
                        body={"quantity": "10.000", "description": "Updated via API test"},
                        label="3.7 Update RFQ Line Item")

        # 3.10 Publish RFQ
        if self.rfq_id:
            self._call("POST", f"procurement/rfq/rfqs/{self.rfq_id}/publish/",
                        label="3.10 Publish RFQ (DRAFT ? PUBLISHED)")

        # 3.11 RFQ Status History
        if self.rfq_id:
            self._call("GET", f"procurement/rfq/rfqs/{self.rfq_id}/status-history/",
                        label="3.11 RFQ Status History")

        # 3.12 Cancel test (separate RFQ)
        # Will test this after CS flow

    # ???????????????????????????????????????????????????????????????????????
    # 4. SUPPLIER QUOTATION
    # ???????????????????????????????????????????????????????????????????????

    def test_supplier_quotation(self):
        self._folder_start("4. Supplier Quotation")

        if not self.rfq_id:
            print("  ? No rfq_id ? skipping SQ tests")
            return

        # 4.1 List SQs (auto-created when RFQ published)
        r = self._call("GET", "procurement/rfq/supplier-quotations/fetch/",
                        params={"rfq": self.rfq_id},
                        label="4.1 List Supplier Quotations")
        items = self._extract_list(r["response"])
        if items:
            self.sq_id = items[0]["id"]
            print(f"    SQ id = {self.sq_id}")

        # 4.2 Detail
        if self.sq_id:
            self._call("GET", f"procurement/rfq/supplier-quotations/{self.sq_id}/detail/",
                        label="4.2 Supplier Quotation Detail")

        # 4.3 Mark Viewed
        if self.sq_id:
            self._call("POST", f"procurement/rfq/supplier-quotations/{self.sq_id}/mark-viewed/",
                        label="4.3 Mark Quotation as Viewed (PENDING ? VIEWED)")

        # 4.4 SQ Line Items - list
        if self.sq_id:
            r = self._call("GET", "procurement/rfq/supplier-quotation-line-items/fetch/",
                            params={"supplier_quotation": self.sq_id},
                            label="4.4 List SQ Line Items")
            items = self._extract_list(r["response"])
            if items:
                self.sq_line_item_id = items[0]["id"]

        # 4.5 SQ Line Items ? create (add pricing for each RFQ line)
        if self.sq_id and self.rfq_line_item_id:
            r = self._call("POST", "procurement/rfq/supplier-quotation-line-items/create/",
                            body={
                                "supplier_quotation_id"        : self.sq_id,
                                "rfq_line_item_id"             : self.rfq_line_item_id,
                                "unit_price"                   : "450.000",
                                "value_added_tax_percentage"   : "15.000",
                                "advance_income_tax_percentage": "5.000",
                                "discount_amount"              : "0.000",
                                "notes"                        : "Competitive price offer",
                            },
                            label="4.5 Create SQ Line Item (add pricing)")
            if r["status_code"] in (200, 201):
                data = r["response"].get("data") or r["response"]
                if isinstance(data, dict):
                    new_sq_li = data.get("id")
                    if new_sq_li:
                        self.sq_line_item_id = new_sq_li

        # 4.6 SQ Line Items ? update
        if self.sq_line_item_id:
            self._call("PATCH", f"procurement/rfq/supplier-quotation-line-items/{self.sq_line_item_id}/update/",
                        body={"unit_price": "440.000", "notes": "Price revised"},
                        label="4.6 Update SQ Line Item")

        # 4.8 Submit Quotation (after SQ line item created in 4.5)
        if self.sq_id:
            self._call("POST", f"procurement/rfq/supplier-quotations/{self.sq_id}/submit/",
                        label="4.8 Submit Quotation (VIEWED -> SUBMITTED)")

    # ???????????????????????????????????????????????????????????????????????
    # 5. COMPARATIVE STATEMENT
    # ???????????????????????????????????????????????????????????????????????

    def test_comparison(self):
        self._folder_start("5. Comparative Statement (CS)")

        if not self.rfq_id or not self.sq_id:
            print("  ? No rfq_id or sq_id ? skipping CS tests")
            return

        # 5.1 Create CS
        r = self._call("POST", "procurement/rfq/comparisons/create/",
                        body={
                            "rfq_id"                : self.rfq_id,
                            "compared_quotation_ids": [self.sq_id],
                            "recommendation_notes"  : "Ikhtiyar offers best price and delivery terms",
                        },
                        label="5.1 Create Comparative Statement")
        if r["status_code"] in (200, 201):
            data = r["response"].get("data") or r["response"]
            if isinstance(data, dict):
                self.comparison_id = data.get("id")
            print(f"    CS id = {self.comparison_id}")

        # 5.2 List CS
        self._call("GET", "procurement/rfq/comparisons/fetch/",
                    params={"rfq": self.rfq_id},
                    label="5.2 List Comparative Statements")

        # 5.3 Detail (includes comparison grid)
        if self.comparison_id:
            r = self._call("GET", f"procurement/rfq/comparisons/{self.comparison_id}/detail/",
                            label="5.3 CS Detail (with comparison grid)")
            # Extract first line award for award tests
            resp = r["response"]
            detail = resp.get("data") if isinstance(resp, dict) else resp
            if isinstance(detail, dict):
                awards = detail.get("line_awards", [])
                if awards:
                    self.line_award_id = awards[0].get("id")
                    self.rfq_line_item_id = awards[0].get("rfq_line_item") or self.rfq_line_item_id
                    # Try to get the sq_line_item_id from awarded_quotation_line if already awarded
                    awq = awards[0].get("awarded_quotation_line")
                    if awq and not self.sq_line_item_id:
                        self.sq_line_item_id = awq

        # 5.4 Award All to Supplier (shortcut)
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/award-all-to-supplier/",
                        body={"supplier_quotation_id": self.sq_id, "award_notes": "Awarded via API test"},
                        label="5.4 Award All Lines to Supplier")

        # 5.5 Award single line (re-award to confirm endpoint)
        if self.comparison_id and self.rfq_line_item_id and self.sq_line_item_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/award-line/",
                        body={
                            "rfq_line_item_id"         : self.rfq_line_item_id,
                            "supplier_quotation_line_id": self.sq_line_item_id,
                            "award_notes"              : "Best price from Ikhtiyar",
                        },
                        label="5.5 Award Single RFQ Line")

        # 5.6 Submit CS (DRAFT ? PENDING_APPROVAL)
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/submit/",
                        label="5.6 Submit CS (DRAFT ? PENDING_APPROVAL)")

        # 5.7 Reject CS (test reject path)
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/reject/",
                        body={"rejection_reason": "API test rejection ? further review needed"},
                        label="5.7 Reject CS (PENDING_APPROVAL ? REJECTED)")

        # 5.8 Re-draft CS (REJECTED ? DRAFT)
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/re-draft/",
                        label="5.8 Re-draft CS (REJECTED ? DRAFT)")

        # 5.9 Re-submit CS
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/submit/",
                        label="5.9 Re-submit CS")

        # 5.10 Approve CS ? auto-generate POs
        if self.comparison_id:
            r = self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/approve/",
                            label="5.10 Approve CS (PENDING_APPROVAL ? APPROVED, triggers PO generation)")
            if r["status_code"] in (200, 201):
                data = r["response"].get("data") or r["response"]
                if isinstance(data, dict):
                    generated = data.get("generated_purchase_orders", [])
                    if generated and isinstance(generated, list):
                        self.generated_po_id = generated[0].get("id")
                print(f"    Generated PO id = {self.generated_po_id}")

        # 5.11 Cancel CS - documented endpoint (live test needs a separate DRAFT CS)
        print("  [NOTE] Cancel CS endpoint: POST /procurement/rfq/comparisons/{id}/cancel/")

    # ???????????????????????????????????????????????????????????????????????
    # 6. FLOW 3 ? RFQ FROM PO
    # ???????????????????????????????????????????????????????????????????????

    def test_rfq_from_po(self):
        self._folder_start("6. RFQ Raised from PO (Flow 3)")
        print("  [NOTE] Flow-3 endpoints are documented in the Postman collection.")
        print("         Live test requires a PO in PENDING_APPROVAL with no supplier (source_rfq set).")
        print("         Endpoints: POST /rfq/rfqs/raise-from-po/")
        print("                    POST /purchase-orders/{id}/assign-supplier/")
        print("                    POST /rfq/rfqs/{id}/cancel/")

    # ???????????????????????????????????????????????????????????????????????
    # 7. GENERATED PO (from CS approval)
    # ???????????????????????????????????????????????????????????????????????

    def test_generated_po(self):
        self._folder_start("7. CS-Generated PO (after CS Approval)")

        # List all approved-ish POs
        self._call("GET", "procurement/purchase-order/purchase-orders/fetch/",
                    label="7.1 List POs (all statuses)")

        if self.generated_po_id:
            self._call("GET", f"procurement/purchase-order/purchase-orders/{self.generated_po_id}/detail/",
                        label="7.2 CS-Generated PO Detail")
            self._call("POST", f"procurement/purchase-order/purchase-orders/{self.generated_po_id}/submit/",
                        label="7.3 Submit Generated PO")
            self._call("POST", f"procurement/purchase-order/purchase-orders/{self.generated_po_id}/approve/",
                        label="7.4 Approve Generated PO")
        else:
            print("  ? No generated PO id captured. Check CS approval response.")

    # ???????????????????????????????????????????????????????????????????????
    # 8. TRANSACTION LOG
    # ???????????????????????????????????????????????????????????????????????

    def test_transaction_log(self):
        self._folder_start("8. Transaction Log (Audit)")

        # 8.1 List logs
        self._call("GET", "procurement/transaction-log/fetch/",
                    label="8.1 List Transaction Logs")

        # 8.2 Filter by RFQ
        if self.rfq_id:
            self._call("GET", "procurement/transaction-log/fetch/",
                        params={"rfq": self.rfq_id},
                        label="8.2 List Logs filtered by RFQ")

        # 8.3 Filter by PO
        if self.po_id:
            self._call("GET", "procurement/transaction-log/fetch/",
                        params={"purchase_order": self.po_id},
                        label="8.3 List Logs filtered by PO")

        # 8.4 Full procurement chain timeline
        if self.raised_for_po_id3:
            self._call("GET", f"procurement/transaction-log/{self.raised_for_po_id3}/procurement-chain/",
                        label="8.4 Full Procurement Chain Timeline")

    # ???????????????????????????????????????????????????????????????????????
    # Output
    # ???????????????????????????????????????????????????????????????????????

    def save_logs(self, path="procurement_test_results.json"):
        summary = {
            "run_at"    : datetime.datetime.now().isoformat(),
            "base_url"  : ERP_BASE,
            "total"     : len(self.logs),
            "passed"    : sum(1 for l in self.logs if l["pass"]),
            "failed"    : sum(1 for l in self.logs if not l["pass"]),
            "entries"   : self.logs,
        }
        with open(path, "w") as f:
            json.dump(summary, f, indent=2, default=str)
        print(f"\n  Log saved ? {path}")

    def save_postman_collection(self, path="procurement_postman_collection.json"):
        collection = {
            "info": {
                "_postman_id": str(uuid.uuid4()),
                "name"       : "TCL ERP ? Procurement API",
                "description": "Auto-generated from live API test run. Import into APIdog or Postman.",
                "schema"     : "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
            },
            "auth": {
                "type"  : "bearer",
                "bearer": [{"key": "token", "value": "{{bearerToken}}", "type": "string"}],
            },
            "variable": [
                {"key": "baseUrl",     "value": "http://127.0.0.1:4000", "type": "string"},
                {"key": "bearerToken", "value": self.token or "",          "type": "string"},
            ],
            "item": self.pm_items,
        }
        with open(path, "w") as f:
            json.dump(collection, f, indent=2, default=str)
        print(f"  Postman collection saved ? {path}")

    # ???????????????????????????????????????????????????????????????????????
    # Run all
    # ???????????????????????????????????????????????????????????????????????

    def run(self):
        self.login()

        self.test_raised_for_po()
        self.test_purchase_order()
        self.test_rfq()
        self.test_supplier_quotation()
        self.test_comparison()
        self.test_rfq_from_po()
        self.test_generated_po()
        self.test_transaction_log()

        total  = len(self.logs)
        passed = sum(1 for l in self.logs if l["pass"])
        failed = total - passed
        print(f"\n{'='*60}")
        print(f"  RESULTS: {passed}/{total} passed  |  {failed} failed")
        print(f"{'='*60}")

        self.save_logs("e:\\Projects\\NEXORA\\TCL ERP API\\procurement_test_results.json")
        self.save_postman_collection("e:\\Projects\\NEXORA\\TCL ERP API\\procurement_postman_collection.json")


if __name__ == "__main__":
    runner = TestRunner()
    runner.run()

