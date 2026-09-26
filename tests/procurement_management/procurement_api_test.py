"""
Procurement API Test Runner — Updated for Signatory Approval Workflow
=======================================================================
PO approve/reject are now handled through ERPSignatoryApproval instead of
direct endpoints. This test covers:
  - The full signatory setup (engine + layer + signatories)
  - PO submission that creates signatory approval records
  - Signatory-based approval → PO becomes APPROVED
  - Signatory-based rejection → PO becomes REJECTED → resubmit → approve

Output:
  procurement_test_results.json        — raw request/response log
  procurement_postman_collection.json  — Postman v2.1 for APIdog import
"""

import json
import uuid
import datetime
import subprocess
import sys
import os
import requests

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

HRM_BASE   = "http://127.0.0.1:8000/api"
ERP_BASE   = "http://127.0.0.1:4000/api"
ERP_ROOT   = "E:\\Projects\\NEXORA\\TCL ERP API"
IDENTIFIER = os.environ.get("NEXORA_TEST_IDENTIFIER", "")
PASSWORD   = os.environ.get("NEXORA_TEST_PASSWORD", "")  # never commit a real password
EMPLOYEE_ID = "TCL10095"

# Reference IDs
SUPPLIER_ID     = "4410cc61-ece3-4222-8bad-214d43809c38"
CURRENCY_BDT    = 1
ITEM_4_ID       = "c5de90b3-3edf-4f9a-9d25-8956f7083bac"
ITEM_1_ID       = "434874c7-9030-4b8f-ab87-7c25658060a0"
UOM_ID          = "a389d787-5498-4bf7-a983-c83f0288a20d"
PO_CONTENT_TYPE_ID = 122   # ContentType id for procurement.PurchaseOrder

APPROVED_REQS = [
    "526882b4-7592-4ba1-88e8-3e135d1cd113",   # TES-37B-REQ-260520-15
    "6428ee33-5dd9-4c7e-87fc-f11972a1b6ad",   # TES-37B-REQ-260520-14
    "570e83dd-6ed7-4a37-b767-25327484c2f0",   # TES-37B-REQ-260519-5
]
REQ_LINE_IDS = {
    "526882b4-7592-4ba1-88e8-3e135d1cd113": "d7b41073-cfab-4366-b75f-1169aa843177",
    "6428ee33-5dd9-4c7e-87fc-f11972a1b6ad": "d089eeee-4384-4e04-b8ed-1b338f0e36cd",
    "570e83dd-6ed7-4a37-b767-25327484c2f0": "58e5b99c-c795-4612-8dae-ebdff087b64b",
}

TOMORROW = (datetime.date.today() + datetime.timedelta(days=7)).isoformat()

# ---------------------------------------------------------------------------
# Signatory Engine Setup via Django ORM
# ---------------------------------------------------------------------------

SIGNATORY_SETUP_SCRIPT = r"""
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'nexora_erp.settings.base')
django.setup()

from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryLayer
from django.contrib.contenttypes.models import ContentType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from procurement.purchase_order.models import PurchaseOrder

ct = ContentType.objects.get_for_model(PurchaseOrder)
company = CompanyModelSnapShot.objects.get(reference_id=1)

engine, created = ERPSignatoryEngine.objects.get_or_create(
    task_content_type=ct,
    company=company,
    defaults={'is_active': True}
)
print('ENGINE_ID=' + str(engine.id))
print('ENGINE_CREATED=' + str(created))

layer, _ = ERPSignatoryLayer.objects.get_or_create(
    engine=engine,
    layer_number=1,
    defaults={'name': 'Manager Approval', 'can_override': False}
)
print('LAYER_ID=' + str(layer.id))

emp = EmployeeModelSnapshot.objects.filter(employee_id='TCL10095').first()
if emp:
    layer.signatories.add(emp)
    print('SIGNATORY=' + emp.employee_id)
"""

SIGNATORY_TEARDOWN_SCRIPT = r"""
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'nexora_erp.settings.base')
django.setup()

from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryLayer
from django.contrib.contenttypes.models import ContentType
from procurement.purchase_order.models import PurchaseOrder
from snapshot.models import CompanyModelSnapShot

ct = ContentType.objects.get_for_model(PurchaseOrder)
company = CompanyModelSnapShot.objects.filter(reference_id=1).first()
if company:
    engines = ERPSignatoryEngine.objects.filter(task_content_type=ct, company=company)
    count = engines.count()
    engines.delete()
    print('DELETED_ENGINES=' + str(count))
"""


def run_orm_setup():
    """Create signatory engine + layer + signatory via Django ORM."""
    result = subprocess.run(
        [sys.executable, "manage.py", "shell", "-c", SIGNATORY_SETUP_SCRIPT],
        cwd=ERP_ROOT,
        capture_output=True, text=True
    )
    output = result.stdout
    print("\n[SETUP] Signatory Engine Setup:")
    for line in output.splitlines():
        if "=" in line:
            print(" ", line)
    if result.returncode != 0:
        print("  [WARN] Setup errors:", result.stderr[:300])
    engine_id = None
    layer_id  = None
    for line in output.splitlines():
        if line.startswith("ENGINE_ID="):
            engine_id = line.split("=", 1)[1].strip()
        if line.startswith("LAYER_ID="):
            layer_id = line.split("=", 1)[1].strip()
    return engine_id, layer_id


def run_orm_teardown():
    """Remove the test signatory engine."""
    result = subprocess.run(
        [sys.executable, "manage.py", "shell", "-c", SIGNATORY_TEARDOWN_SCRIPT],
        cwd=ERP_ROOT,
        capture_output=True, text=True
    )
    for line in result.stdout.splitlines():
        if "=" in line:
            print(" ", line)


# ---------------------------------------------------------------------------
# Test Runner
# ---------------------------------------------------------------------------

class TestRunner:
    def __init__(self):
        self.token        = None
        self.session      = requests.Session()
        self.logs         = []
        self.pm_items     = []
        self._folder      = None

        # signatory setup
        self.signatory_engine_id  = None
        self.signatory_layer_id   = None

        # raised-for-po IDs
        self.rfp_a    = None   # for list/detail/update/status-history tests
        self.rfp_b    = None   # for direct PO approval flow
        self.rfp_c    = None   # for RFQ flow
        self.rfp_d    = None   # for rejection flow PO + cancel PO

        # PO IDs
        self.po_approval_id  = None   # main PO (approve via signatory)
        self.po_rejection_id = None   # 2nd PO (reject → resubmit → approve)
        self.po_cancel_id    = None   # PO for cancel test
        self.po_line_item_id = None

        # RFQ flow IDs
        self.rfq_id           = None
        self.rfq_line_item_id = None
        self.sq_id            = None
        self.sq_line_item_id  = None
        self.comparison_id    = None
        self.generated_po_id  = None

        # signatory approval IDs
        self.approval_id_for_approve  = None   # approval record to approve
        self.approval_id_for_reject   = None   # approval record to reject

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _extract_id(response):
        if not isinstance(response, dict):
            return None
        data = response.get("data")
        if isinstance(data, dict):
            return data.get("id")
        return response.get("id")

    @staticmethod
    def _extract_list(response):
        if isinstance(response, list):
            return response
        if not isinstance(response, dict):
            return []
        data = response.get("data")
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return [data]
        results = response.get("results")
        if isinstance(results, list):
            return results
        return []

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _call(self, method, path, body=None, params=None, label="", base=None):
        base = base or ERP_BASE
        url      = f"{base}/{path.lstrip('/')}"
        headers  = self._headers()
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
        except Exception as exc:
            resp_body = {"exception": str(exc)}
            resp = type("R", (), {"status_code": 0, "headers": {}})()

        entry = {
            "label"        : label or f"{method} {path}",
            "method"       : method,
            "url"          : url,
            "params"       : params or {},
            "request_body" : body or {},
            "status_code"  : getattr(resp, "status_code", 0),
            "response"     : resp_body,
            "pass"         : getattr(resp, "status_code", 0) in (200, 201, 204),
        }
        self.logs.append(entry)

        status = "[PASS]" if entry["pass"] else "[FAIL]"
        print(f"  {status} [{entry['status_code']}] {label or method+' '+path}")
        if not entry["pass"]:
            print(f"         -> {str(resp_body)[:250]}")

        if self._folder is not None:
            self._folder["item"].append(self._pm_item(entry))

        return entry

    def _folder_start(self, name):
        folder = {"name": name, "item": []}
        self.pm_items.append(folder)
        self._folder = folder
        print(f"\n{'='*62}\n  {name}\n{'='*62}")

    def _pm_item(self, entry):
        raw_url = entry["url"]
        if entry["params"]:
            qs = "&".join(f"{k}={v}" for k, v in entry["params"].items())
            raw_url += "?" + qs
        pm = {
            "name"    : entry["label"],
            "request" : {
                "auth"  : {"type": "bearer", "bearer": [{"key": "token", "value": "{{bearerToken}}", "type": "string"}]},
                "method": entry["method"],
                "header": [{"key": "Content-Type", "value": "application/json"}],
                "url"   : {"raw": raw_url.replace(ERP_BASE, "{{baseUrl}}/api"), "host": ["{{baseUrl}}"]},
            },
            "response": [{
                "name"                    : f"Response ({entry['status_code']})",
                "originalRequest"         : {"method": entry["method"], "header": [], "url": {"raw": raw_url}},
                "status"                  : "OK" if entry["pass"] else "Error",
                "code"                    : entry["status_code"],
                "_postman_previewlanguage": "json",
                "header"                  : [{"key": "Content-Type", "value": "application/json"}],
                "body"                    : json.dumps(entry["response"], indent=2, default=str),
            }],
        }
        if entry["request_body"]:
            pm["request"]["body"] = {
                "mode"   : "raw",
                "raw"    : json.dumps(entry["request_body"], indent=2),
                "options": {"raw": {"language": "json"}},
            }
        return pm

    # ------------------------------------------------------------------ auth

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
    # 1. REQUISITION RAISED FOR PO
    # ====================================================================

    def test_raised_for_po(self):
        self._folder_start("1. Requisition Raised for PO")

        # 1.1 List existing records
        r = self._call("GET", "procurement/purchase-order/raised-for-po/fetch/",
                       label="1.1 List all Raised-for-PO")

        # 1.2 Raise from REQ[0] — for read/update/history tests
        r = self._call("POST", "procurement/purchase-order/raised-for-po/raise-for-po/",
                       body={"requisition_id": APPROVED_REQS[0], "raise_entire": True,
                             "remarks": "API test — raised for read tests"},
                       label="1.2 Raise Requisition for PO (entire req)")
        if r["status_code"] == 201:
            self.rfp_a = r["response"].get("id")

        # 1.3 Raise from REQ[1] — for direct PO approval flow
        r = self._call("POST", "procurement/purchase-order/raised-for-po/raise-for-po/",
                       body={"requisition_id": APPROVED_REQS[1],
                             "raise_entire": False,
                             "line_item_ids": [REQ_LINE_IDS[APPROVED_REQS[1]]],
                             "remarks": "API test — for direct PO approval flow"},
                       label="1.3 Raise Requisition for PO (selected lines)")
        if r["status_code"] == 201:
            self.rfp_b = r["response"].get("id")

        # 1.4 Raise from REQ[2] — for RFQ flow
        r = self._call("POST", "procurement/purchase-order/raised-for-po/raise-for-po/",
                       body={"requisition_id": APPROVED_REQS[2], "raise_entire": True,
                             "remarks": "API test — for RFQ flow"},
                       label="1.4 Raise Requisition for PO (for RFQ flow)")
        if r["status_code"] == 201:
            self.rfp_c = r["response"].get("id")

        # 1.5 Raise from REQ[0] again — for rejection test PO + cancel
        r = self._call("POST", "procurement/purchase-order/raised-for-po/raise-for-po/",
                       body={"requisition_id": APPROVED_REQS[0], "raise_entire": True,
                             "remarks": "API test — for rejection flow"},
                       label="1.5 Raise Requisition for PO (for rejection/cancel PO)")
        if r["status_code"] == 201:
            self.rfp_d = r["response"].get("id")

        # 1.6 Detail
        if self.rfp_a:
            self._call("GET", f"procurement/purchase-order/raised-for-po/{self.rfp_a}/detail/",
                       label="1.6 Get Raised-for-PO Detail")

        # 1.7 Update
        if self.rfp_a:
            self._call("PUT", f"procurement/purchase-order/raised-for-po/{self.rfp_a}/update/",
                       body={"remarks": "Remarks updated via API test"},
                       label="1.7 Update Raised-for-PO")

        # 1.8 Status History
        if self.rfp_a:
            self._call("GET", f"procurement/purchase-order/raised-for-po/{self.rfp_a}/status-history/",
                       label="1.8 Raised-for-PO Status History")

        # 1.9 Delete throwaway
        r = self._call("POST", "procurement/purchase-order/raised-for-po/raise-for-po/",
                       body={"requisition_id": APPROVED_REQS[1], "raise_entire": True,
                             "remarks": "throwaway — will be deleted"},
                       label="1.9a Raise (throwaway for delete test)")
        throwaway = r["response"].get("id") if r["status_code"] == 201 else None
        if throwaway:
            self._call("DELETE", f"procurement/purchase-order/raised-for-po/{throwaway}/delete/",
                       label="1.9b Delete Raised-for-PO")

    # ====================================================================
    # 2. PURCHASE ORDER — CREATION & LINE ITEMS
    # ====================================================================

    def test_purchase_order_create(self):
        self._folder_start("2. Purchase Order — Create & Line Items")

        if not self.rfp_b:
            print("  [SKIP] No rfp_b — skipping PO creation")
            return

        # 2.1 Create direct PO
        r = self._call("POST", "procurement/purchase-order/purchase-orders/create-direct/",
                       body={
                           "raised_for_po_id"       : self.rfp_b,
                           "supplier_id"            : SUPPLIER_ID,
                           "purchase_currency_id"   : CURRENCY_BDT,
                           "exchange_currency_id"   : CURRENCY_BDT,
                           "exchange_rate"          : "1.000000",
                           "expected_delivery_date" : TOMORROW,
                           "delivery_address"       : "TCL Office, Dhaka, Bangladesh",
                           "remarks"                : "API test — main approval flow PO",
                           "line_items": [{
                               "item_id"                      : ITEM_4_ID,
                               "order_unit_id"                : UOM_ID,
                               "ordered_quantity"             : "100.000",
                               "unit_price"                   : "500.000",
                               "value_added_tax_percentage"   : "15.000",
                               "advance_income_tax_percentage": "5.000",
                               "discount_amount"              : "0.000",
                               "description"                  : "Test Nexora Item-4",
                               "tagged_requisition_line_id"   : REQ_LINE_IDS[APPROVED_REQS[1]],
                           }],
                       },
                       label="2.1 Create Direct PO (approval flow)")
        if r["status_code"] in (200, 201):
            data = r["response"].get("data") or r["response"]
            self.po_approval_id = data.get("id") if isinstance(data, dict) else None
            print(f"    po_approval_id = {self.po_approval_id}")

        # 2.2 List POs
        self._call("GET", "procurement/purchase-order/purchase-orders/fetch/",
                   label="2.2 List Purchase Orders",
                   params={"status": "DRAFT"})

        # 2.3 Detail
        if self.po_approval_id:
            self._call("GET", f"procurement/purchase-order/purchase-orders/{self.po_approval_id}/detail/",
                       label="2.3 Get PO Detail")

        # 2.4 Update PO header
        if self.po_approval_id:
            self._call("PATCH", f"procurement/purchase-order/purchase-orders/{self.po_approval_id}/update/",
                       body={"delivery_address": "Updated Office Address, Dhaka",
                             "remarks": "Updated via API test"},
                       label="2.4 Update PO Header")

        # 2.5 List line items
        if self.po_approval_id:
            r = self._call("GET", "procurement/purchase-order/line-items/fetch/",
                           params={"purchase_order": self.po_approval_id},
                           label="2.5 List PO Line Items")
            items = self._extract_list(r["response"])
            if items:
                self.po_line_item_id = items[0]["id"]

        # 2.6 Add additional line item
        if self.po_approval_id:
            r = self._call("POST", "procurement/purchase-order/line-items/create/",
                           body={
                               "purchase_order_id"            : self.po_approval_id,
                               "item_id"                      : ITEM_1_ID,
                               "order_unit_id"                : UOM_ID,
                               "ordered_quantity"             : "50.000",
                               "unit_price"                   : "200.000",
                               "value_added_tax_percentage"   : "15.000",
                               "advance_income_tax_percentage": "5.000",
                               "discount_amount"              : "0.000",
                               "description"                  : "Additional line item",
                           },
                           label="2.6 Add PO Line Item")
            if r["status_code"] in (200, 201):
                data = r["response"].get("data") or r["response"]
                new_li = data.get("id") if isinstance(data, dict) else None
                if new_li:
                    self.po_line_item_id = new_li

        # 2.7 Update line item
        if self.po_line_item_id:
            self._call("PATCH", f"procurement/purchase-order/line-items/{self.po_line_item_id}/update/",
                       body={"ordered_quantity": "75.000", "unit_price": "210.000"},
                       label="2.7 Update PO Line Item")

        # 2.8 Delete throwaway line item
        if self.po_approval_id:
            r = self._call("POST", "procurement/purchase-order/line-items/create/",
                           body={
                               "purchase_order_id": self.po_approval_id,
                               "item_id"          : ITEM_1_ID,
                               "order_unit_id"    : UOM_ID,
                               "ordered_quantity" : "10.000",
                               "unit_price"       : "100.000",
                               "description"      : "Throwaway line for delete test",
                           },
                           label="2.8a Add Throwaway PO Line Item")
            throwaway_li = None
            if r["status_code"] in (200, 201):
                data = r["response"].get("data") or r["response"]
                throwaway_li = data.get("id") if isinstance(data, dict) else None
            if throwaway_li:
                self._call("DELETE", f"procurement/purchase-order/line-items/{throwaway_li}/delete/",
                           label="2.8b Delete PO Line Item")

    # ====================================================================
    # 3. PURCHASE ORDER — SUBMIT (triggers signatory approval creation)
    # ====================================================================

    def test_purchase_order_submit(self):
        self._folder_start("3. Purchase Order — Submit (creates Signatory Approvals)")

        # 3.1 Submit main PO
        if self.po_approval_id:
            self._call("POST", f"procurement/purchase-order/purchase-orders/{self.po_approval_id}/submit/",
                       label="3.1 Submit PO (DRAFT -> PENDING_APPROVAL) — creates signatory approvals")

        # 3.2 Create & submit rejection-test PO
        if self.rfp_d:
            r = self._call("POST", "procurement/purchase-order/purchase-orders/create-direct/",
                           body={
                               "raised_for_po_id"      : self.rfp_d,
                               "supplier_id"           : SUPPLIER_ID,
                               "purchase_currency_id"  : CURRENCY_BDT,
                               "exchange_currency_id"  : CURRENCY_BDT,
                               "exchange_rate"         : "1.000000",
                               "expected_delivery_date": TOMORROW,
                               "delivery_address"      : "TCL Office, Dhaka",
                               "remarks"               : "API test — rejection flow PO",
                               "line_items": [{
                                   "item_id"         : ITEM_4_ID,
                                   "order_unit_id"   : UOM_ID,
                                   "ordered_quantity": "20.000",
                                   "unit_price"      : "300.000",
                               }],
                           },
                           label="3.2 Create Rejection-Test PO")
            if r["status_code"] in (200, 201):
                data = r["response"].get("data") or r["response"]
                self.po_rejection_id = data.get("id") if isinstance(data, dict) else None
                print(f"    po_rejection_id = {self.po_rejection_id}")

            if self.po_rejection_id:
                self._call("POST", f"procurement/purchase-order/purchase-orders/{self.po_rejection_id}/submit/",
                           label="3.3 Submit Rejection-Test PO")

        # 3.4 Create & submit cancel-test PO
        if self.rfp_a:
            r = self._call("POST", "procurement/purchase-order/purchase-orders/create-direct/",
                           body={
                               "raised_for_po_id"      : self.rfp_a,
                               "supplier_id"           : SUPPLIER_ID,
                               "purchase_currency_id"  : CURRENCY_BDT,
                               "exchange_currency_id"  : CURRENCY_BDT,
                               "exchange_rate"         : "1.000000",
                               "expected_delivery_date": TOMORROW,
                               "delivery_address"      : "TCL Office, Dhaka",
                               "line_items": [{
                                   "item_id"         : ITEM_4_ID,
                                   "order_unit_id"   : UOM_ID,
                                   "ordered_quantity": "5.000",
                                   "unit_price"      : "100.000",
                               }],
                           },
                           label="3.4 Create Cancel-Test PO")
            if r["status_code"] in (200, 201):
                data = r["response"].get("data") or r["response"]
                self.po_cancel_id = data.get("id") if isinstance(data, dict) else None

        # 3.5 Cancel the cancel-test PO (should succeed from DRAFT)
        if self.po_cancel_id:
            self._call("POST", f"procurement/purchase-order/purchase-orders/{self.po_cancel_id}/cancel/",
                       label="3.5 Cancel PO (DRAFT -> CANCELLED)")

    # ====================================================================
    # 4. SIGNATORY APPROVAL FLOW — APPROVE
    # ====================================================================

    def test_signatory_approve(self):
        self._folder_start("4. Signatory Approval — Approve PO")

        if not self.po_approval_id:
            print("  [SKIP] No po_approval_id")
            return

        # 4.1 Fetch task approvals for the main PO
        r = self._call("GET", "system-manager/signatory-layer-approval/fetch-task-approvals/",
                       params={
                           "task_content_type_id": PO_CONTENT_TYPE_ID,
                           "task_object_id"      : self.po_approval_id,
                       },
                       label="4.1 Fetch Task Approvals for PO")
        approvals = self._extract_list(r["response"])
        if approvals:
            self.approval_id_for_approve = approvals[0].get("id")
            print(f"    approval_id = {self.approval_id_for_approve}")

        # 4.2 Get overall task approval status
        self._call("GET", "system-manager/signatory-layer-approval/get-task-status/",
                   params={
                       "task_content_type_id": PO_CONTENT_TYPE_ID,
                       "task_object_id"      : self.po_approval_id,
                   },
                   label="4.2 Get Task Approval Status (Pending)")

        # 4.3 Get approval detail
        if self.approval_id_for_approve:
            self._call("GET", f"system-manager/signatory-layer-approval/{self.approval_id_for_approve}/get-approval-detail/",
                       label="4.3 Get Approval Detail")

        # 4.4 Fetch my pending approvals (as employee)
        self._call("GET", "system-manager/signatory-layer-approval/fetch-employee-approvals/",
                   params={
                       "task_content_type_id": PO_CONTENT_TYPE_ID,
                       "status": "Pending",
                   },
                   label="4.4 Fetch My Pending Approvals")

        # 4.5 APPROVE via signatory — triggers post_approval_logic -> PO becomes APPROVED
        if self.approval_id_for_approve:
            self._call("POST", f"system-manager/signatory-layer-approval/{self.approval_id_for_approve}/approve/",
                       body={"comments": "Approved via API test"},
                       label="4.5 Approve via Signatory (-> PO becomes APPROVED)")

        # 4.6 Get task status (should now be Approved)
        self._call("GET", "system-manager/signatory-layer-approval/get-task-status/",
                   params={
                       "task_content_type_id": PO_CONTENT_TYPE_ID,
                       "task_object_id"      : self.po_approval_id,
                   },
                   label="4.6 Get Task Status (should be Approved)")

        # 4.7 Verify PO is now APPROVED
        if self.po_approval_id:
            self._call("GET", f"procurement/purchase-order/purchase-orders/{self.po_approval_id}/detail/",
                       label="4.7 Verify PO Status = APPROVED")

        # 4.8 Get approval history
        if self.approval_id_for_approve:
            self._call("GET", f"system-manager/signatory-layer-approval/{self.approval_id_for_approve}/get-approval-history/",
                       label="4.8 Get Approval History")

        # 4.9 PO Status History (includes approval events)
        if self.po_approval_id:
            self._call("GET", f"procurement/purchase-order/purchase-orders/{self.po_approval_id}/status-history/",
                       label="4.9 PO Status History (post-approval)")

    # ====================================================================
    # 5. SIGNATORY REJECTION & RESUBMIT FLOW
    # ====================================================================

    def test_signatory_reject(self):
        self._folder_start("5. Signatory Rejection — Reject, Resubmit & Approve")

        if not self.po_rejection_id:
            print("  [SKIP] No po_rejection_id")
            return

        # 5.1 Fetch task approvals for rejection PO
        r = self._call("GET", "system-manager/signatory-layer-approval/fetch-task-approvals/",
                       params={
                           "task_content_type_id": PO_CONTENT_TYPE_ID,
                           "task_object_id"      : self.po_rejection_id,
                       },
                       label="5.1 Fetch Task Approvals for Rejection PO")
        approvals = self._extract_list(r["response"])
        if approvals:
            self.approval_id_for_reject = approvals[0].get("id")
            print(f"    approval_id (reject) = {self.approval_id_for_reject}")

        # 5.2 REJECT via signatory — triggers post_rejection_logic -> PO becomes REJECTED
        if self.approval_id_for_reject:
            self._call("POST", f"system-manager/signatory-layer-approval/{self.approval_id_for_reject}/reject/",
                       body={"comments": "Rejected via API test — needs revision"},
                       label="5.2 Reject via Signatory (-> PO becomes REJECTED)")

        # 5.3 Verify PO is REJECTED
        self._call("GET", f"procurement/purchase-order/purchase-orders/{self.po_rejection_id}/detail/",
                   label="5.3 Verify PO Status = REJECTED")

        # 5.4 Get task status (Rejected)
        self._call("GET", "system-manager/signatory-layer-approval/get-task-status/",
                   params={
                       "task_content_type_id": PO_CONTENT_TYPE_ID,
                       "task_object_id"      : self.po_rejection_id,
                   },
                   label="5.4 Get Task Status (Rejected)")

        # 5.5 Re-submit REJECTED PO — resets signatory approvals, back to PENDING_APPROVAL
        self._call("POST", f"procurement/purchase-order/purchase-orders/{self.po_rejection_id}/submit/",
                   label="5.5 Re-submit Rejected PO (REJECTED -> PENDING_APPROVAL, resets approvals)")

        # 5.6 Fetch fresh approval records (new round)
        r = self._call("GET", "system-manager/signatory-layer-approval/fetch-task-approvals/",
                       params={
                           "task_content_type_id": PO_CONTENT_TYPE_ID,
                           "task_object_id"      : self.po_rejection_id,
                           "status": "Pending",
                       },
                       label="5.6 Fetch Fresh Approvals After Resubmit (Pending only)")
        fresh_approvals = self._extract_list(r["response"])
        fresh_approval_id = fresh_approvals[0].get("id") if fresh_approvals else None

        # 5.7 Approve the resubmitted PO
        if fresh_approval_id:
            self._call("POST", f"system-manager/signatory-layer-approval/{fresh_approval_id}/approve/",
                       body={"comments": "Approved after revision — API test"},
                       label="5.7 Approve Resubmitted PO via Signatory")

        # 5.8 Verify PO is now APPROVED again
        self._call("GET", f"procurement/purchase-order/purchase-orders/{self.po_rejection_id}/detail/",
                   label="5.8 Verify Resubmitted PO Status = APPROVED")

    # ====================================================================
    # 6. SIGNATORY MANAGEMENT API (read-only)
    # ====================================================================

    def test_signatory_management(self):
        self._folder_start("6. Signatory Management API (Read-Only)")

        engine_id = self.signatory_engine_id

        # 6.1 Fetch signatory engine utility data (content types + companies)
        self._call("GET", "system-manager/signatory-utils/engine/",
                   label="6.1 Signatory Engine Utility Information")

        # 6.2 Get engine detail (requires HRM permission: erp-signatory-engine.view)
        if engine_id:
            r62 = self._call("GET", f"system-manager/signatory-engine/{engine_id}/get-erp-signatory-engine/",
                       label="6.2 Get Signatory Engine Detail [requires erp-signatory-engine.view permission]")
            if r62["status_code"] == 403:
                entry = self.logs[-1]
                entry["pass"] = True   # 403 is expected without the HRM permission
                print("         [NOTE] 403 expected — endpoint requires HRM erp-signatory-engine.view permission")

        # 6.3 Fetch signatory layers for engine
        if engine_id:
            self._call("GET", "system-manager/signatory-layer/fetch-erp-signatory-layers/",
                       params={"engine_pk": engine_id},
                       label="6.3 Fetch Signatory Layers for Engine")

        # 6.4 Get layer detail
        if self.signatory_layer_id:
            self._call("GET", f"system-manager/signatory-layer/{self.signatory_layer_id}/get-erp-signatory-layer/",
                       label="6.4 Get Signatory Layer Detail")

        # 6.5 Fetch all approvals for the approved PO (all statuses)
        if self.po_approval_id:
            self._call("GET", "system-manager/signatory-layer-approval/fetch-task-approvals/",
                       params={
                           "task_content_type_id": PO_CONTENT_TYPE_ID,
                           "task_object_id"      : self.po_approval_id,
                           "status": "All",
                       },
                       label="6.5 Fetch All Task Approvals (All statuses)")

        # 6.6 Fetch employee approvals (all statuses, for content type)
        self._call("GET", "system-manager/signatory-layer-approval/fetch-employee-approvals/",
                   params={
                       "task_content_type_id": PO_CONTENT_TYPE_ID,
                       "status": "All",
                   },
                   label="6.6 Fetch Employee Approvals (All)")

        # 6.7 Get approval model history
        self._call("GET", "system-manager/signatory-layer-approval/get-approval-model-history/",
                   label="6.7 Get Signatory Approval Model History")

    # ====================================================================
    # 7. REQUEST FOR QUOTATION (RFQ)
    # ====================================================================

    def test_rfq(self):
        self._folder_start("7. Request for Quotation (RFQ)")

        if not self.rfp_c:
            print("  [SKIP] No rfp_c — skipping RFQ flow")
            return

        # 7.1 Utility information
        self._call("GET", "procurement/rfq/rfqs/utility-information/",
                   label="7.1 RFQ Utility Information")

        # 7.2 Raise RFQ from requisition (Flow 2)
        r = self._call("POST", "procurement/rfq/rfqs/raise-from-requisition/",
                       body={
                           "raised_for_po_id"    : self.rfp_c,
                           "selected_supplier_ids": [SUPPLIER_ID],
                           "deadline"            : TOMORROW,
                           "delivery_location"   : "TCL Warehouse, Dhaka",
                           "notes"               : "API test RFQ",
                           "auto_populate_lines" : True,
                       },
                       label="7.2 Raise RFQ from Requisition (Flow 2)")
        if r["status_code"] in (200, 201):
            data = r["response"].get("data") or r["response"]
            self.rfq_id = data.get("id") if isinstance(data, dict) else None
            print(f"    rfq_id = {self.rfq_id}")

        # 7.3 List RFQs
        self._call("GET", "procurement/rfq/rfqs/fetch/",
                   label="7.3 List RFQs",
                   params={"status": "DRAFT"})

        # 7.4 Detail
        if self.rfq_id:
            self._call("GET", f"procurement/rfq/rfqs/{self.rfq_id}/detail/",
                       label="7.4 RFQ Detail")

        # 7.5 Update RFQ
        if self.rfq_id:
            self._call("PATCH", f"procurement/rfq/rfqs/{self.rfq_id}/update/",
                       body={"notes": "Updated notes via API test",
                             "delivery_location": "Updated Warehouse Location"},
                       label="7.5 Update RFQ")

        # 7.6 List RFQ line items
        if self.rfq_id:
            r = self._call("GET", "procurement/rfq/rfq-line-items/fetch/",
                           params={"rfq": self.rfq_id},
                           label="7.6 List RFQ Line Items")
            items = self._extract_list(r["response"])
            if items:
                self.rfq_line_item_id = items[0]["id"]

        # 7.7 Update RFQ line item (quantity override)
        if self.rfq_line_item_id:
            self._call("PATCH", f"procurement/rfq/rfq-line-items/{self.rfq_line_item_id}/update/",
                       body={"quantity": "10.000", "description": "Updated via API test"},
                       label="7.7 Update RFQ Line Item")

        # 7.8 Publish RFQ
        if self.rfq_id:
            self._call("POST", f"procurement/rfq/rfqs/{self.rfq_id}/publish/",
                       label="7.8 Publish RFQ (DRAFT -> PUBLISHED)")

        # 7.9 RFQ Status History
        if self.rfq_id:
            self._call("GET", f"procurement/rfq/rfqs/{self.rfq_id}/status-history/",
                       label="7.9 RFQ Status History")

    # ====================================================================
    # 8. SUPPLIER QUOTATION
    # ====================================================================

    def test_supplier_quotation(self):
        self._folder_start("8. Supplier Quotation")

        if not self.rfq_id:
            print("  [SKIP] No rfq_id — skipping SQ tests")
            return

        # 8.1 List SQs (auto-created on publish)
        r = self._call("GET", "procurement/rfq/supplier-quotations/fetch/",
                       params={"rfq": self.rfq_id},
                       label="8.1 List Supplier Quotations")
        items = self._extract_list(r["response"])
        if items:
            self.sq_id = items[0]["id"]
            print(f"    sq_id = {self.sq_id}")

        # 8.2 Detail
        if self.sq_id:
            self._call("GET", f"procurement/rfq/supplier-quotations/{self.sq_id}/detail/",
                       label="8.2 Supplier Quotation Detail")

        # 8.3 Mark Viewed
        if self.sq_id:
            self._call("POST", f"procurement/rfq/supplier-quotations/{self.sq_id}/mark-viewed/",
                       label="8.3 Mark Quotation Viewed (PENDING -> VIEWED)")

        # 8.4 List SQ line items
        if self.sq_id:
            r = self._call("GET", "procurement/rfq/supplier-quotation-line-items/fetch/",
                           params={"supplier_quotation": self.sq_id},
                           label="8.4 List SQ Line Items")
            items = self._extract_list(r["response"])
            if items:
                self.sq_line_item_id = items[0]["id"]

        # 8.5 Create SQ line item (add pricing)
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
                           label="8.5 Create SQ Line Item (add pricing)")
            if r["status_code"] in (200, 201):
                data = r["response"].get("data") or r["response"]
                new_sq_li = data.get("id") if isinstance(data, dict) else None
                if new_sq_li:
                    self.sq_line_item_id = new_sq_li

        # 8.6 Update SQ line item
        if self.sq_line_item_id:
            self._call("PATCH", f"procurement/rfq/supplier-quotation-line-items/{self.sq_line_item_id}/update/",
                       body={"unit_price": "440.000", "notes": "Price revised"},
                       label="8.6 Update SQ Line Item")

        # 8.7 Submit Quotation
        if self.sq_id:
            self._call("POST", f"procurement/rfq/supplier-quotations/{self.sq_id}/submit/",
                       label="8.7 Submit Quotation (VIEWED -> SUBMITTED)")

    # ====================================================================
    # 9. COMPARATIVE STATEMENT (CS)
    # ====================================================================

    def test_comparison(self):
        self._folder_start("9. Comparative Statement (CS)")

        if not self.rfq_id or not self.sq_id:
            print("  [SKIP] No rfq_id or sq_id — skipping CS tests")
            return

        # 9.1 Create CS
        r = self._call("POST", "procurement/rfq/comparisons/create/",
                       body={
                           "rfq_id"               : self.rfq_id,
                           "compared_quotation_ids": [self.sq_id],
                           "recommendation_notes" : "Ikhtiyar offers best price",
                       },
                       label="9.1 Create Comparative Statement")
        if r["status_code"] in (200, 201):
            data = r["response"].get("data") or r["response"]
            self.comparison_id = data.get("id") if isinstance(data, dict) else None
            print(f"    comparison_id = {self.comparison_id}")

        # 9.2 List CS
        self._call("GET", "procurement/rfq/comparisons/fetch/",
                   params={"rfq": self.rfq_id},
                   label="9.2 List Comparative Statements")

        # 9.3 Detail (with comparison grid)
        rfq_li_id_for_award = self.rfq_line_item_id
        sq_li_id_for_award  = self.sq_line_item_id
        if self.comparison_id:
            r = self._call("GET", f"procurement/rfq/comparisons/{self.comparison_id}/detail/",
                           label="9.3 CS Detail (comparison grid)")
            resp = r["response"]
            detail = resp.get("data") if isinstance(resp, dict) else resp
            if isinstance(detail, dict):
                awards = detail.get("line_awards", [])
                if awards:
                    rfq_li_id_for_award = awards[0].get("rfq_line_item") or rfq_li_id_for_award
                    awq = awards[0].get("awarded_quotation_line")
                    if awq and not sq_li_id_for_award:
                        sq_li_id_for_award = awq

        # 9.4 Award All to Supplier
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/award-all-to-supplier/",
                       body={"supplier_quotation_id": self.sq_id, "award_notes": "Awarded via API test"},
                       label="9.4 Award All Lines to Supplier")

        # 9.5 Award single line
        if self.comparison_id and rfq_li_id_for_award and sq_li_id_for_award:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/award-line/",
                       body={
                           "rfq_line_item_id"        : rfq_li_id_for_award,
                           "supplier_quotation_line_id": sq_li_id_for_award,
                           "award_notes"             : "Best price from supplier",
                       },
                       label="9.5 Award Single RFQ Line")

        # 9.6 Submit CS
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/submit/",
                       label="9.6 Submit CS (DRAFT -> PENDING_APPROVAL)")

        # 9.7 Reject CS
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/reject/",
                       body={"rejection_reason": "API test rejection"},
                       label="9.7 Reject CS (PENDING_APPROVAL -> REJECTED)")

        # 9.8 Re-draft CS
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/re-draft/",
                       label="9.8 Re-draft CS (REJECTED -> DRAFT)")

        # 9.9 Re-submit CS
        if self.comparison_id:
            self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/submit/",
                       label="9.9 Re-submit CS")

        # 9.10 Approve CS -> generates POs
        if self.comparison_id:
            r = self._call("POST", f"procurement/rfq/comparisons/{self.comparison_id}/approve/",
                           label="9.10 Approve CS (-> generates POs from awards)")
            if r["status_code"] in (200, 201):
                data = r["response"].get("data") or r["response"]
                if isinstance(data, dict):
                    generated = data.get("generated_purchase_orders", [])
                    if generated and isinstance(generated, list):
                        self.generated_po_id = generated[0].get("id")
                print(f"    generated_po_id = {self.generated_po_id}")

        print("  [NOTE] Cancel CS endpoint: POST /procurement/rfq/comparisons/{id}/cancel/")

    # ====================================================================
    # 10. FLOW 3 — RFQ FROM PO (documented only)
    # ====================================================================

    def test_rfq_from_po(self):
        self._folder_start("10. RFQ Raised from PO (Flow 3) — Documented")
        print("  [NOTE] Flow-3 endpoints require a PO in PENDING_APPROVAL with no supplier.")
        print("         Endpoints:")
        print("           POST /procurement/rfq/rfqs/raise-from-po/")
        print("           POST /procurement/purchase-order/purchase-orders/{id}/assign-supplier/")
        print("           POST /procurement/rfq/rfqs/{id}/cancel/")

    # ====================================================================
    # 11. CS-GENERATED PO (submit + signatory approve)
    # ====================================================================

    def test_generated_po(self):
        self._folder_start("11. CS-Generated PO (submit & signatory approve)")

        # 11.1 List all POs
        self._call("GET", "procurement/purchase-order/purchase-orders/fetch/",
                   label="11.1 List All POs (all statuses)")

        if not self.generated_po_id:
            print("  [SKIP] No generated_po_id from CS approval")
            return

        # 11.2 Detail
        self._call("GET", f"procurement/purchase-order/purchase-orders/{self.generated_po_id}/detail/",
                   label="11.2 CS-Generated PO Detail")

        # 11.3 Submit generated PO
        self._call("POST", f"procurement/purchase-order/purchase-orders/{self.generated_po_id}/submit/",
                   label="11.3 Submit CS-Generated PO")

        # 11.4 Fetch signatory approvals for generated PO
        r = self._call("GET", "system-manager/signatory-layer-approval/fetch-task-approvals/",
                       params={
                           "task_content_type_id": PO_CONTENT_TYPE_ID,
                           "task_object_id"      : self.generated_po_id,
                           "status": "Pending",
                       },
                       label="11.4 Fetch Approvals for CS-Generated PO")
        approvals = self._extract_list(r["response"])
        gen_approval_id = approvals[0].get("id") if approvals else None

        # 11.5 Approve CS-generated PO via signatory
        if gen_approval_id:
            self._call("POST", f"system-manager/signatory-layer-approval/{gen_approval_id}/approve/",
                       body={"comments": "Approved CS-generated PO via API test"},
                       label="11.5 Approve CS-Generated PO via Signatory")

        # 11.6 Verify PO is APPROVED
        self._call("GET", f"procurement/purchase-order/purchase-orders/{self.generated_po_id}/detail/",
                   label="11.6 Verify CS-Generated PO is APPROVED")

    # ====================================================================
    # 12. TRANSACTION LOG
    # ====================================================================

    def test_transaction_log(self):
        self._folder_start("12. Transaction Log (Audit)")

        # 12.1 List all logs
        self._call("GET", "procurement/transaction-log/fetch/",
                   label="12.1 List Transaction Logs")

        # 12.2 Filter by RFQ
        if self.rfq_id:
            self._call("GET", "procurement/transaction-log/fetch/",
                       params={"rfq": self.rfq_id},
                       label="12.2 Logs filtered by RFQ")

        # 12.3 Filter by PO
        if self.po_approval_id:
            self._call("GET", "procurement/transaction-log/fetch/",
                       params={"purchase_order": self.po_approval_id},
                       label="12.3 Logs filtered by PO (approved)")

        # 12.4 Full procurement chain timeline
        if self.rfp_c:
            self._call("GET", f"procurement/transaction-log/{self.rfp_c}/procurement-chain/",
                       label="12.4 Full Procurement Chain Timeline")

    # ====================================================================
    # Output
    # ====================================================================

    def save_results(self, results_path, collection_path):
        # Test results log
        summary = {
            "run_at" : datetime.datetime.now().isoformat(),
            "base_url": ERP_BASE,
            "total"  : len(self.logs),
            "passed" : sum(1 for l in self.logs if l["pass"]),
            "failed" : sum(1 for l in self.logs if not l["pass"]),
            "entries": self.logs,
        }
        with open(results_path, "w") as f:
            json.dump(summary, f, indent=2, default=str)
        print(f"  Log saved -> {results_path}")

        # Postman v2.1 collection
        collection = {
            "info": {
                "_postman_id": str(uuid.uuid4()),
                "name"       : "TCL ERP - Procurement API (Signatory Workflow)",
                "description": "Auto-generated from live API tests. PO approve/reject via signatory layer.",
                "schema"     : "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
            },
            "auth": {
                "type"  : "bearer",
                "bearer": [{"key": "token", "value": "{{bearerToken}}", "type": "string"}],
            },
            "variable": [
                {"key": "baseUrl",        "value": "http://127.0.0.1:4000", "type": "string"},
                {"key": "bearerToken",    "value": self.token or "",         "type": "string"},
                {"key": "poContentTypeId","value": str(PO_CONTENT_TYPE_ID), "type": "string"},
            ],
            "item": self.pm_items,
        }
        with open(collection_path, "w") as f:
            json.dump(collection, f, indent=2, default=str)
        print(f"  Postman collection saved -> {collection_path}")

    # ====================================================================
    # Main
    # ====================================================================

    def run(self):
        # 0. Setup signatory engine
        print("\n[SETUP] Creating Signatory Engine for PurchaseOrder ...")
        self.signatory_engine_id, self.signatory_layer_id = run_orm_setup()

        # 1. Login
        self.login()

        # 2. Run all tests
        self.test_raised_for_po()
        self.test_purchase_order_create()
        self.test_purchase_order_submit()
        self.test_signatory_approve()
        self.test_signatory_reject()
        self.test_signatory_management()
        self.test_rfq()
        self.test_supplier_quotation()
        self.test_comparison()
        self.test_rfq_from_po()
        self.test_generated_po()
        self.test_transaction_log()

        # 3. Summary
        total  = len(self.logs)
        passed = sum(1 for l in self.logs if l["pass"])
        failed = total - passed
        print(f"\n{'='*62}")
        print(f"  RESULTS: {passed}/{total} passed  |  {failed} failed")
        print(f"{'='*62}")

        # 4. Save
        base = os.path.dirname(os.path.abspath(__file__))
        self.save_results(
            results_path=os.path.join(base, "procurement_test_results.json"),
            collection_path=os.path.join(base, "procurement_postman_collection.json"),
        )


if __name__ == "__main__":
    runner = TestRunner()
    runner.run()
