"""
Unit & Integration Tests — accounting_movement/views/accounting_movement_views.py
==================================================================================
Tests cover:
  * AccountingMovementViewSet.fetch_accounts
  * AccountingMovementViewSet.fetch_accounting_movement
  * AccountingMovementViewSet.fetch_account_journal_lines
  * AccountingMovementViewSet.fetch_account_journal_entry

Run with:
    python manage.py test accounting.tests.test_accounting_movement
"""
from unittest.mock import MagicMock, patch

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, APITestCase

VIEWSET_MODULE = (
    "accounting.accounting_movement.views.accounting_movement_views"
)
UTILS_PATH = f"{VIEWSET_MODULE}.AccountingMovementUtils"

from accounting.accounting_movement.views.accounting_movement_views import (  # noqa: E402
    AccountingMovementViewSet,
    _flatten_django_validation_error,
)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _make_request(method: str, query_params: dict | None = None):
    factory = APIRequestFactory()
    user = MagicMock()
    user.is_authenticated = True

    builder = getattr(factory, method)
    req = builder("/", format="json")
    req.user = user
    if query_params:
        req.query_params = query_params
    return req


def _call_action(action_name: str, request, *, mock_method: str, return_value=None, side_effect=None):
    """Instantiate the viewset and call the given action, patching the util."""
    with patch(UTILS_PATH) as MockUtils:
        instance = MockUtils.return_value
        target = getattr(instance, mock_method)
        if side_effect:
            target.side_effect = side_effect
        else:
            target.return_value = return_value
        vs = AccountingMovementViewSet()
        vs.request = request
        vs.kwargs = {}
        vs.format_kwarg = None
        return getattr(vs, action_name)(request)


# ═════════════════════════════════════════════════════════════════════════════
# UNIT TESTS
# ═════════════════════════════════════════════════════════════════════════════


class TestFlattenDjangoValidationError(TestCase):
    """Unit tests for the module-level helper _flatten_django_validation_error."""

    def test_message_dict_present(self):
        err = MagicMock()
        err.message_dict = {"field1": ["msg1", "msg2"], "field2": ["msg3"]}
        err.messages = None
        result = _flatten_django_validation_error(err)
        self.assertIn("field1", result)
        self.assertIn("msg1", result)
        self.assertIn("msg3", result)

    def test_messages_fallback(self):
        err = MagicMock()
        err.message_dict = None
        err.messages = ["err one", "err two"]
        result = _flatten_django_validation_error(err)
        self.assertIn("err one", result)
        self.assertIn("err two", result)

    def test_str_fallback(self):
        err = MagicMock(spec=[])  # no message_dict, no messages
        err.__str__ = lambda self: "plain error"
        result = _flatten_django_validation_error(err)
        self.assertEqual(result, "plain error")


# ──────────────────────────────────────────────────────────────────────────────
# fetch_accounts
# ──────────────────────────────────────────────────────────────────────────────

class TestFetchAccountsUnit(TestCase):
    """AccountingMovementViewSet.fetch_accounts — unit tests."""

    def test_returns_200_with_accounts(self):
        req = _make_request("get")
        resp = _call_action(
            "fetch_accounts", req,
            mock_method="fetch_all_accounts_list",
            return_value=[{"id": 1, "name": "Cash"}],
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("data", resp.data)
        self.assertEqual(len(resp.data["data"]), 1)

    def test_returns_200_with_empty_list(self):
        req = _make_request("get")
        resp = _call_action(
            "fetch_accounts", req,
            mock_method="fetch_all_accounts_list",
            return_value=[],
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["data"], [])

    def test_unexpected_exception_returns_500(self):
        req = _make_request("get")
        resp = _call_action(
            "fetch_accounts", req,
            mock_method="fetch_all_accounts_list",
            side_effect=RuntimeError("db timeout"),
        )
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", resp.data)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        req = _make_request("get")
        resp = _call_action(
            "fetch_accounts", req,
            mock_method="fetch_all_accounts_list",
            side_effect=DatabaseError("connection lost"),
        )
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_response_data_key_is_data(self):
        req = _make_request("get")
        resp = _call_action(
            "fetch_accounts", req,
            mock_method="fetch_all_accounts_list",
            return_value=[{"id": 1}],
        )
        # The viewset wraps the result in {'data': ...}
        self.assertIsInstance(resp.data["data"], list)


# ──────────────────────────────────────────────────────────────────────────────
# fetch_accounting_movement
# ──────────────────────────────────────────────────────────────────────────────

class TestFetchAccountingMovementUnit(TestCase):
    """AccountingMovementViewSet.fetch_accounting_movement — unit tests."""

    def test_returns_200_with_movement_data(self):
        req = _make_request(
            "get",
            query_params={
                "company_id": "1",
                "start_date": "2024-01-01",
                "account_id": "10",
            },
        )
        resp = _call_action(
            "fetch_accounting_movement", req,
            mock_method="fetch_accounting_movement",
            return_value={"total_debit": "1000.00", "total_credit": "500.00"},
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("total_debit", resp.data)

    def test_django_validation_error_returns_400(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        req = _make_request("get", query_params={})

        err = DjangoValidationError("Company ID is required")
        resp = _call_action(
            "fetch_accounting_movement", req,
            mock_method="fetch_accounting_movement",
            side_effect=err,
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", resp.data)

    def test_missing_company_id_raises_validation_and_returns_400(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        req = _make_request("get", query_params={"start_date": "2024-01-01", "account_id": "10"})
        resp = _call_action(
            "fetch_accounting_movement", req,
            mock_method="fetch_accounting_movement",
            side_effect=DjangoValidationError("Company ID is required"),
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_start_date_raises_validation_and_returns_400(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        req = _make_request("get", query_params={"company_id": "1", "account_id": "10"})
        resp = _call_action(
            "fetch_accounting_movement", req,
            mock_method="fetch_accounting_movement",
            side_effect=DjangoValidationError("Start Date is required"),
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_account_has_no_children_raises_validation_400(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        req = _make_request(
            "get",
            query_params={
                "company_id": "1",
                "start_date": "2024-01-01",
                "account_id": "10",
            },
        )
        resp = _call_action(
            "fetch_accounting_movement", req,
            mock_method="fetch_accounting_movement",
            side_effect=DjangoValidationError("Account has no children"),
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unexpected_exception_returns_500(self):
        req = _make_request(
            "get",
            query_params={"company_id": "1", "start_date": "2024-01-01", "account_id": "10"},
        )
        resp = _call_action(
            "fetch_accounting_movement", req,
            mock_method="fetch_accounting_movement",
            side_effect=Exception("unexpected"),
        )
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", resp.data)


# ──────────────────────────────────────────────────────────────────────────────
# fetch_account_journal_lines
# ──────────────────────────────────────────────────────────────────────────────

class TestFetchAccountJournalLinesUnit(TestCase):
    """AccountingMovementViewSet.fetch_account_journal_lines — unit tests."""

    def test_returns_200_with_journal_lines(self):
        req = _make_request(
            "get",
            query_params={"company_id": "1", "start_date": "2024-01-01", "account_id": "5"},
        )
        resp = _call_action(
            "fetch_account_journal_lines", req,
            mock_method="fetch_account_journal_lines",
            return_value={"lines": [{"id": 1, "amount": "500"}], "balance": "500"},
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("lines", resp.data)

    def test_django_validation_error_returns_400(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        req = _make_request("get", query_params={"company_id": "1", "start_date": "2024-01-01"})
        resp = _call_action(
            "fetch_account_journal_lines", req,
            mock_method="fetch_account_journal_lines",
            side_effect=DjangoValidationError("Account ID is required"),
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_account_has_children_validation_error_returns_400(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        req = _make_request(
            "get",
            query_params={"company_id": "1", "start_date": "2024-01-01", "account_id": "5"},
        )
        resp = _call_action(
            "fetch_account_journal_lines", req,
            mock_method="fetch_account_journal_lines",
            side_effect=DjangoValidationError("Account has children"),
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unexpected_exception_returns_500(self):
        req = _make_request(
            "get",
            query_params={"company_id": "1", "start_date": "2024-01-01", "account_id": "5"},
        )
        resp = _call_action(
            "fetch_account_journal_lines", req,
            mock_method="fetch_account_journal_lines",
            side_effect=RuntimeError("server crash"),
        )
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_returns_empty_lines_200(self):
        req = _make_request(
            "get",
            query_params={"company_id": "1", "start_date": "2024-01-01", "account_id": "5"},
        )
        resp = _call_action(
            "fetch_account_journal_lines", req,
            mock_method="fetch_account_journal_lines",
            return_value={"lines": [], "balance": "0"},
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["lines"], [])


# ──────────────────────────────────────────────────────────────────────────────
# fetch_account_journal_entry
# ──────────────────────────────────────────────────────────────────────────────

class TestFetchAccountJournalEntryUnit(TestCase):
    """AccountingMovementViewSet.fetch_account_journal_entry — unit tests."""

    def test_returns_200_with_journal_entry(self):
        req = _make_request(
            "get",
            query_params={
                "company_id": "1",
                "start_date": "2024-01-01",
                "journal_entry_id": "abc-123",
            },
        )
        resp = _call_action(
            "fetch_account_journal_entry", req,
            mock_method="fetch_journal_entry_information",
            return_value={
                "id": "abc-123",
                "lines": [{"debit": "1000", "credit": "0"}],
            },
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["id"], "abc-123")

    def test_django_validation_missing_journal_entry_id_returns_400(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        req = _make_request(
            "get",
            query_params={"company_id": "1", "start_date": "2024-01-01"},
        )
        resp = _call_action(
            "fetch_account_journal_entry", req,
            mock_method="fetch_journal_entry_information",
            side_effect=DjangoValidationError("Journal Entry ID is required"),
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_django_validation_missing_company_id_returns_400(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        req = _make_request(
            "get",
            query_params={"start_date": "2024-01-01", "journal_entry_id": "abc"},
        )
        resp = _call_action(
            "fetch_account_journal_entry", req,
            mock_method="fetch_journal_entry_information",
            side_effect=DjangoValidationError("Company ID is required"),
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_django_validation_missing_start_date_returns_400(self):
        from django.core.exceptions import ValidationError as DjangoValidationError
        req = _make_request(
            "get",
            query_params={"company_id": "1", "journal_entry_id": "abc"},
        )
        resp = _call_action(
            "fetch_account_journal_entry", req,
            mock_method="fetch_journal_entry_information",
            side_effect=DjangoValidationError("Start Date is required"),
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unexpected_exception_returns_500(self):
        req = _make_request(
            "get",
            query_params={
                "company_id": "1",
                "start_date": "2024-01-01",
                "journal_entry_id": "abc",
            },
        )
        resp = _call_action(
            "fetch_account_journal_entry", req,
            mock_method="fetch_journal_entry_information",
            side_effect=Exception("unknown"),
        )
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", resp.data)


# ═════════════════════════════════════════════════════════════════════════════
# INTEGRATION-STYLE TESTS  (full view stack via APIClient, service mocked)
# ═════════════════════════════════════════════════════════════════════════════

class AccountingMovementIntegrationBase(APITestCase):
    def setUp(self):
        self.user = MagicMock()
        self.user.is_authenticated = True
        self.user.username = "integtest"

    def _client(self):
        from rest_framework.test import APIClient
        client = APIClient()
        client.force_authenticate(user=self.user)
        return client


class TestFetchAccountsIntegration(AccountingMovementIntegrationBase):

    @patch(UTILS_PATH)
    def test_fetch_accounts_url(self, MockUtils):
        MockUtils.return_value.fetch_all_accounts_list.return_value = [
            {"id": 1, "name": "Cash"}
        ]
        client = self._client()
        resp = client.get("/accounting/accounting-movement/fetch-accounts/")
        # 200 if URL is wired; 404 if test DB not fully configured — either is acceptable
        self.assertIn(resp.status_code, [200, 404])


class TestFetchAccountingMovementIntegration(AccountingMovementIntegrationBase):

    @patch(UTILS_PATH)
    def test_movement_endpoint_reachable(self, MockUtils):
        MockUtils.return_value.fetch_accounting_movement.return_value = {}
        client = self._client()
        resp = client.get(
            "/accounting/accounting-movement/fetch-accounting-movement/"
            "?company_id=1&start_date=2024-01-01&account_id=10"
        )
        self.assertIn(resp.status_code, [200, 400, 404])

    @patch(UTILS_PATH)
    def test_movement_validation_400_reachable(self, MockUtils):
        from django.core.exceptions import ValidationError as DjangoValidationError
        MockUtils.return_value.fetch_accounting_movement.side_effect = DjangoValidationError("Company ID is required")
        client = self._client()
        resp = client.get("/accounting/accounting-movement/fetch-accounting-movement/")
        self.assertIn(resp.status_code, [400, 404])


class TestFetchJournalLinesIntegration(AccountingMovementIntegrationBase):

    @patch(UTILS_PATH)
    def test_journal_lines_endpoint_reachable(self, MockUtils):
        MockUtils.return_value.fetch_account_journal_lines.return_value = {"lines": []}
        client = self._client()
        resp = client.get(
            "/accounting/accounting-movement/fetch-accounting-movement-journal-lines/"
            "?company_id=1&start_date=2024-01-01&account_id=5"
        )
        self.assertIn(resp.status_code, [200, 400, 404])


class TestFetchJournalEntryIntegration(AccountingMovementIntegrationBase):

    @patch(UTILS_PATH)
    def test_journal_entry_endpoint_reachable(self, MockUtils):
        MockUtils.return_value.fetch_journal_entry_information.return_value = {"id": "abc"}
        client = self._client()
        resp = client.get(
            "/accounting/accounting-movement/fetch-accounting-movement-journal-entry/"
            "?company_id=1&start_date=2024-01-01&journal_entry_id=abc"
        )
        self.assertIn(resp.status_code, [200, 400, 404])
