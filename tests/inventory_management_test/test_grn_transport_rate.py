"""
The GRN transport exchange rate is derived from Accounting → FX Rates, never typed.

Rate = latest FxRate (transport currency → base currency) dated on or before the
receive date; the inverse pair is used when only base → currency is stored. The base
currency itself, or no transport currency, is 1. A missing rate is a 400, and a rate
the client sends is ignored.
"""
from datetime import timedelta
from decimal import Decimal

from accounting.models import Currency, FxRate
from inventory_management.manage_material_recieve.models import GoodsReceiptNote, GoodsReceiptNoteLineItem

from .test_grn_workflow import GRNWorkflowBase, TODAY

GRN_URL = "/api/inventory-management/receiving/grn"


class GRNTransportRateTests(GRNWorkflowBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.usd = Currency.objects.create(company=cls.company, code="USD", name="US Dollar", symbol="$")

    def _rate(self, from_currency, to_currency, rate, on):
        fx = FxRate.objects.create(company=self.company, from_currency=from_currency,
                                   to_currency=to_currency, rate=Decimal(rate))
        # `date` is auto_now_add; back-date it the only way the model allows.
        FxRate.objects.filter(pk=fx.pk).update(date=on)

    def _create(self, currency=None, receive_date=TODAY, **extra):
        payload = {
            "purchase_order_id": str(self.po.pk),
            "warehouse_id": str(self.warehouse.pk),
            "challan_no": extra.pop("challan_no", "CHN-FX-1"),
            "receive_date": receive_date.isoformat(),
            **extra,
        }
        if currency is not None:
            payload["transport_cost_currency_id"] = str(currency.pk)
        return self.client.post(f"{GRN_URL}/create/", payload, format="json")

    def test_base_currency_is_one(self):
        response = self._create(self.currency)
        self.assertEqual(response.status_code, 201, response.data)
        grn = GoodsReceiptNote.objects.get(pk=response.data["data"]["id"])
        self.assertEqual(grn.transport_cost_exchange_rate, Decimal("1"))

    def test_no_currency_is_one(self):
        response = self._create()
        self.assertEqual(response.status_code, 201, response.data)
        grn = GoodsReceiptNote.objects.get(pk=response.data["data"]["id"])
        self.assertEqual(grn.transport_cost_exchange_rate, Decimal("1"))

    def test_latest_rate_on_or_before_the_receive_date(self):
        self._rate(self.usd, self.currency, "110.000", TODAY - timedelta(days=5))
        self._rate(self.usd, self.currency, "118.500", TODAY - timedelta(days=1))
        self._rate(self.usd, self.currency, "999.000", TODAY + timedelta(days=3))  # future: ignored
        response = self._create(self.usd)
        self.assertEqual(response.status_code, 201, response.data)
        grn = GoodsReceiptNote.objects.get(pk=response.data["data"]["id"])
        self.assertEqual(grn.transport_cost_exchange_rate, Decimal("118.500"))

    def test_older_receive_date_uses_the_older_rate(self):
        self._rate(self.usd, self.currency, "110.000", TODAY - timedelta(days=5))
        self._rate(self.usd, self.currency, "118.500", TODAY - timedelta(days=1))
        response = self._create(self.usd, receive_date=TODAY - timedelta(days=3))
        self.assertEqual(response.status_code, 201, response.data)
        grn = GoodsReceiptNote.objects.get(pk=response.data["data"]["id"])
        self.assertEqual(grn.transport_cost_exchange_rate, Decimal("110.000"))

    def test_inverse_pair(self):
        self._rate(self.currency, self.usd, "0.008", TODAY)
        response = self._create(self.usd)
        self.assertEqual(response.status_code, 201, response.data)
        grn = GoodsReceiptNote.objects.get(pk=response.data["data"]["id"])
        self.assertEqual(grn.transport_cost_exchange_rate, Decimal("125.000"))

    def test_missing_rate_is_rejected(self):
        response = self._create(self.usd)
        self.assertEqual(response.status_code, 400)
        self.assertIn("No exchange rate for USD → BDT", str(response.data))
        self.assertFalse(GoodsReceiptNote.objects.exists())

    def test_a_client_sent_rate_is_ignored(self):
        self._rate(self.usd, self.currency, "118.500", TODAY)
        response = self._create(self.usd, transport_cost_exchange_rate="1.000")
        self.assertEqual(response.status_code, 201, response.data)
        grn = GoodsReceiptNote.objects.get(pk=response.data["data"]["id"])
        self.assertEqual(grn.transport_cost_exchange_rate, Decimal("118.500"))

    def test_draft_update_rederives_the_rate_and_base_totals(self):
        self._rate(self.usd, self.currency, "120.000", TODAY)
        grn_id = self._create(self.currency).data["data"]["id"]
        added = self._add_line(grn_id)
        self.assertEqual(added.status_code, 201, added.data)
        GoodsReceiptNoteLineItem.objects.filter(grn_id=grn_id).update(transport_cost=Decimal("10.000"))

        response = self.client.patch(
            f"{GRN_URL}/{grn_id}/update/",
            {"transport_cost_currency_id": str(self.usd.pk), "transport_cost_exchange_rate": "5"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        grn = GoodsReceiptNote.objects.get(pk=grn_id)
        self.assertEqual(grn.transport_cost_exchange_rate, Decimal("120.000"))
        self.assertEqual(grn.total_transport_cost, Decimal("10.000"))
        self.assertEqual(grn.total_transport_cost_base, Decimal("1200.000"))

    def test_draft_update_to_a_currency_without_a_rate_is_rejected(self):
        grn_id = self._create(self.currency).data["data"]["id"]
        response = self.client.patch(
            f"{GRN_URL}/{grn_id}/update/",
            {"transport_cost_currency_id": str(self.usd.pk)}, format="json",
        )
        self.assertEqual(response.status_code, 400)
        grn = GoodsReceiptNote.objects.get(pk=grn_id)
        self.assertEqual(grn.transport_cost_currency_id, self.currency.pk)

    def test_preview_endpoint(self):
        self._rate(self.usd, self.currency, "118.500", TODAY)
        response = self.client.get(f"{GRN_URL}/transport-rate/", {
            "company_id": str(self.company.pk), "currency_id": str(self.usd.pk),
            "receive_date": TODAY.isoformat(),
        })
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Decimal(response.data["rate"]), Decimal("118.500"))

        missing = self.client.get(f"{GRN_URL}/transport-rate/", {
            "company_id": str(self.company.pk), "currency_id": str(self.usd.pk),
            "receive_date": (TODAY - timedelta(days=30)).isoformat(),
        })
        self.assertEqual(missing.status_code, 400)

    def test_utils_exposes_the_base_currency(self):
        response = self.client.get(f"{GRN_URL}/utils/", {
            "company_id": str(self.company.pk), "base_currency_id": "true",
        })
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(str(response.data["base_currency_id"]), str(self.currency.pk))
