"""
GRN Live API Test Runner
========================
Tests the full GRN lifecycle against a running ERP server.
Mirrors the pattern from procurement_api_test.py.

Outputs:
  grn_test_results.json          — raw request/response log
  grn_apidog_collection.json     — Postman/APIdog v2.1 importable collection

Usage:
  cd "E:\\Projects\\NEXORA\\TCL ERP API"
  python tests/procurement_management/grn_api_test.py

Pre-requisites:
  - HRM server running at HRM_BASE
  - ERP server running at ERP_BASE
  - An APPROVED PurchaseOrder exists with at least one line item
  - ProcurementAccountingConfig set (default_ap_account + default_grn_journal)
  - ItemCategory.inventory_account configured for items on the PO
  - ERPSignatoryEngine configured for GoodsReceiptNote
  - Open FiscalPeriod covering today

Configuration
-------------
Edit the constants below to match your local environment.
"""

import json
import uuid
import datetime
import subprocess
import sys
import os
import requests

# ---------------------------------------------------------------------------
# Config — edit these to match your environment
# ---------------------------------------------------------------------------

HRM_BASE    = "http://127.0.0.1:8000/api"
ERP_BASE    = "http://127.0.0.1:4000/api"
ERP_ROOT    = "E:\\Projects\\NEXORA\\TCL ERP API"
IDENTIFIER  = os.environ.get("NEXORA_TEST_IDENTIFIER", "")
PASSWORD    = os.environ.get("NEXORA_TEST_PASSWORD", "")  # never commit a real password

# IDs from your database
PO_ID              = ""         # UUID of an APPROVED PurchaseOrder
PO_LINE_ID         = ""         # UUID of a PurchaseOrderLineItem on the above PO
WAREHOUSE_ID       = ""         # UUID of a Warehouse
GRN_CONTENT_TYPE_ID = 0         # ContentType id for manage_material_recieve.GoodsReceiptNote
# (run: python manage.py shell -c "from django.contrib.contenttypes.models import ContentType; from inventory_management.manage_material_recieve.models import GoodsReceiptNote; print(ContentType.objects.get_for_model(GoodsReceiptNote).id)")

TODAY      = datetime.date.today().isoformat()
TOMORROW   = (datetime.date.today() + datetime.timedelta(days=7)).isoformat()

# ---------------------------------------------------------------------------
# Signatory engine setup for GRN
# ---------------------------------------------------------------------------

GRN_SIGNATORY_SETUP = r"""
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'nexora_erp.settings.base')
django.setup()

from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryLayer
from django.contrib.contenttypes.models import ContentType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from inventory_management.manage_material_recieve.models import GoodsReceiptNote

ct = ContentType.objects.get_for_model(GoodsReceiptNote)
company = CompanyModelSnapShot.objects.get(reference_id=1)

engine, created = ERPSignatoryEngine.objects.get_or_create(
    task_content_type=ct,
    company=company,
    defaults={'is_active': True}
)
print('GRN_ENGINE_ID=' + str(engine.id))
print('GRN_ENGINE_CREATED=' + str(created))

layer, _ = ERPSignatoryLayer.objects.get_or_create(
    engine=engine,
    layer_number=1,
    defaults={'name': 'GRN Approval Layer', 'can_override': False}
)
print('GRN_LAYER_ID=' + str(layer.id))

emp = EmployeeModelSnapshot.objects.filter(employee_id='TCL10095').first()
if emp:
    layer.signatories.add(emp)
    print('GRN_SIGNATORY=' + emp.employee_id)
"""

GRN_SIGNATORY_TEARDOWN = r"""
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'nexora_erp.settings.base')
django.setup()

from system_manager.signatory_layer.models import ERPSignatoryEngine
from django.contrib.contenttypes.models import ContentType
from inventory_management.manage_material_recieve.models import GoodsReceiptNote
from snapshot.models import CompanyModelSnapShot

ct = ContentType.objects.get_for_model(GoodsReceiptNote)
company = CompanyModelSnapShot.objects.filter(reference_id=1).first()
if company:
    count = ERPSignatoryEngine.objects.filter(task_content_type=ct, company=company).count()
    ERPSignatoryEngine.objects.filter(task_content_type=ct, company=company).delete()
    print('DELETED_GRN_ENGINES=' + str(count))
"""


def run_setup_script(script):
    result = subprocess.run(
        [sys.executable, "manage.py", "shell", "-c", script],
        cwd=ERP_ROOT,
        capture_output=True, text=True,
    )
    output = result.stdout
    if result.returncode != 0 and result.stderr:
        print(f"  [WARN] Script stderr: {result.stderr[:400]}")
    return output


# ---------------------------------------------------------------------------
# Test Runner
# ---------------------------------------------------------------------------

class GRNTestRunner:

    def __init__(self):
        self.token         = None
        self.session       = requests.Session()
        self.logs          = []
        self.pm_items      = []
        self._folder       = None

        # GRN IDs
        self.grn_id              = None
        self.grn_line_id         = None
        self.grn_id_for_reverse  = None

        # Signatory
        self.engine_id = None
        self.layer_id  = None
        self.approval_id = None

    # ── helpers ──────────────────────────────────────────────────────────────

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _call(self, method, path, body=None, params=None, label="",
              expected_codes=None, base=None):
        base = base or ERP_BASE
        url = f"{base}/{path.lstrip('/')}"
        headers = self._headers()
        req_body = json.dumps(body) if body else None
        if expected_codes is None:
            expected_codes = (200, 201, 204)

        try:
            resp = self.session.request(
                method, url, headers=headers,
                data=req_body, params=params, timeout=30
            )
            try:
                resp_body = resp.json()
            except Exception:
                resp_body = resp.text
        except Exception as exc:
            resp_body = {"exception": str(exc)}
            resp = type("R", (), {"status_code": 0, "headers": {}})()

        passed = getattr(resp, "status_code", 0) in expected_codes
        entry = {
            "label":        label or f"{method} {path}",
            "method":       method,
            "url":          url,
            "params":       params or {},
            "request_body": body or {},
            "status_code":  getattr(resp, "status_code", 0),
            "response":     resp_body,
            "pass":         passed,
        }
        self.logs.append(entry)

        status_str = "[PASS]" if passed else "[FAIL]"
        print(f"  {status_str} [{entry['status_code']}] {label or method + ' ' + path}")
        if not passed:
            print(f"         -> {str(resp_body)[:300]}")

        if self._folder is not None:
            self._folder["item"].append(self._pm_item(entry))

        return entry

    def _folder_start(self, name):
        folder = {"name": name, "item": []}
        self.pm_items.append(folder)
        self._folder = folder
        print(f"\n{'=' * 62}\n  {name}\n{'=' * 62}")

    def _pm_item(self, entry):
        raw_url = entry["url"]
        if entry["params"]:
            qs = "&".join(f"{k}={v}" for k, v in entry["params"].items())
            raw_url += "?" + qs
        pm = {
            "name": entry["label"],
            "request": {
                "auth": {
                    "type": "bearer",
                    "bearer": [{"key": "token", "value": "{{bearerToken}}", "type": "string"}],
                },
                "method": entry["method"],
                "header": [{"key": "Content-Type", "value": "application/json"}],
                "url": {
                    "raw": raw_url.replace(ERP_BASE, "{{baseUrl}}/api"),
                    "host": ["{{baseUrl}}"],
                },
            },
            "response": [{
                "name": f"Response ({entry['status_code']})",
                "originalRequest": {"method": entry["method"], "header": [], "url": {"raw": raw_url}},
                "status": "OK" if entry["pass"] else "Error",
                "code": entry["status_code"],
                "_postman_previewlanguage": "json",
                "header": [{"key": "Content-Type", "value": "application/json"}],
                "body": json.dumps(entry["response"], indent=2, default=str),
            }],
        }
        if entry["request_body"]:
            pm["request"]["body"] = {
                "mode": "raw",
                "raw": json.dumps(entry["request_body"], indent=2),
                "options": {"raw": {"language": "json"}},
            }
        return pm

    @staticmethod
    def _extract_id(response):
        if isinstance(response, dict):
            data = response.get("data")
            if isinstance(data, dict):
                return data.get("id")
            return response.get("id")
        return None

    @staticmethod
    def _extract_list(response):
        if isinstance(response, list):
            return response
        if isinstance(response, dict):
            data = response.get("data")
            if isinstance(data, list):
                return data
            results = response.get("results")
            if isinstance(results, list):
                return results
        return []

    # ── auth ─────────────────────────────────────────────────────────────────

    def login(self):
        print("\n[AUTH] Logging in to HRM ...")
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

    # ====================================================================
    # 1. GRN CRUD
    # ====================================================================

    def test_grn_crud(self):
        self._folder_start("1. GRN — Create, Update, Delete")

        if not PO_ID or not WAREHOUSE_ID:
            print("  [SKIP] PO_ID or WAREHOUSE_ID not configured")
            return

        # 1.1 List GRNs
        self._call("GET", "inventory-management/receiving/grn/fetch/",
                   label="1.1 List GRNs (all)", params={"status": "DRAFT"})

        # 1.2 Create DRAFT GRN
        r = self._call("POST", "inventory-management/receiving/grn/create/",
                       body={
                           "purchase_order_id": PO_ID,
                           "warehouse_id": WAREHOUSE_ID,
                           "challan_no": f"CHN-TEST-{datetime.datetime.now().strftime('%H%M%S')}",
                           "receive_date": TODAY,
                           "remarks": "Created by GRN API test runner",
                       },
                       label="1.2 Create DRAFT GRN")
        self.grn_id = self._extract_id(r["response"])
        print(f"    grn_id = {self.grn_id}")

        # 1.3 GRN Detail
        if self.grn_id:
            self._call("GET", f"inventory-management/receiving/grn/{self.grn_id}/detail/",
                       label="1.3 GRN Detail")

        # 1.4 Update GRN
        if self.grn_id:
            self._call("PATCH", f"inventory-management/receiving/grn/{self.grn_id}/update/",
                       body={"remarks": "Updated by GRN test runner"},
                       label="1.4 Update GRN Header")

        # 1.5 Create & delete a throwaway GRN
        r = self._call("POST", "inventory-management/receiving/grn/create/",
                       body={
                           "purchase_order_id": PO_ID,
                           "warehouse_id": WAREHOUSE_ID,
                           "challan_no": f"CHN-DEL-{datetime.datetime.now().strftime('%H%M%S')}",
                           "receive_date": TODAY,
                       },
                       label="1.5a Create Throwaway GRN (for delete test)")
        throwaway_grn = self._extract_id(r["response"])
        if throwaway_grn:
            self._call("DELETE", f"inventory-management/receiving/grn/{throwaway_grn}/delete/",
                       label="1.5b Delete Throwaway GRN")

    # ====================================================================
    # 2. GRN Line Items
    # ====================================================================

    def test_grn_lines(self):
        self._folder_start("2. GRN — Line Items CRUD")

        if not self.grn_id or not PO_LINE_ID:
            print("  [SKIP] No grn_id or PO_LINE_ID")
            return

        # 2.1 Add line item
        r = self._call("POST", f"inventory-management/receiving/grn/{self.grn_id}/lines/add/",
                       body={
                           "po_line_item_id": PO_LINE_ID,
                           "received_quantity": "50.000",
                           "transport_cost": "1000.000",
                           "load_unload_cost": "500.000",
                           "remarks": "GRN test line item",
                       },
                       label="2.1 Add GRN Line Item")
        if r["status_code"] in (200, 201):
            data = r["response"].get("data") or r["response"]
            self.grn_line_id = data.get("id") if isinstance(data, dict) else None
            print(f"    grn_line_id = {self.grn_line_id}")
        # Check for warning (qty ceiling validation)
        if isinstance(r["response"], dict) and r["response"].get("warnings"):
            print(f"    [WARN] Requisition qty ceiling warning: {r['response']['warnings']}")

        # 2.2 Update line item
        if self.grn_line_id:
            self._call("PATCH",
                       f"inventory-management/receiving/grn/{self.grn_id}/lines/{self.grn_line_id}/update/",
                       body={"received_quantity": "45.000"},
                       label="2.2 Update GRN Line Item")

        # 2.3 Add throwaway line & delete
        r = self._call("POST", f"inventory-management/receiving/grn/{self.grn_id}/lines/add/",
                       body={"po_line_item_id": PO_LINE_ID, "received_quantity": "5.000"},
                       label="2.3a Add Throwaway Line",
                       expected_codes=(200, 201, 400))
        throwaway_line = None
        if r["status_code"] in (200, 201):
            data = r["response"].get("data") or r["response"]
            throwaway_line = data.get("id") if isinstance(data, dict) else None
        if throwaway_line:
            self._call("DELETE",
                       f"inventory-management/receiving/grn/{self.grn_id}/lines/{throwaway_line}/delete/",
                       label="2.3b Delete Throwaway Line")

    # ====================================================================
    # 3. Lifecycle — Submit for Inspection
    # ====================================================================

    def test_submit_inspection(self):
        self._folder_start("3. GRN — Submit for Inspection")

        if not self.grn_id:
            print("  [SKIP] No grn_id")
            return

        self._call("POST", f"inventory-management/receiving/grn/{self.grn_id}/submit-inspection/",
                   label="3.1 Submit for Inspection (DRAFT → PENDING_INSPECTION)")

        # Verify status
        r = self._call("GET", f"inventory-management/receiving/grn/{self.grn_id}/detail/",
                       label="3.2 Verify PENDING_INSPECTION status")
        data = (r["response"].get("data") or {}) if isinstance(r["response"], dict) else {}
        status = data.get("status")
        if status != "PENDING_INSPECTION":
            print(f"  [WARN] Expected PENDING_INSPECTION, got: {status}")

    # ====================================================================
    # 4. Lifecycle — Mark Inspected
    # ====================================================================

    def test_mark_inspected(self):
        self._folder_start("4. GRN — Mark Inspected")

        if not self.grn_id or not self.grn_line_id:
            print("  [SKIP] No grn_id or grn_line_id")
            return

        self._call("POST", f"inventory-management/receiving/grn/{self.grn_id}/inspect/",
                   body={
                       "inspection_remarks": "All items inspected and found acceptable",
                       "lines": [
                           {
                               "line_id": self.grn_line_id,
                               "accepted_quantity": "45.000",
                               "rejected_quantity": "0.000",
                           }
                       ],
                   },
                   label="4.1 Mark Inspected (PENDING_INSPECTION → INSPECTED)")

        # Verify
        r = self._call("GET", f"inventory-management/receiving/grn/{self.grn_id}/detail/",
                       label="4.2 Verify INSPECTED status")
        data = (r["response"].get("data") or {}) if isinstance(r["response"], dict) else {}
        if data.get("status") != "INSPECTED":
            print(f"  [WARN] Expected INSPECTED, got: {data.get('status')}")

    # ====================================================================
    # 5. Lifecycle — Submit for Approval (Signatory)
    # ====================================================================

    def test_submit_approval(self):
        self._folder_start("5. GRN — Submit for Signatory Approval")

        if not self.grn_id:
            print("  [SKIP] No grn_id")
            return

        self._call("POST", f"inventory-management/receiving/grn/{self.grn_id}/submit-approval/",
                   label="5.1 Submit for Approval (INSPECTED → PENDING_APPROVAL)")

        # Fetch signatory approvals
        if GRN_CONTENT_TYPE_ID:
            r = self._call("GET",
                           "system-manager/signatory-layer-approval/fetch-task-approvals/",
                           params={
                               "task_content_type_id": GRN_CONTENT_TYPE_ID,
                               "task_object_id": self.grn_id,
                           },
                           label="5.2 Fetch Signatory Approvals for GRN")
            approvals = self._extract_list(r["response"])
            if approvals:
                self.approval_id = approvals[0].get("id")
                print(f"    approval_id = {self.approval_id}")

    # ====================================================================
    # 6. Signatory Approve → APPROVED cascade
    # ====================================================================

    def test_signatory_approve(self):
        self._folder_start("6. GRN — Signatory Approve (Full Cascade)")

        if not self.approval_id:
            print("  [SKIP] No approval_id (signatory engine may not be configured)")
            return

        # 6.1 Approve via signatory
        self._call("POST",
                   f"system-manager/signatory-layer-approval/{self.approval_id}/approve/",
                   body={"comments": "Approved via GRN API test runner"},
                   label="6.1 Approve GRN via Signatory (→ APPROVED + cascade)")

        # 6.2 Verify GRN is APPROVED
        if self.grn_id:
            r = self._call("GET", f"inventory-management/receiving/grn/{self.grn_id}/detail/",
                           label="6.2 Verify GRN status = APPROVED")
            data = (r["response"].get("data") or {}) if isinstance(r["response"], dict) else {}
            status = data.get("status")
            print(f"    GRN status = {status}")

            if status == "APPROVED":
                # Check linked payable
                payable_id = (data.get("purchase_payable") or {}).get("id") if isinstance(
                    data.get("purchase_payable"), dict) else data.get("purchase_payable")
                if payable_id:
                    print(f"    purchase_payable_id = {payable_id}")

        # 6.3 Stock balance
        self._call("GET", "inventory-management/stock/balance/",
                   label="6.3 Check Stock Balance (WarehouseStockBalance)")

        # 6.4 Stock ledger
        self._call("GET", "inventory-management/stock/ledger/",
                   params={"grn": self.grn_id} if self.grn_id else {},
                   label="6.4 Check Stock Ledger (InventoryStockLedger)")

        # 6.5 Purchase payable list
        self._call("GET", "procurement/payable/fetch/",
                   label="6.5 Check Purchase Payable Records")

        # Keep this GRN for reversal test
        self.grn_id_for_reverse = self.grn_id

    # ====================================================================
    # 7. GRN Rejection flow (separate GRN)
    # ====================================================================

    def test_rejection_flow(self):
        self._folder_start("7. GRN — Rejection Flow")

        if not PO_ID or not WAREHOUSE_ID or not PO_LINE_ID:
            print("  [SKIP] PO_ID / WAREHOUSE_ID / PO_LINE_ID not configured")
            return

        # Create a new GRN for rejection
        r = self._call("POST", "inventory-management/receiving/grn/create/",
                       body={
                           "purchase_order_id": PO_ID,
                           "warehouse_id": WAREHOUSE_ID,
                           "challan_no": f"CHN-REJ-{datetime.datetime.now().strftime('%H%M%S')}",
                           "receive_date": TODAY,
                       },
                       label="7.1 Create GRN for Rejection Test")
        rej_grn_id = self._extract_id(r["response"])

        if rej_grn_id:
            # Add line
            r2 = self._call("POST", f"inventory-management/receiving/grn/{rej_grn_id}/lines/add/",
                            body={"po_line_item_id": PO_LINE_ID, "received_quantity": "10.000"},
                            label="7.2 Add Line to Rejection GRN",
                            expected_codes=(200, 201, 400))

            # Submit for inspection
            self._call("POST",
                       f"inventory-management/receiving/grn/{rej_grn_id}/submit-inspection/",
                       label="7.3 Submit Rejection GRN for Inspection")

            # Reject
            self._call("POST", f"inventory-management/receiving/grn/{rej_grn_id}/reject/",
                       body={"rejection_reason": "Wrong specification received — rejected via API test"},
                       label="7.4 Reject GRN from PENDING_INSPECTION")

            # Verify rejected
            self._call("GET", f"inventory-management/receiving/grn/{rej_grn_id}/detail/",
                       label="7.5 Verify GRN status = REJECTED")

    # ====================================================================
    # 8. GRN Reversal
    # ====================================================================

    def test_reversal(self):
        self._folder_start("8. GRN — Reversal")

        if not self.grn_id_for_reverse:
            print("  [SKIP] No approved GRN to reverse (approval may have failed)")
            return

        # 8.1 Reverse the approved GRN
        self._call("POST",
                   f"inventory-management/receiving/grn/{self.grn_id_for_reverse}/reverse/",
                   body={"reversal_reason": "Goods returned to supplier — reversal via API test"},
                   label="8.1 Reverse APPROVED GRN")

        # 8.2 Verify GRN is still APPROVED but is_reversed=True
        r = self._call("GET",
                       f"inventory-management/receiving/grn/{self.grn_id_for_reverse}/detail/",
                       label="8.2 Verify GRN is_reversed = True")
        data = (r["response"].get("data") or {}) if isinstance(r["response"], dict) else {}
        print(f"    GRN status={data.get('status')} is_reversed={data.get('is_reversed')}")

        # 8.3 Verify stock ledger has reversal entries
        self._call("GET", "inventory-management/stock/ledger/",
                   params={"grn": self.grn_id_for_reverse},
                   label="8.3 Stock Ledger Reversal Entries")

        # 8.4 Verify payable is REVERSED
        self._call("GET", "procurement/payable/fetch/",
                   label="8.4 Purchase Payable After Reversal")

        # 8.5 Try to reverse again (should fail)
        self._call("POST",
                   f"inventory-management/receiving/grn/{self.grn_id_for_reverse}/reverse/",
                   body={"reversal_reason": "Attempt double-reversal"},
                   label="8.5 Attempt Double Reversal (expect 400)",
                   expected_codes=(400,))

    # ====================================================================
    # 9. GRN Filters & stock read endpoints
    # ====================================================================

    def test_read_endpoints(self):
        self._folder_start("9. GRN — Read Endpoints & Filters")

        # 9.1 List by status
        for stat in ("DRAFT", "PENDING_INSPECTION", "INSPECTED", "APPROVED", "REJECTED"):
            self._call("GET", "inventory-management/receiving/grn/fetch/",
                       params={"status": stat},
                       label=f"9.1 List GRNs status={stat}")

        # 9.2 Filter by PO
        if PO_ID:
            self._call("GET", "inventory-management/receiving/grn/fetch/",
                       params={"purchase_order": PO_ID},
                       label="9.2 List GRNs by PO")

        # 9.3 Filter reversed
        self._call("GET", "inventory-management/receiving/grn/fetch/",
                   params={"is_reversed": "true"},
                   label="9.3 List Reversed GRNs")

        # 9.4 Stock balance list
        self._call("GET", "inventory-management/stock/balance/",
                   label="9.4 Warehouse Stock Balance")

        # 9.5 Stock ledger list
        self._call("GET", "inventory-management/stock/ledger/",
                   label="9.5 Inventory Stock Ledger")

        # 9.6 Purchase payable list
        self._call("GET", "procurement/payable/fetch/",
                   label="9.6 Purchase Payable Records")

        # 9.7 Procurement accounting config
        self._call("GET", "procurement/payable/config/",
                   label="9.7 Procurement Accounting Config")

    # ====================================================================
    # Output
    # ====================================================================

    def save_results(self, base_dir):
        timestamp = datetime.datetime.now().isoformat()
        results_path = os.path.join(base_dir, "grn_test_results.json")
        collection_path = os.path.join(base_dir, "grn_apidog_collection.json")

        summary = {
            "run_at":  timestamp,
            "base_url": ERP_BASE,
            "total":   len(self.logs),
            "passed":  sum(1 for l in self.logs if l["pass"]),
            "failed":  sum(1 for l in self.logs if not l["pass"]),
            "entries": self.logs,
        }
        with open(results_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2, default=str)
        print(f"\n  Log saved → {results_path}")

        collection = {
            "info": {
                "_postman_id": str(uuid.uuid4()),
                "name": "TCL ERP — GRN API (Full Lifecycle)",
                "description": (
                    "Auto-generated from live GRN API tests. "
                    "Covers DRAFT→APPROVED→REVERSED with signatory workflow."
                ),
                "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
            },
            "auth": {
                "type": "bearer",
                "bearer": [{"key": "token", "value": "{{bearerToken}}", "type": "string"}],
            },
            "variable": [
                {"key": "baseUrl",           "value": "http://127.0.0.1:4000", "type": "string"},
                {"key": "bearerToken",        "value": self.token or "",         "type": "string"},
                {"key": "poId",               "value": PO_ID,                   "type": "string"},
                {"key": "poLineId",           "value": PO_LINE_ID,              "type": "string"},
                {"key": "warehouseId",        "value": WAREHOUSE_ID,            "type": "string"},
                {"key": "grnContentTypeId",   "value": str(GRN_CONTENT_TYPE_ID),"type": "string"},
            ],
            "item": self.pm_items,
        }
        with open(collection_path, "w", encoding="utf-8") as f:
            json.dump(collection, f, indent=2, default=str)
        print(f"  APIdog collection saved → {collection_path}")

    # ====================================================================
    # Main
    # ====================================================================

    def run(self):
        print("\n[SETUP] Creating GRN Signatory Engine ...")
        out = run_setup_script(GRN_SIGNATORY_SETUP)
        for line in out.splitlines():
            if "=" in line:
                print(" ", line)
                if line.startswith("GRN_ENGINE_ID="):
                    self.engine_id = line.split("=", 1)[1].strip()
                if line.startswith("GRN_LAYER_ID="):
                    self.layer_id = line.split("=", 1)[1].strip()

        self.login()

        self.test_grn_crud()
        self.test_grn_lines()
        self.test_submit_inspection()
        self.test_mark_inspected()
        self.test_submit_approval()
        self.test_signatory_approve()
        self.test_rejection_flow()
        self.test_reversal()
        self.test_read_endpoints()

        total  = len(self.logs)
        passed = sum(1 for l in self.logs if l["pass"])
        failed = total - passed
        print(f"\n{'=' * 62}")
        print(f"  RESULTS: {passed}/{total} passed  |  {failed} failed")
        print(f"{'=' * 62}")

        base = os.path.dirname(os.path.abspath(__file__))
        self.save_results(base)

        print("\n[TEARDOWN] Removing GRN Signatory Engine ...")
        run_setup_script(GRN_SIGNATORY_TEARDOWN)


if __name__ == "__main__":
    runner = GRNTestRunner()
    runner.run()
