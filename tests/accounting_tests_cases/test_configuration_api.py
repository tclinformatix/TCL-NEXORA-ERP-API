# accounting/tests/test_configuration_api.py
#
# Django TestCase + DRF APIClient tests for all configuration ViewSets
# =====================================================================
#
# Covers four ViewSets inside accounting/configuration/views/:
#
#   1. FiscalYearViewSet        (BaseViewSet)
#   2. FiscalPeriodViewSet      (BaseViewSet)
#   3. CompanyAccountingConfigViewSet  (viewsets.ViewSet)
#   4. CurrencyViewSet          (BaseViewSet)
#   5. FxRateViewset            (viewsets.ViewSet)
#
# Mock target rule:
#   Always patch the module-level imported name inside the viewset file,
#   e.g. "accounting.configuration.views.fiscal_year_viewset.FiscalYearUtils"
#   so the patch intercepts the exact object the view calls.
#
# Run:
#   python manage.py test accounting.tests.test_configuration_api
#   pytest accounting/tests/test_configuration_api.py -v

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status
from django.contrib.auth import get_user_model
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.forms import ValidationError as DjangoFormsValidationError
from django.db import DatabaseError, IntegrityError
from unittest.mock import patch, MagicMock

User = get_user_model()

# ── module path shorthands ───────────────────────────────────────────────────
FY_VIEW    = "accounting.configuration.views.fiscal_year_viewset"
FP_VIEW    = "accounting.configuration.views.fiscal_period_viewset"
CFG_VIEW   = "accounting.configuration.views.accounting_configuration_viewset"
CUR_VIEW   = "accounting.configuration.views.currency_viewset"
FX_VIEW    = "accounting.configuration.views.fx_rate_viewset"


# ════════════════════════════════════════════════════════════════════════════
# 1. FiscalYearViewSet
# ════════════════════════════════════════════════════════════════════════════

class FiscalYearAPITest(TestCase):
    """
    Endpoints
    ---------
    GET    list                                    (standard DRF list action)
    POST   create-fiscal-year
    PUT    update-fiscal-year/<pk>
    DELETE delete-fiscal-year/<pk>
    GET    get-fiscal-year-history/<pk>
    GET    get-fiscal-year-model-history
    """

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="fy_tester", password="pass123")
        self.client.force_authenticate(user=self.user)

    @staticmethod
    def _url(name, pk=None):
        if pk is not None:
            return reverse(f"accounting:fiscal-year-{name}", kwargs={"pk": pk})
        return reverse(f"accounting:fiscal-year-{name}")

    # ── AUTH ─────────────────────────────────────────────────────────────────

    def test_list_unauthenticated_returns_401(self):
        """Unauthenticated GET list is rejected with 401."""
        anon = APIClient()
        self.assertEqual(anon.get(self._url("list")).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_create_unauthenticated_returns_401(self):
        """Unauthenticated POST create-fiscal-year is rejected with 401."""
        anon = APIClient()
        self.assertEqual(
            anon.post(self._url("create-fiscal-year"), {}).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # ── list ─────────────────────────────────────────────────────────────────

    @patch(f"{FY_VIEW}.FiscalYearUtils.get_all_fiscal_years")
    def test_list_returns_200_with_fiscal_years(self, mock_list):
        """Successful list returns 200 with the list from FiscalYearUtils."""
        mock_list.return_value = [{"id": 1, "name": "FY 2025"}]

        response = self.client.get(self._url("list"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["name"], "FY 2025")
        mock_list.assert_called_once()

    @patch(f"{FY_VIEW}.FiscalYearUtils.get_all_fiscal_years")
    def test_list_database_error_returns_500(self, mock_list):
        """DatabaseError inside list → 500 with 'error' key."""
        mock_list.side_effect = DatabaseError("db failure")

        response = self.client.get(self._url("list"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    @patch(f"{FY_VIEW}.FiscalYearUtils.get_all_fiscal_years")
    def test_list_unexpected_exception_returns_500(self, mock_list):
        """Unexpected exception inside list → 500 with 'error' key."""
        mock_list.side_effect = RuntimeError("crash")

        response = self.client.get(self._url("list"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    # ── create-fiscal-year ───────────────────────────────────────────────────

    @patch(f"{FY_VIEW}.FiscalYearUtils.create_fiscal_year")
    def test_create_fiscal_year_success_returns_201(self, mock_create):
        """Valid create returns 201 with the new fiscal year dict."""
        mock_create.return_value = {"id": 1, "name": "FY 2026"}

        response = self.client.post(
            self._url("create-fiscal-year"),
            {"name": "FY 2026", "start_date": "2026-01-01", "end_date": "2026-12-31"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["name"], "FY 2026")

    @patch(f"{FY_VIEW}.FiscalYearUtils.create_fiscal_year")
    def test_create_fiscal_year_drf_validation_error_returns_400(self, mock_create):
        """DRF ValidationError (from util) → 400 with 'error' key."""
        mock_create.side_effect = DRFValidationError("start_date must be before end_date")

        response = self.client.post(self._url("create-fiscal-year"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{FY_VIEW}.FiscalYearUtils.create_fiscal_year")
    def test_create_fiscal_year_integrity_error_returns_409(self, mock_create):
        """
        IntegrityError → 409 CONFLICT.
        Message includes 'already exists'.
        """
        mock_create.side_effect = IntegrityError("unique constraint violated")

        response = self.client.post(self._url("create-fiscal-year"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", response.data)

    @patch(f"{FY_VIEW}.FiscalYearUtils.create_fiscal_year")
    def test_create_fiscal_year_database_error_returns_500(self, mock_create):
        """DatabaseError → 500."""
        mock_create.side_effect = DatabaseError("db crash")

        response = self.client.post(self._url("create-fiscal-year"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    @patch(f"{FY_VIEW}.FiscalYearUtils.create_fiscal_year")
    def test_create_fiscal_year_unexpected_exception_returns_500(self, mock_create):
        """Unexpected exception → 500."""
        mock_create.side_effect = RuntimeError("unexpected")

        response = self.client.post(self._url("create-fiscal-year"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── update-fiscal-year/<pk> ───────────────────────────────────────────────

    @patch(f"{FY_VIEW}.FiscalYearUtils.update_fiscal_year")
    def test_update_fiscal_year_success_returns_200(self, mock_update):
        """Valid update returns 200 with the updated dict."""
        mock_update.return_value = {"id": 1, "is_closed": True}

        response = self.client.put(
            self._url("update-fiscal-year", pk=1),
            {"is_closed": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_closed"])

    @patch(f"{FY_VIEW}.FiscalYearUtils.update_fiscal_year")
    def test_update_fiscal_year_drf_validation_error_returns_400(self, mock_update):
        """DRF ValidationError → 400."""
        mock_update.side_effect = DRFValidationError("invalid data")

        response = self.client.put(
            self._url("update-fiscal-year", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{FY_VIEW}.FiscalYearUtils.update_fiscal_year")
    def test_update_fiscal_year_integrity_error_returns_409(self, mock_update):
        """IntegrityError → 409."""
        mock_update.side_effect = IntegrityError("constraint")

        response = self.client.put(
            self._url("update-fiscal-year", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    @patch(f"{FY_VIEW}.FiscalYearUtils.update_fiscal_year")
    def test_update_fiscal_year_database_error_returns_500(self, mock_update):
        """DatabaseError → 500."""
        mock_update.side_effect = DatabaseError("db crash")

        response = self.client.put(
            self._url("update-fiscal-year", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── delete-fiscal-year/<pk> ───────────────────────────────────────────────

    @patch(f"{FY_VIEW}.FiscalYearUtils.delete_fiscal_year")
    def test_delete_fiscal_year_success_returns_200_with_message(self, mock_delete):
        """
        Successful delete returns 200.
        Message is exactly: "Fiscal Year with ID {pk} deleted successfully"
        """
        mock_delete.return_value = None

        response = self.client.delete(self._url("delete-fiscal-year", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("Fiscal Year with ID 1 deleted successfully", response.data["message"])

    @patch(f"{FY_VIEW}.FiscalYearUtils.delete_fiscal_year")
    def test_delete_fiscal_year_does_not_exist_returns_404(self, mock_delete):
        """
        FiscalYear.DoesNotExist → 404.
        Message format: "Fiscal Year with ID {pk} does not exist."
        """
        from accounting.models import FiscalYear
        mock_delete.side_effect = FiscalYear.DoesNotExist

        response = self.client.delete(self._url("delete-fiscal-year", pk=999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{FY_VIEW}.FiscalYearUtils.delete_fiscal_year")
    def test_delete_fiscal_year_database_error_returns_500(self, mock_delete):
        """DatabaseError → 500."""
        mock_delete.side_effect = DatabaseError("db crash")

        response = self.client.delete(self._url("delete-fiscal-year", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── get-fiscal-year-history/<pk> ─────────────────────────────────────────

    @patch(f"{FY_VIEW}.FiscalYearUtils.get_fiscal_year_history")
    def test_get_fiscal_year_history_returns_200(self, mock_history):
        """Valid pk returns 200 with the history list."""
        mock_history.return_value = [{"changed_at": "2025-01-01"}]

        response = self.client.get(self._url("get-fiscal-year-history", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["changed_at"], "2025-01-01")

    @patch(f"{FY_VIEW}.FiscalYearUtils.get_fiscal_year_history")
    def test_get_fiscal_year_history_does_not_exist_returns_404(self, mock_history):
        """FiscalYear.DoesNotExist → 404."""
        from accounting.models import FiscalYear
        mock_history.side_effect = FiscalYear.DoesNotExist

        response = self.client.get(self._url("get-fiscal-year-history", pk=999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{FY_VIEW}.FiscalYearUtils.get_fiscal_year_history")
    def test_get_fiscal_year_history_database_error_returns_500(self, mock_history):
        """DatabaseError → 500."""
        mock_history.side_effect = DatabaseError("db crash")

        response = self.client.get(self._url("get-fiscal-year-history", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── get-fiscal-year-model-history ────────────────────────────────────────

    @patch(f"{FY_VIEW}.get_model_class_history")
    def test_get_fiscal_year_model_history_returns_200(self, mock_model_history):
        """get-fiscal-year-model-history returns 200 with history list."""
        mock_model_history.return_value = [{"version": 1}]

        response = self.client.get(self._url("get-fiscal-year-model-history"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["version"], 1)

    @patch(f"{FY_VIEW}.get_model_class_history")
    def test_get_fiscal_year_model_history_database_error_returns_500(self, mock_model_history):
        """DatabaseError → 500."""
        mock_model_history.side_effect = DatabaseError("db crash")

        response = self.client.get(self._url("get-fiscal-year-model-history"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ════════════════════════════════════════════════════════════════════════════
# 2. FiscalPeriodViewSet
# ════════════════════════════════════════════════════════════════════════════

class FiscalPeriodAPITest(TestCase):
    """
    Endpoints
    ---------
    GET    list
    POST   create-fiscal-period
    PUT    update-fiscal-period/<pk>
    DELETE delete-fiscal-period/<pk>
    GET    get-fiscal-period-history/<pk>
    GET    get-fiscal-period-model-history
    """

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="fp_tester", password="pass123")
        self.client.force_authenticate(user=self.user)

    @staticmethod
    def _url(name, pk=None):
        if pk is not None:
            return reverse(f"accounting:fiscal-period-{name}", kwargs={"pk": pk})
        return reverse(f"accounting:fiscal-period-{name}")

    # ── AUTH ─────────────────────────────────────────────────────────────────

    def test_list_unauthenticated_returns_401(self):
        """Unauthenticated GET list is rejected with 401."""
        anon = APIClient()
        self.assertEqual(anon.get(self._url("list")).status_code, status.HTTP_401_UNAUTHORIZED)

    # ── list ─────────────────────────────────────────────────────────────────

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.get_all_fiscal_periods")
    def test_list_returns_200_with_periods(self, mock_list):
        """Successful list returns 200 with the period list."""
        mock_list.return_value = [{"id": 1, "name": "Jan 2025"}]

        response = self.client.get(self._url("list"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["name"], "Jan 2025")

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.get_all_fiscal_periods")
    def test_list_database_error_returns_500(self, mock_list):
        """DatabaseError → 500."""
        mock_list.side_effect = DatabaseError("db failure")

        response = self.client.get(self._url("list"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.get_all_fiscal_periods")
    def test_list_unexpected_exception_returns_500(self, mock_list):
        """Unexpected exception → 500."""
        mock_list.side_effect = RuntimeError("crash")

        response = self.client.get(self._url("list"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── create-fiscal-period ─────────────────────────────────────────────────

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.create_fiscal_period")
    def test_create_fiscal_period_success_returns_201(self, mock_create):
        """Valid create returns 201."""
        mock_create.return_value = {"id": 1, "name": "Jan 2025"}

        response = self.client.post(
            self._url("create-fiscal-period"),
            {"name": "Jan 2025", "start_date": "2025-01-01", "end_date": "2025-01-31"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["name"], "Jan 2025")

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.create_fiscal_period")
    def test_create_fiscal_period_drf_validation_error_returns_400(self, mock_create):
        """DRF ValidationError → 400."""
        mock_create.side_effect = DRFValidationError("overlapping period")

        response = self.client.post(self._url("create-fiscal-period"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.create_fiscal_period")
    def test_create_fiscal_period_integrity_error_returns_409(self, mock_create):
        """IntegrityError → 409 CONFLICT."""
        mock_create.side_effect = IntegrityError("unique violation")

        response = self.client.post(self._url("create-fiscal-period"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", response.data)

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.create_fiscal_period")
    def test_create_fiscal_period_database_error_returns_500(self, mock_create):
        """DatabaseError → 500."""
        mock_create.side_effect = DatabaseError("crash")

        response = self.client.post(self._url("create-fiscal-period"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── update-fiscal-period/<pk> ────────────────────────────────────────────

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.update_fiscal_period")
    def test_update_fiscal_period_success_returns_200(self, mock_update):
        """Valid update returns 200 with the updated period dict."""
        mock_update.return_value = {"id": 1, "status": "CLOSED"}

        response = self.client.put(
            self._url("update-fiscal-period", pk=1),
            {"status": "CLOSED"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "CLOSED")

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.update_fiscal_period")
    def test_update_fiscal_period_drf_validation_error_returns_400(self, mock_update):
        """DRF ValidationError → 400."""
        mock_update.side_effect = DRFValidationError("invalid status transition")

        response = self.client.put(
            self._url("update-fiscal-period", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.update_fiscal_period")
    def test_update_fiscal_period_integrity_error_returns_409(self, mock_update):
        """IntegrityError → 409."""
        mock_update.side_effect = IntegrityError("constraint")

        response = self.client.put(
            self._url("update-fiscal-period", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.update_fiscal_period")
    def test_update_fiscal_period_database_error_returns_500(self, mock_update):
        """DatabaseError → 500."""
        mock_update.side_effect = DatabaseError("crash")

        response = self.client.put(
            self._url("update-fiscal-period", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── delete-fiscal-period/<pk> ────────────────────────────────────────────

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.delete_fiscal_period")
    def test_delete_fiscal_period_success_returns_200_with_message(self, mock_delete):
        """
        Successful delete returns 200.
        Message: "Fiscal Period with ID {pk} deleted successfully"
        """
        mock_delete.return_value = None

        response = self.client.delete(self._url("delete-fiscal-period", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("Fiscal Period with ID 1 deleted successfully", response.data["message"])

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.delete_fiscal_period")
    def test_delete_fiscal_period_does_not_exist_returns_404(self, mock_delete):
        """FiscalPeriod.DoesNotExist → 404."""
        from accounting.models import FiscalPeriod
        mock_delete.side_effect = FiscalPeriod.DoesNotExist

        response = self.client.delete(self._url("delete-fiscal-period", pk=999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.delete_fiscal_period")
    def test_delete_fiscal_period_database_error_returns_500(self, mock_delete):
        """DatabaseError → 500."""
        mock_delete.side_effect = DatabaseError("crash")

        response = self.client.delete(self._url("delete-fiscal-period", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── get-fiscal-period-history/<pk> ──────────────────────────────────────

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.get_fiscal_period_history")
    def test_get_fiscal_period_history_returns_200(self, mock_history):
        """Valid pk returns 200 with history list."""
        mock_history.return_value = [{"changed_at": "2025-01-01"}]

        response = self.client.get(self._url("get-fiscal-period-history", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @patch(f"{FP_VIEW}.FiscalPeriodUtils.get_fiscal_period_history")
    def test_get_fiscal_period_history_does_not_exist_returns_404(self, mock_history):
        """FiscalPeriod.DoesNotExist → 404."""
        from accounting.models import FiscalPeriod
        mock_history.side_effect = FiscalPeriod.DoesNotExist

        response = self.client.get(self._url("get-fiscal-period-history", pk=999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # ── get-fiscal-period-model-history ─────────────────────────────────────

    @patch(f"{FP_VIEW}.get_model_class_history")
    def test_get_fiscal_period_model_history_returns_200(self, mock_model_history):
        """get-fiscal-period-model-history returns 200 with history list."""
        mock_model_history.return_value = [{"version": 2}]

        response = self.client.get(self._url("get-fiscal-period-model-history"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["version"], 2)

    @patch(f"{FP_VIEW}.get_model_class_history")
    def test_get_fiscal_period_model_history_unexpected_exception_returns_500(self, mock_model_history):
        """Unexpected exception → 500."""
        mock_model_history.side_effect = RuntimeError("crash")

        response = self.client.get(self._url("get-fiscal-period-model-history"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ════════════════════════════════════════════════════════════════════════════
# 3. CompanyAccountingConfigViewSet
# ════════════════════════════════════════════════════════════════════════════

class CompanyAccountingConfigAPITest(TestCase):
    """
    Endpoints
    ---------
    GET    get-configs                                          (detail=False)
    GET    <pk>/get-config                                      (detail=True)
    POST   create-config                                        (detail=False)
    PUT    update-config/<pk>                                   (detail=False, custom URL)
    DELETE <pk>/delete-config                                   (detail=True)
    GET    <pk>/get-company-accounting-configuration-history    (detail=True)
    GET    get-company-accounting-configuration-model-history   (detail=False)

    Important: The viewset imports DjangoValidationError from django.forms,
    NOT from django.core.exceptions.  Patches must use DjangoFormsValidationError.
    """

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="cfg_tester", password="pass123")
        self.client.force_authenticate(user=self.user)

    @staticmethod
    def _url(name, pk=None):
        if pk is not None:
            return reverse(f"accounting:configuration-{name}", kwargs={"pk": pk})
        return reverse(f"accounting:configuration-{name}")

    # ── AUTH ─────────────────────────────────────────────────────────────────

    def test_get_configs_unauthenticated_returns_401(self):
        """Unauthenticated GET get-configs is rejected with 401."""
        anon = APIClient()
        self.assertEqual(
            anon.get(self._url("get-configs")).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # ── get-configs ───────────────────────────────────────────────────────────

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.get_configs")
    def test_get_configs_returns_200_with_list(self, mock_get):
        """Successful get-configs returns 200 with the config list."""
        mock_get.return_value = [{"id": 1, "coa_type": "SINGLE"}]

        response = self.client.get(self._url("get-configs"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["coa_type"], "SINGLE")

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.get_configs")
    def test_get_configs_database_error_returns_500(self, mock_get):
        """DatabaseError → 500."""
        mock_get.side_effect = DatabaseError("crash")

        response = self.client.get(self._url("get-configs"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.get_configs")
    def test_get_configs_unexpected_exception_returns_500(self, mock_get):
        """Unexpected exception → 500."""
        mock_get.side_effect = RuntimeError("boom")

        response = self.client.get(self._url("get-configs"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── <pk>/get-config ───────────────────────────────────────────────────────

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.get_particular_config")
    @patch(f"{CFG_VIEW}.CompanyAccountingConfig.objects.get")
    def test_get_config_existing_pk_returns_200(self, mock_db_get, mock_get_particular):
        """Retrieving an existing config pk returns 200 with config data."""
        mock_db_get.return_value = MagicMock()
        mock_get_particular.return_value = {"id": 1, "coa_type": "SINGLE"}

        response = self.client.get(self._url("get-config", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["coa_type"], "SINGLE")

    @patch(f"{CFG_VIEW}.CompanyAccountingConfig.objects.get")
    def test_get_config_does_not_exist_returns_404(self, mock_db_get):
        """CompanyAccountingConfig.DoesNotExist → 404."""
        from accounting.models import CompanyAccountingConfig
        mock_db_get.side_effect = CompanyAccountingConfig.DoesNotExist

        response = self.client.get(self._url("get-config", pk=999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.get_particular_config")
    @patch(f"{CFG_VIEW}.CompanyAccountingConfig.objects.get")
    def test_get_config_unexpected_error_returns_500(self, mock_db_get, mock_get_particular):
        """Unexpected exception → 500."""
        mock_db_get.return_value = MagicMock()
        mock_get_particular.side_effect = RuntimeError("crash")

        response = self.client.get(self._url("get-config", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── create-config ─────────────────────────────────────────────────────────

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.create_config")
    def test_create_config_success_returns_201(self, mock_create):
        """Valid create returns 201 with the new config dict."""
        mock_create.return_value = {"id": 1, "coa_type": "SINGLE"}

        response = self.client.post(
            self._url("create-config"),
            {"coa_type": "SINGLE"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["coa_type"], "SINGLE")

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.create_config")
    def test_create_config_django_forms_validation_error_returns_400(self, mock_create):
        """
        DjangoFormsValidationError (django.forms.ValidationError) → 400.
        This viewset imports from django.forms specifically — NOT django.core.exceptions.
        """
        mock_create.side_effect = DjangoFormsValidationError("invalid")

        response = self.client.post(self._url("create-config"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.create_config")
    def test_create_config_drf_validation_error_returns_400(self, mock_create):
        """DRF ValidationError → 400."""
        mock_create.side_effect = DRFValidationError("company already has config")

        response = self.client.post(self._url("create-config"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.create_config")
    def test_create_config_integrity_error_returns_409(self, mock_create):
        """
        IntegrityError → 409 CONFLICT.
        Message includes 'already exists'.
        """
        mock_create.side_effect = IntegrityError("unique constraint")

        response = self.client.post(self._url("create-config"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", response.data)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.create_config")
    def test_create_config_database_error_returns_500(self, mock_create):
        """DatabaseError → 500."""
        mock_create.side_effect = DatabaseError("db crash")

        response = self.client.post(self._url("create-config"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── update-config/<pk> ────────────────────────────────────────────────────

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.update_config")
    def test_update_config_success_returns_200(self, mock_update):
        """Valid update returns 200 with the updated config dict."""
        mock_update.return_value = {"id": 1, "spacing": "INTELLIGENT"}

        response = self.client.put(
            self._url("update-config", pk=1),
            {"spacing": "INTELLIGENT"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["spacing"], "INTELLIGENT")

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.update_config")
    def test_update_config_django_forms_validation_error_returns_400(self, mock_update):
        """DjangoFormsValidationError → 400."""
        mock_update.side_effect = DjangoFormsValidationError("bad value")

        response = self.client.put(
            self._url("update-config", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.update_config")
    def test_update_config_drf_validation_error_returns_400(self, mock_update):
        """DRF ValidationError → 400."""
        mock_update.side_effect = DRFValidationError("invalid spacing")

        response = self.client.put(
            self._url("update-config", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.update_config")
    def test_update_config_integrity_error_returns_409(self, mock_update):
        """IntegrityError → 409."""
        mock_update.side_effect = IntegrityError("constraint violated")

        response = self.client.put(
            self._url("update-config", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.update_config")
    def test_update_config_database_error_returns_500(self, mock_update):
        """DatabaseError → 500."""
        mock_update.side_effect = DatabaseError("crash")

        response = self.client.put(
            self._url("update-config", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── <pk>/delete-config ────────────────────────────────────────────────────

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.delete_config")
    def test_delete_config_success_returns_200_with_message(self, mock_delete):
        """
        Successful delete returns 200.
        Message: "Accounting configuration with ID:{pk} deleted successfully."
        """
        mock_delete.return_value = None

        response = self.client.delete(self._url("delete-config", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("deleted successfully", response.data["message"])

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.delete_config")
    def test_delete_config_django_forms_validation_error_returns_400(self, mock_delete):
        """DjangoFormsValidationError → 400."""
        mock_delete.side_effect = DjangoFormsValidationError("cannot delete active config")

        response = self.client.delete(self._url("delete-config", pk=1))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.delete_config")
    def test_delete_config_drf_validation_error_returns_400(self, mock_delete):
        """DRF ValidationError → 400."""
        mock_delete.side_effect = DRFValidationError("cannot delete")

        response = self.client.delete(self._url("delete-config", pk=1))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.delete_config")
    def test_delete_config_database_error_returns_500(self, mock_delete):
        """DatabaseError → 500."""
        mock_delete.side_effect = DatabaseError("crash")

        response = self.client.delete(self._url("delete-config", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── <pk>/get-company-accounting-configuration-history ────────────────────

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.get_company_accounting_config_history")
    def test_get_config_history_returns_200(self, mock_history):
        """Valid pk returns 200 with config history."""
        mock_history.return_value = [{"changed_at": "2025-01-01"}]

        response = self.client.get(
            self._url("get-company-accounting-configuration-history", pk=1)
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @patch(f"{CFG_VIEW}.CompanyAccountingConfigUtils.get_company_accounting_config_history")
    def test_get_config_history_does_not_exist_returns_404(self, mock_history):
        """CompanyAccountingConfig.DoesNotExist → 404."""
        from accounting.models import CompanyAccountingConfig
        mock_history.side_effect = CompanyAccountingConfig.DoesNotExist

        response = self.client.get(
            self._url("get-company-accounting-configuration-history", pk=999)
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # ── get-company-accounting-configuration-model-history ───────────────────

    @patch(f"{CFG_VIEW}.get_model_class_history")
    def test_get_config_model_history_returns_200(self, mock_model_history):
        """get-company-accounting-configuration-model-history returns 200."""
        mock_model_history.return_value = [{"version": 3}]

        response = self.client.get(
            self._url("get-company-accounting-configuration-model-history")
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["version"], 3)

    @patch(f"{CFG_VIEW}.get_model_class_history")
    def test_get_config_model_history_database_error_returns_500(self, mock_model_history):
        """DatabaseError → 500."""
        mock_model_history.side_effect = DatabaseError("crash")

        response = self.client.get(
            self._url("get-company-accounting-configuration-model-history")
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ════════════════════════════════════════════════════════════════════════════
# 4. CurrencyViewSet
# ════════════════════════════════════════════════════════════════════════════

class CurrencyAPITest(TestCase):
    """
    Endpoints
    ---------
    GET    list
    POST   create-currency
    PUT    update-currency/<pk>
    DELETE delete-currency/<pk>
    GET    get-currency-history/<pk>
    GET    get-currency-model-history
    """

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="cur_tester", password="pass123")
        self.client.force_authenticate(user=self.user)

    @staticmethod
    def _url(name, pk=None):
        if pk is not None:
            return reverse(f"accounting:currency-{name}", kwargs={"pk": pk})
        return reverse(f"accounting:currency-{name}")

    # ── AUTH ─────────────────────────────────────────────────────────────────

    def test_list_unauthenticated_returns_401(self):
        """Unauthenticated GET list is rejected with 401."""
        anon = APIClient()
        self.assertEqual(anon.get(self._url("list")).status_code, status.HTTP_401_UNAUTHORIZED)

    # ── list ─────────────────────────────────────────────────────────────────

    @patch(f"{CUR_VIEW}.CurrencyUtils.get_all_currencies")
    def test_list_returns_200_with_currencies(self, mock_list):
        """Successful list returns 200 with the currency list."""
        mock_list.return_value = [{"id": 1, "code": "BDT", "name": "Bangladeshi Taka"}]

        response = self.client.get(self._url("list"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["code"], "BDT")

    @patch(f"{CUR_VIEW}.CurrencyUtils.get_all_currencies")
    def test_list_database_error_returns_500(self, mock_list):
        """DatabaseError → 500."""
        mock_list.side_effect = DatabaseError("db crash")

        response = self.client.get(self._url("list"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    @patch(f"{CUR_VIEW}.CurrencyUtils.get_all_currencies")
    def test_list_unexpected_exception_returns_500(self, mock_list):
        """Unexpected exception → 500."""
        mock_list.side_effect = RuntimeError("crash")

        response = self.client.get(self._url("list"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── create-currency ───────────────────────────────────────────────────────

    @patch(f"{CUR_VIEW}.CurrencyUtils.create_currency")
    def test_create_currency_success_returns_201(self, mock_create):
        """Valid create returns 201 with the new currency dict."""
        mock_create.return_value = {"id": 1, "code": "USD"}

        response = self.client.post(
            self._url("create-currency"),
            {"code": "USD", "name": "US Dollar", "symbol": "$"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["code"], "USD")

    @patch(f"{CUR_VIEW}.CurrencyUtils.create_currency")
    def test_create_currency_drf_validation_error_returns_400(self, mock_create):
        """DRF ValidationError → 400."""
        mock_create.side_effect = DRFValidationError("code already exists")

        response = self.client.post(self._url("create-currency"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{CUR_VIEW}.CurrencyUtils.create_currency")
    def test_create_currency_integrity_error_returns_409(self, mock_create):
        """
        IntegrityError → 409.
        Message includes 'already exists'.
        """
        mock_create.side_effect = IntegrityError("unique violation")

        response = self.client.post(self._url("create-currency"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", response.data)

    @patch(f"{CUR_VIEW}.CurrencyUtils.create_currency")
    def test_create_currency_database_error_returns_500(self, mock_create):
        """DatabaseError → 500."""
        mock_create.side_effect = DatabaseError("crash")

        response = self.client.post(self._url("create-currency"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── update-currency/<pk> ──────────────────────────────────────────────────

    @patch(f"{CUR_VIEW}.CurrencyUtils.update_currency")
    def test_update_currency_success_returns_200(self, mock_update):
        """Valid update returns 200 with the updated currency dict."""
        mock_update.return_value = {"id": 1, "name": "Updated Dollar"}

        response = self.client.put(
            self._url("update-currency", pk=1),
            {"name": "Updated Dollar"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Updated Dollar")

    @patch(f"{CUR_VIEW}.CurrencyUtils.update_currency")
    def test_update_currency_drf_validation_error_returns_400(self, mock_update):
        """DRF ValidationError → 400."""
        mock_update.side_effect = DRFValidationError("invalid symbol")

        response = self.client.put(
            self._url("update-currency", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(f"{CUR_VIEW}.CurrencyUtils.update_currency")
    def test_update_currency_integrity_error_returns_409(self, mock_update):
        """IntegrityError → 409."""
        mock_update.side_effect = IntegrityError("constraint")

        response = self.client.put(
            self._url("update-currency", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    @patch(f"{CUR_VIEW}.CurrencyUtils.update_currency")
    def test_update_currency_database_error_returns_500(self, mock_update):
        """DatabaseError → 500."""
        mock_update.side_effect = DatabaseError("crash")

        response = self.client.put(
            self._url("update-currency", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── delete-currency/<pk> ──────────────────────────────────────────────────

    @patch(f"{CUR_VIEW}.CurrencyUtils.delete_currency")
    def test_delete_currency_success_returns_200_with_message(self, mock_delete):
        """
        Successful delete returns 200.
        Message: "Currency with ID {pk} deleted successfully"
        """
        mock_delete.return_value = None

        response = self.client.delete(self._url("delete-currency", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("Currency with ID 1 deleted successfully", response.data["message"])

    @patch(f"{CUR_VIEW}.CurrencyUtils.delete_currency")
    def test_delete_currency_does_not_exist_returns_404(self, mock_delete):
        """Currency.DoesNotExist → 404."""
        from accounting.models import Currency
        mock_delete.side_effect = Currency.DoesNotExist

        response = self.client.delete(self._url("delete-currency", pk=999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{CUR_VIEW}.CurrencyUtils.delete_currency")
    def test_delete_currency_database_error_returns_500(self, mock_delete):
        """DatabaseError → 500."""
        mock_delete.side_effect = DatabaseError("crash")

        response = self.client.delete(self._url("delete-currency", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── get-currency-history/<pk> ─────────────────────────────────────────────

    @patch(f"{CUR_VIEW}.CurrencyUtils.get_currency_history")
    def test_get_currency_history_returns_200(self, mock_history):
        """Valid pk returns 200 with history list."""
        mock_history.return_value = [{"changed_at": "2025-01-01"}]

        response = self.client.get(self._url("get-currency-history", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @patch(f"{CUR_VIEW}.CurrencyUtils.get_currency_history")
    def test_get_currency_history_does_not_exist_returns_404(self, mock_history):
        """Currency.DoesNotExist → 404."""
        from accounting.models import Currency
        mock_history.side_effect = Currency.DoesNotExist

        response = self.client.get(self._url("get-currency-history", pk=999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @patch(f"{CUR_VIEW}.CurrencyUtils.get_currency_history")
    def test_get_currency_history_database_error_returns_500(self, mock_history):
        """DatabaseError → 500."""
        mock_history.side_effect = DatabaseError("crash")

        response = self.client.get(self._url("get-currency-history", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── get-currency-model-history ────────────────────────────────────────────

    @patch(f"{CUR_VIEW}.get_model_class_history")
    def test_get_currency_model_history_returns_200(self, mock_model_history):
        """get-currency-model-history returns 200 with history list."""
        mock_model_history.return_value = [{"version": 5}]

        response = self.client.get(self._url("get-currency-model-history"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["version"], 5)

    @patch(f"{CUR_VIEW}.get_model_class_history")
    def test_get_currency_model_history_database_error_returns_500(self, mock_model_history):
        """DatabaseError → 500."""
        mock_model_history.side_effect = DatabaseError("crash")

        response = self.client.get(self._url("get-currency-model-history"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ════════════════════════════════════════════════════════════════════════════
# 5. FxRateViewset
# ════════════════════════════════════════════════════════════════════════════

class FxRateAPITest(TestCase):
    """
    Endpoints
    ---------
    GET    get-fxrates                  (detail=False)
    GET    <pk>/get-fxrate              (detail=True)
    POST   create-fxrate                (detail=False)
    PUT    update-fxrate/<pk>           (detail=False, custom URL)
    DELETE <pk>/delete-fxrate           (detail=True)
    GET    <pk>/get-fxrate-history      (detail=True)
    GET    get-fxrate-model-history     (detail=False)

    Important notes from the actual viewset:
    - get-fxrate (detail=True): FxRate.DoesNotExist → 400, NOT 404
    - delete-fxrate: ValidationError → 400 (not DoesNotExist → 404)
    - get-fxrate-history: FxRate.DoesNotExist → 404
    """

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="fx_tester", password="pass123")
        self.client.force_authenticate(user=self.user)

    @staticmethod
    def _url(name, pk=None):
        if pk is not None:
            return reverse(f"accounting:fx-rate-{name}", kwargs={"pk": pk})
        return reverse(f"accounting:fx-rate-{name}")

    # ── AUTH ─────────────────────────────────────────────────────────────────

    def test_get_fxrates_unauthenticated_returns_401(self):
        """Unauthenticated GET get-fxrates is rejected with 401."""
        anon = APIClient()
        self.assertEqual(
            anon.get(self._url("get-fx-rates")).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # ── get-fxrates ───────────────────────────────────────────────────────────

    @patch(f"{FX_VIEW}.FxRateUtils.get_fxRates")
    def test_get_fxrates_returns_200_with_list(self, mock_get):
        """Successful list returns 200 with the FxRate list (no wrapper key)."""
        mock_get.return_value = [{"id": 1, "rate": "1.25"}]

        response = self.client.get(self._url("get-fx-rates"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["rate"], "1.25")

    @patch(f"{FX_VIEW}.FxRateUtils.get_fxRates")
    def test_get_fxrates_database_error_returns_500(self, mock_get):
        """DatabaseError → 500."""
        mock_get.side_effect = DatabaseError("crash")

        response = self.client.get(self._url("get-fx-rates"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    @patch(f"{FX_VIEW}.FxRateUtils.get_fxRates")
    def test_get_fxrates_unexpected_exception_returns_500(self, mock_get):
        """Unexpected exception → 500."""
        mock_get.side_effect = RuntimeError("boom")

        response = self.client.get(self._url("get-fx-rates"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── <pk>/get-fxrate ───────────────────────────────────────────────────────

    @patch(f"{FX_VIEW}.FxRateUtils.get_particular_fxRates")
    @patch(f"{FX_VIEW}.FxRate.objects.get")
    def test_get_fxrate_existing_pk_returns_200(self, mock_db_get, mock_get_particular):
        """Retrieving an existing FxRate pk returns 200 with fx rate data."""
        mock_db_get.return_value = MagicMock()
        mock_get_particular.return_value = {"id": 1, "rate": "1.30"}

        response = self.client.get(self._url("get-fxrate", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["rate"], "1.30")

    @patch(f"{FX_VIEW}.FxRate.objects.get")
    def test_get_fxrate_does_not_exist_returns_400(self, mock_db_get):
        """
        FxRate.DoesNotExist → 400 (NOT 404).
        This viewset intentionally returns 400 for DoesNotExist on the detail retrieve.
        """
        from accounting.models import FxRate
        mock_db_get.side_effect = FxRate.DoesNotExist

        response = self.client.get(self._url("get-fxrate", pk=999))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{FX_VIEW}.FxRateUtils.get_particular_fxRates")
    @patch(f"{FX_VIEW}.FxRate.objects.get")
    def test_get_fxrate_unexpected_exception_returns_500(self, mock_db_get, mock_get_particular):
        """Unexpected exception → 500."""
        mock_db_get.return_value = MagicMock()
        mock_get_particular.side_effect = RuntimeError("crash")

        response = self.client.get(self._url("get-fxrate", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── create-fxrate ─────────────────────────────────────────────────────────

    @patch(f"{FX_VIEW}.FxRateUtils.create_fxrate")
    def test_create_fxrate_success_returns_201(self, mock_create):
        """Valid create returns 201 with the new FxRate dict."""
        mock_create.return_value = {"id": 1, "rate": "1.25"}

        response = self.client.post(
            self._url("create-fxrate"),
            {"from_currency": 1, "to_currency": 2, "rate": "1.25"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["rate"], "1.25")

    @patch(f"{FX_VIEW}.FxRateUtils.create_fxrate")
    def test_create_fxrate_drf_validation_error_returns_400(self, mock_create):
        """DRF ValidationError → 400."""
        mock_create.side_effect = DRFValidationError("invalid rate")

        response = self.client.post(self._url("create-fxrate"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{FX_VIEW}.FxRateUtils.create_fxrate")
    def test_create_fxrate_integrity_error_returns_409(self, mock_create):
        """
        IntegrityError → 409.
        Message includes 'already exists'.
        """
        mock_create.side_effect = IntegrityError("unique constraint")

        response = self.client.post(self._url("create-fxrate"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", response.data)

    @patch(f"{FX_VIEW}.FxRateUtils.create_fxrate")
    def test_create_fxrate_database_error_returns_500(self, mock_create):
        """DatabaseError → 500."""
        mock_create.side_effect = DatabaseError("crash")

        response = self.client.post(self._url("create-fxrate"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── update-fxrate/<pk> ────────────────────────────────────────────────────

    @patch(f"{FX_VIEW}.FxRateUtils.update_fx_rate")
    def test_update_fxrate_success_returns_200(self, mock_update):
        """Valid update returns 200 with the updated FxRate dict."""
        mock_update.return_value = {"id": 1, "rate": "1.35"}

        response = self.client.put(
            self._url("update-fxrate", pk=1),
            {"rate": "1.35"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["rate"], "1.35")

    @patch(f"{FX_VIEW}.FxRateUtils.update_fx_rate")
    def test_update_fxrate_drf_validation_error_returns_400(self, mock_update):
        """DRF ValidationError → 400."""
        mock_update.side_effect = DRFValidationError("rate must be positive")

        response = self.client.put(
            self._url("update-fxrate", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{FX_VIEW}.FxRateUtils.update_fx_rate")
    def test_update_fxrate_integrity_error_returns_409(self, mock_update):
        """IntegrityError → 409."""
        mock_update.side_effect = IntegrityError("constraint")

        response = self.client.put(
            self._url("update-fxrate", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    @patch(f"{FX_VIEW}.FxRateUtils.update_fx_rate")
    def test_update_fxrate_database_error_returns_500(self, mock_update):
        """DatabaseError → 500."""
        mock_update.side_effect = DatabaseError("crash")

        response = self.client.put(
            self._url("update-fxrate", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── <pk>/delete-fxrate ────────────────────────────────────────────────────

    @patch(f"{FX_VIEW}.FxRateUtils.delete_fxRate")
    def test_delete_fxrate_success_returns_200_with_message(self, mock_delete):
        """
        Successful delete returns 200.
        Message: "Foreign Exchange rate with ID:{pk} deleted successfully."
        """
        mock_delete.return_value = None

        response = self.client.delete(self._url("delete-fxrate", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("deleted successfully", response.data["message"])

    @patch(f"{FX_VIEW}.FxRateUtils.delete_fxRate")
    def test_delete_fxrate_drf_validation_error_returns_400(self, mock_delete):
        """
        DRF ValidationError during delete → 400.
        The viewset catches ValidationError (not DoesNotExist) for this action.
        Message includes "not found".
        """
        mock_delete.side_effect = DRFValidationError("FxRate not found")

        response = self.client.delete(self._url("delete-fxrate", pk=999))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{FX_VIEW}.FxRateUtils.delete_fxRate")
    def test_delete_fxrate_database_error_returns_500(self, mock_delete):
        """DatabaseError → 500."""
        mock_delete.side_effect = DatabaseError("crash")

        response = self.client.delete(self._url("delete-fxrate", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── <pk>/get-fxrate-history ───────────────────────────────────────────────

    @patch(f"{FX_VIEW}.FxRateUtils.get_fx_rate_history")
    def test_get_fxrate_history_returns_200(self, mock_history):
        """Valid pk returns 200 with FxRate history."""
        mock_history.return_value = [{"changed_at": "2025-01-01"}]

        response = self.client.get(self._url("get-fx-rate-history", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @patch(f"{FX_VIEW}.FxRateUtils.get_fx_rate_history")
    def test_get_fxrate_history_does_not_exist_returns_404(self, mock_history):
        """
        FxRate.DoesNotExist → 404.
        (Different from get-fxrate detail which returns 400 — history uses 404.)
        """
        from accounting.models import FxRate
        mock_history.side_effect = FxRate.DoesNotExist

        response = self.client.get(self._url("get-fx-rate-history", pk=999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{FX_VIEW}.FxRateUtils.get_fx_rate_history")
    def test_get_fxrate_history_database_error_returns_500(self, mock_history):
        """DatabaseError → 500."""
        mock_history.side_effect = DatabaseError("crash")

        response = self.client.get(self._url("get-fx-rate-history", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── get-fxrate-model-history ──────────────────────────────────────────────

    @patch(f"{FX_VIEW}.get_model_class_history")
    def test_get_fxrate_model_history_returns_200(self, mock_model_history):
        """get-fxrate-model-history returns 200 with model history list."""
        mock_model_history.return_value = [{"version": 7}]

        response = self.client.get(self._url("get-fx-rate-model-history"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["version"], 7)

    @patch(f"{FX_VIEW}.get_model_class_history")
    def test_get_fxrate_model_history_database_error_returns_500(self, mock_model_history):
        """DatabaseError → 500."""
        mock_model_history.side_effect = DatabaseError("crash")

        response = self.client.get(self._url("get-fx-rate-model-history"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    @patch(f"{FX_VIEW}.get_model_class_history")
    def test_get_fxrate_model_history_unexpected_exception_returns_500(self, mock_model_history):
        """Unexpected exception → 500."""
        mock_model_history.side_effect = RuntimeError("crash")

        response = self.client.get(self._url("get-fx-rate-model-history"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
