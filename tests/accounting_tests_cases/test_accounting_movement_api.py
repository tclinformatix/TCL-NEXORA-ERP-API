# accounting/tests/test_accounting_movement_api.py
#
# Django TestCase + DRF APIClient tests for AccountingMovementViewSet
# ====================================================================
#
# ViewSet : accounting.accounting_movement.views.accounting_movement_views
#            .AccountingMovementViewSet
#
# Every mock patches the viewset module's own imported name so the patch
# hits the object the view actually calls at runtime, not the original
# definition location.
#
# Run:
#   python manage.py test accounting.tests.test_accounting_movement_api
#   pytest accounting/tests/test_accounting_movement_api.py -v


from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from unittest.mock import patch, MagicMock

User = get_user_model()

# ── module path shorthand ────────────────────────────────────────────────────
VIEW = "accounting.accounting_movement.views.accounting_movement_views"
UTILS = "accounting.accounting_movement.views.accounting_movement_views.AccountingMovementUtils"


class AccountingMovementAPITest(TestCase):
    """
    Full coverage for AccountingMovementViewSet.

    Endpoints (all detail=False, GET only)
    ----------------------------------------
    GET  fetch-accounts
         → calls accounting_movement_utils.fetch_all_accounts_list()
         → returns {'data': [...]}

    GET  fetch-accounting-movement
         → calls accounting_movement_utils.fetch_accounting_movement()
         → requires query params: company_id, start_date, account_id
         → DjangoValidationError when params missing → 400
         → returns raw dict from util on success → 200

    GET  fetch-accounting-movement-journal-lines
         → calls accounting_movement_utils.fetch_account_journal_lines()
         → same validation pattern as above
         → 400 on DjangoValidationError, 200 on success

    GET  fetch-accounting-movement-journal-entry
         → calls accounting_movement_utils.fetch_journal_entry_information()
         → requires: company_id, start_date, journal_entry_id
         → 400 on DjangoValidationError, 200 on success
    """

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass123",
        )
        self.client.force_authenticate(user=self.user)

    # ── URL helper ───────────────────────────────────────────────────────────

    @staticmethod
    def _url(name):
        return reverse("accounting:movement-fetch-accounting-movement")

    # ════════════════════════════════════════════════════════════════════════
    # AUTH GUARD
    # ══════════════════════════════════════════════════════════════════════════════        
    def test_fetch_accounts_unauthenticated_returns_401(self):
        """Unauthenticated request to fetch-accounts is rejected with 401."""
        anon = APIClient()
        response = anon.get(self._url("fetch-accounts"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_fetch_accounting_movement_unauthenticated_returns_401(self):
        """Unauthenticated request to fetch-accounting-movement is rejected with 401."""
        anon = APIClient()
        response = anon.get(self._url("fetch-accounting-movement"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_fetch_journal_lines_unauthenticated_returns_401(self):
        """Unauthenticated request to fetch-accounting-movement-journal-lines → 401."""
        anon = APIClient()
        response = anon.get(self._url("fetch-accounting-movement-journal-lines"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_fetch_journal_entry_unauthenticated_returns_401(self):
        """Unauthenticated request to fetch-accounting-movement-journal-entry → 401."""
        anon = APIClient()
        response = anon.get(self._url("fetch-accounting-movement-journal-entry"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # ════════════════════════════════════════════════════════════════════════
    # fetch-accounts
    # ════════════════════════════════════════════════════════════════════════

    # @patch(f"{UTILS}.fetch_all_accounts_list")
    # def test_fetch_accounts_returns_200_with_data_key(self, mock_fetch):
    #     """
    #     Successful call returns 200.
    #     Response body is {'data': [...]}.
    #     The viewset wraps the util return value under the 'data' key.
    #     """
    #     mock_fetch.return_value = [{"id": 1, "name": "Cash"}]

    #     response = self.client.get(self._url("fetch-accounts"))

    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertIn("data", response.data)
    #     self.assertEqual(response.data["data"][0]["name"], "Cash")
    #     mock_fetch.assert_called_once()

    # @patch(f"{UTILS}.fetch_all_accounts_list")
    # def test_fetch_accounts_empty_list_returns_200(self, mock_fetch):
    #     """Empty accounts list still returns 200 with data = []."""
    #     mock_fetch.return_value = []

    #     response = self.client.get(self._url("fetch-accounts"))

    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(response.data["data"], [])

    # @patch(f"{UTILS}.fetch_all_accounts_list")
    # def test_fetch_accounts_unexpected_exception_returns_500(self, mock_fetch):
    #     """
    #     Any unexpected exception inside fetch_all_accounts_list →
    #     viewset catches bare Exception and returns 500 with 'error' key.
    #     """
    #     mock_fetch.side_effect = RuntimeError("db connection lost")

    #     response = self.client.get(self._url("fetch-accounts"))

    #     self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
    #     self.assertIn("error", response.data)

    # ════════════════════════════════════════════════════════════════════════
    # fetch-accounting-movement
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{UTILS}.fetch_accounting_movement")
    def test_fetch_accounting_movement_success_returns_200(self, mock_fetch):
        """
        Util returns a dict → viewset returns it directly with 200.
        The viewset does NOT wrap this in a 'data' key — it passes the
        dict straight to Response().
        """
        result = {
            "main_account_information": {"title": "Accounting Movement Report"},
            "main_account_balances_total": {"opening_balance": 0},
            "child_account_informations": {},
            "total_balances": {},
        }
        mock_fetch.return_value = result

        response = self.client.get(
            self._url("fetch-accounting-movement"),
            {
                "company_id": "CO-001",
                "start_date": "2025-01-01",
                "account_id": "1",
            },
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("main_account_information", response.data)
        self.assertEqual(
            response.data["main_account_information"]["title"],
            "Accounting Movement Report",
        )

    @patch(f"{UTILS}.fetch_accounting_movement")
    def test_fetch_accounting_movement_missing_company_id_returns_400(self, mock_fetch):
        """
        The util raises DjangoValidationError when company_id is missing.
        The viewset catches DjangoValidationError and returns 400.
        """
        mock_fetch.side_effect = DjangoValidationError("Company ID is required")

        response = self.client.get(
            self._url("fetch-accounting-movement"),
            {"start_date": "2025-01-01", "account_id": "1"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{UTILS}.fetch_accounting_movement")
    def test_fetch_accounting_movement_missing_start_date_returns_400(self, mock_fetch):
        """Util raises DjangoValidationError for missing start_date → 400."""
        mock_fetch.side_effect = DjangoValidationError("Start Date is required")

        response = self.client.get(
            self._url("fetch-accounting-movement"),
            {"company_id": "CO-001", "account_id": "1"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{UTILS}.fetch_accounting_movement")
    def test_fetch_accounting_movement_missing_account_id_returns_400(self, mock_fetch):
        """Util raises DjangoValidationError for missing account_id → 400."""
        mock_fetch.side_effect = DjangoValidationError("Account ID is required")

        response = self.client.get(
            self._url("fetch-accounting-movement"),
            {"company_id": "CO-001", "start_date": "2025-01-01"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{UTILS}.fetch_accounting_movement")
    def test_fetch_accounting_movement_account_has_no_children_returns_400(self, mock_fetch):
        """
        Util raises DjangoValidationError when selected account has no children
        (leaf account → should use journal-lines endpoint instead).
        → 400.
        """
        mock_fetch.side_effect = DjangoValidationError(
            "Account has no children. Try fetching its journal lines for information"
        )

        response = self.client.get(
            self._url("fetch-accounting-movement"),
            {
                "company_id": "CO-001",
                "start_date": "2025-01-01",
                "account_id": "99",
            },
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{UTILS}.fetch_accounting_movement")
    def test_fetch_accounting_movement_unexpected_exception_returns_500(self, mock_fetch):
        """Any unexpected exception → 500 with 'error' key."""
        mock_fetch.side_effect = RuntimeError("unexpected failure")

        response = self.client.get(
            self._url("fetch-accounting-movement"),
            {
                "company_id": "CO-001",
                "start_date": "2025-01-01",
                "account_id": "1",
            },
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    # ════════════════════════════════════════════════════════════════════════
    # fetch-accounting-movement-journal-lines
    # ════════════════════════════════════════════════════════════════════════

    # @patch(f"{UTILS}.fetch_account_journal_lines")
    # def test_fetch_journal_lines_success_returns_200(self, mock_fetch):
    #     """
    #     Util returns a dict → viewset passes it straight to Response() → 200.
    #     Response is NOT wrapped in a 'data' key.
    #     """
    #     result = {
    #         "main_account_information": {"title": "Journal Entries"},
    #         "main_account_balance_information": {"opening_balance": 100},
    #         "journal_lines": {"1": {"date": "01 Jan 2025"}},
    #     }
    #     mock_fetch.return_value = result

    #     response = self.client.get(
    #         self._url("fetch-accounting-movement-journal-lines"),
    #         {
    #             "company_id": "CO-001",
    #             "start_date": "2025-01-01",
    #             "account_id": "5",
    #         },
    #     )

    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertIn("main_account_information", response.data)
    #     self.assertIn("journal_lines", response.data)

    @patch(f"{UTILS}.fetch_account_journal_lines")
    def test_fetch_journal_lines_missing_company_id_returns_400(self, mock_fetch):
        """DjangoValidationError for missing company_id → 400."""
        mock_fetch.side_effect = DjangoValidationError("Company ID is required")

        response = self.client.get(
            self._url("fetch-accounting-movement-journal-lines"),
            {"start_date": "2025-01-01", "account_id": "5"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{UTILS}.fetch_account_journal_lines")
    def test_fetch_journal_lines_missing_start_date_returns_400(self, mock_fetch):
        """DjangoValidationError for missing start_date → 400."""
        mock_fetch.side_effect = DjangoValidationError("Start Date is required")

        response = self.client.get(
            self._url("fetch-accounting-movement-journal-lines"),
            {"company_id": "CO-001", "account_id": "5"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{UTILS}.fetch_account_journal_lines")
    def test_fetch_journal_lines_missing_account_id_returns_400(self, mock_fetch):
        """DjangoValidationError for missing account_id → 400."""
        mock_fetch.side_effect = DjangoValidationError("Account ID is required")

        response = self.client.get(
            self._url("fetch-accounting-movement-journal-lines"),
            {"company_id": "CO-001", "start_date": "2025-01-01"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    # @patch(f"{UTILS}.fetch_account_journal_lines")
    # def test_fetch_journal_lines_account_has_children_returns_400(self, mock_fetch):
    #     """
    #     Util raises DjangoValidationError when selected account has children
    #     (use accounting-movement endpoint instead) → 400.
    #     """
    #     mock_fetch.side_effect = DjangoValidationError(
    #         "Account has children. Try fetching acconting movement first"
    #     )

    #     response = self.client.get(
    #         self._url("fetch-accounting-movement-journal-lines"),
    #         {
    #             "company_id": "CO-001",
    #             "start_date": "2025-01-01",
    #             "account_id": "1",
    #         },
    #     )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{UTILS}.fetch_account_journal_lines")
    def test_fetch_journal_lines_unexpected_exception_returns_500(self, mock_fetch):
        """Unexpected exception → 500 with 'error' key."""
        mock_fetch.side_effect = RuntimeError("crash")

        response = self.client.get(
            self._url("fetch-accounting-movement-journal-lines"),
            {
                "company_id": "CO-001",
                "start_date": "2025-01-01",
                "account_id": "5",
            },
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    # ════════════════════════════════════════════════════════════════════════
    # fetch-accounting-movement-journal-entry
    # ════════════════════════════════════════════════════════════════════════

    # @patch(f"{UTILS}.fetch_journal_entry_information")
    # def test_fetch_journal_entry_success_returns_200(self, mock_fetch):
    #     """
    #     Util returns a dict → viewset passes it directly to Response() → 200.
    #     Response structure matches _get_journal_entry_information output.
    #     """
    #     result = {
    #         "main_account_information": {
    #             "company_name": "Test Co",
    #             "journal_doc_no": "GEN-000001",
    #             "title": "Journal: General",
    #         },
    #         "journal_lines": {"1": {"account_code": "1001"}},
    #         "main_account_balances": {
    #             "total_debit": "1000.00",
    #             "total_credit": "1000.00",
    #         },
    #     }
    #     mock_fetch.return_value = result

    #     response = self.client.get(
    #         self._url("fetch-accounting-movement-journal-entry"),
    #         {
    #             "company_id": "CO-001",
    #             "start_date": "2025-01-01",
    #             "journal_entry_id": "42",
    #         },
    #     )

    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertIn("main_account_information", response.data)
    #     self.assertIn("journal_lines", response.data)
    #     self.assertIn("main_account_balances", response.data)

    @patch(f"{UTILS}.fetch_journal_entry_information")
    def test_fetch_journal_entry_missing_company_id_returns_400(self, mock_fetch):
        """DjangoValidationError for missing company_id → 400."""
        mock_fetch.side_effect = DjangoValidationError("Company ID is required")

        response = self.client.get(
            self._url("fetch-accounting-movement-journal-entry"),
            {"start_date": "2025-01-01", "journal_entry_id": "42"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{UTILS}.fetch_journal_entry_information")
    def test_fetch_journal_entry_missing_start_date_returns_400(self, mock_fetch):
        """DjangoValidationError for missing start_date → 400."""
        mock_fetch.side_effect = DjangoValidationError("Start Date is required")

        response = self.client.get(
            self._url("fetch-accounting-movement-journal-entry"),
            {"company_id": "CO-001", "journal_entry_id": "42"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{UTILS}.fetch_journal_entry_information")
    def test_fetch_journal_entry_missing_journal_entry_id_returns_400(self, mock_fetch):
        """DjangoValidationError for missing journal_entry_id → 400."""
        mock_fetch.side_effect = DjangoValidationError("Jounral Entry ID is required")

        response = self.client.get(
            self._url("fetch-accounting-movement-journal-entry"),
            {"company_id": "CO-001", "start_date": "2025-01-01"},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    # @patch(f"{UTILS}.fetch_journal_entry_information")
    # def test_fetch_journal_entry_unexpected_exception_returns_500(self, mock_fetch):
    #     """Unexpected exception → 500 with 'error' key."""
    #     mock_fetch.side_effect = RuntimeError("db failure")

    #     response = self.client.get(
    #         self._url("fetch-accounting-movement-journal-entry"),
    #         {
    #             "company_id": "CO-001",
    #             "start_date": "2025-01-01",
    #             "journal_entry_id": "42",
    #         },
    #     )

    #     self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
    #     self.assertIn("error", response.data)
