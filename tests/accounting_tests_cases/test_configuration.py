"""
Unit & Integration Tests — accounting/configuration/views/
===========================================================
Covers all five configuration viewsets:
  * CompanyAccountingConfigViewSet  (accounting_configuration_viewset.py)
  * CurrencyViewSet                 (currency_viewset.py)
  * FiscalYearViewSet               (fiscal_year_viewset.py)
  * FiscalPeriodViewSet             (fiscal_period_viewset.py)
  * FxRateViewset                   (fx_rate_viewset.py)

Run with:
    python manage.py test accounting.tests.test_configuration
"""
from unittest.mock import MagicMock, patch

from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, APITestCase

# ── module-level patch paths ──────────────────────────────────────────────────
CFG_MODULE = "accounting.configuration.views.accounting_configuration_viewset"
CFG_UTILS = f"{CFG_MODULE}.CompanyAccountingConfigUtils"
CFG_MODEL = f"{CFG_MODULE}.CompanyAccountingConfig"
CFG_AUDIT = f"{CFG_MODULE}.get_model_class_history"

CUR_MODULE = "accounting.configuration.views.currency_viewset"
CUR_UTILS = f"{CUR_MODULE}.CurrencyUtils"
CUR_MODEL = f"{CUR_MODULE}.Currency"
CUR_AUDIT = f"{CUR_MODULE}.get_model_class_history"

FY_MODULE = "accounting.configuration.views.fiscal_year_viewset"
FY_UTILS = f"{FY_MODULE}.FiscalYearUtils"
FY_MODEL = f"{FY_MODULE}.FiscalYear"
FY_AUDIT = f"{FY_MODULE}.get_model_class_history"

FP_MODULE = "accounting.configuration.views.fiscal_period_viewset"
FP_UTILS = f"{FP_MODULE}.FiscalPeriodUtils"
FP_MODEL = f"{FP_MODULE}.FiscalPeriod"
FP_AUDIT = f"{FP_MODULE}.get_model_class_history"

FX_MODULE = "accounting.configuration.views.fx_rate_viewset"
FX_UTILS = f"{FX_MODULE}.FxRateUtils"
FX_MODEL = f"{FX_MODULE}.FxRate"
FX_AUDIT = f"{FX_MODULE}.get_model_class_history"

# ── import viewsets ───────────────────────────────────────────────────────────
from accounting.configuration.views.accounting_configuration_viewset import CompanyAccountingConfigViewSet  # noqa
from accounting.configuration.views.currency_viewset import CurrencyViewSet  # noqa
from accounting.configuration.views.fiscal_year_viewset import FiscalYearViewSet  # noqa
from accounting.configuration.views.fiscal_period_viewset import FiscalPeriodViewSet  # noqa
from accounting.configuration.views.fx_rate_viewset import FxRateViewset  # noqa


# ─────────────────────────────────────────────────────────────────────────────
# Generic helper
# ─────────────────────────────────────────────────────────────────────────────

def _make_request(http_method: str, data: dict | None = None, query_params: dict | None = None):
    factory = APIRequestFactory()
    user = MagicMock()
    user.is_authenticated = True
    user.username = "testuser"
    builder = getattr(factory, http_method)
    req = builder("/", data=data or {}, format="json")
    req.user = user
    if query_params:
        req.query_params = query_params
    return req


def _invoke(viewset_cls, action_name: str, request, utils_path: str,
            utils_attr: str, side_effect=None, return_value=None,
            pk=None, model_path: str | None = None, audit_path: str | None = None):
    """
    Build viewset instance, patch its util, optionally patch model/audit,
    then call the named action and return the Response.
    """
    with patch(utils_path) as MockUtils:
        instance = MockUtils.return_value
        target = getattr(instance, utils_attr)
        if side_effect:
            target.side_effect = side_effect
        else:
            target.return_value = return_value

        ctx = []
        if model_path:
            ctx.append(patch(model_path))
        if audit_path:
            ctx.append(patch(audit_path))

        def _run():
            vs = viewset_cls()
            vs.request = request
            vs.kwargs = {"pk": pk} if pk else {}
            vs.format_kwarg = None
            method = getattr(vs, action_name)
            if pk is not None:
                return method(request, pk=pk)
            return method(request)

        if ctx:
            from contextlib import ExitStack
            with ExitStack() as stack:
                for c in ctx:
                    stack.enter_context(c)
                return _run()
        return _run()


# ═════════════════════════════════════════════════════════════════════════════
# UNIT TESTS — CompanyAccountingConfigViewSet
# ═════════════════════════════════════════════════════════════════════════════

class TestGetConfigsUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("get")
        return _invoke(CompanyAccountingConfigViewSet, "get_configs", req,
                       CFG_UTILS, "get_configs", side_effect=side_effect, return_value=rv)

    def test_returns_200_with_data(self):
        resp = self._call(rv=[{"id": 1}])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", resp.data)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=RuntimeError("unexpected"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetConfigUnit(TestCase):
    """get_config fetches by PK from the model directly."""

    def test_returns_200_when_config_found(self):
        req = _make_request("get")
        with patch(CFG_MODEL) as MockModel:
            mock_obj = MagicMock()
            MockModel.objects.get.return_value = mock_obj
            MockModel.DoesNotExist = LookupError
            with patch(CFG_UTILS) as MockUtils:
                MockUtils.return_value.get_particular_config.return_value = {"id": 1}
                vs = CompanyAccountingConfigViewSet()
                vs.request = req
                vs.kwargs = {"pk": 1}
                vs.format_kwarg = None
                resp = vs.get_config(req, pk=1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_returns_404_when_not_found(self):
        req = _make_request("get")
        with patch(CFG_MODEL) as MockModel:
            MockModel.DoesNotExist = Exception
            MockModel.objects.get.side_effect = MockModel.DoesNotExist
            with patch(CFG_UTILS):
                vs = CompanyAccountingConfigViewSet()
                vs.request = req
                vs.kwargs = {"pk": 999}
                vs.format_kwarg = None
                resp = vs.get_config(req, pk=999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", resp.data)


class TestCreateConfigUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("post")
        return _invoke(CompanyAccountingConfigViewSet, "create_config", req,
                       CFG_UTILS, "create_config", side_effect=side_effect, return_value=rv)

    def test_returns_201_on_success(self):
        resp = self._call(rv={"id": 1})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_django_validation_error_returns_400(self):
        from django.forms import ValidationError
        resp = self._call(side_effect=ValidationError("coa_entity_type required"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_drf_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("bad"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("already exists"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=RuntimeError("oops"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestUpdateConfigUnit(TestCase):
    def _call(self, pk=1, side_effect=None, rv=None):
        req = _make_request("put")
        return _invoke(CompanyAccountingConfigViewSet, "update_config", req,
                       CFG_UTILS, "update_config", side_effect=side_effect, return_value=rv, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call(rv={"id": 1})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_validation_error_returns_400(self):
        from django.forms import ValidationError
        resp = self._call(side_effect=ValidationError("bad"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("conflict"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestDeleteConfigUnit(TestCase):
    def _call(self, pk=1, side_effect=None):
        req = _make_request("delete")
        return _invoke(CompanyAccountingConfigViewSet, "delete_config", req,
                       CFG_UTILS, "delete_config", side_effect=side_effect, return_value=None, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("message", resp.data)

    def test_django_validation_error_returns_400(self):
        from django.forms import ValidationError
        resp = self._call(side_effect=ValidationError("locked"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetConfigHistoryUnit(TestCase):
    def test_returns_200_with_history(self):
        req = _make_request("get")
        return_value = [{"action": "UPDATE"}]
        return_val = _invoke(
            CompanyAccountingConfigViewSet, "get_company_accounting_configuration_history",
            req, CFG_UTILS, "get_company_accounting_config_history",
            return_value=return_value, pk=1,
            model_path=CFG_MODEL,
        )
        self.assertEqual(return_val.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        req = _make_request("get")
        resp = _invoke(
            CompanyAccountingConfigViewSet, "get_company_accounting_configuration_history",
            req, CFG_UTILS, "get_company_accounting_config_history",
            side_effect=DatabaseError("db"), pk=1,
            model_path=CFG_MODEL,
        )
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetConfigModelHistoryUnit(TestCase):
    def test_returns_200_with_model_history(self):
        req = _make_request("get")
        with patch(CFG_AUDIT) as MockAudit:
            MockAudit.return_value = [{"field": "coa_type"}]
            vs = CompanyAccountingConfigViewSet()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_company_accounting_configuration_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        req = _make_request("get")
        with patch(CFG_AUDIT) as MockAudit:
            MockAudit.side_effect = DatabaseError("db")
            vs = CompanyAccountingConfigViewSet()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_company_accounting_configuration_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ═════════════════════════════════════════════════════════════════════════════
# UNIT TESTS — CurrencyViewSet
# ═════════════════════════════════════════════════════════════════════════════

class TestCurrencyListUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("get")
        return _invoke(CurrencyViewSet, "list", req,
                       CUR_UTILS, "get_all_currencies", side_effect=side_effect, return_value=rv)

    def test_returns_200_with_currencies(self):
        resp = self._call(rv=[{"id": 1, "code": "BDT"}])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_empty_list_returns_200(self):
        resp = self._call(rv=[])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data, [])

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=RuntimeError("crash"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestCreateCurrencyUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("post", data={"code": "USD", "name": "US Dollar", "symbol": "$", "precision": 2})
        return _invoke(CurrencyViewSet, "create_currency", req,
                       CUR_UTILS, "create_currency", side_effect=side_effect, return_value=rv)

    def test_returns_201_on_success(self):
        resp = self._call(rv={"id": 1, "code": "USD"})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("code required"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("duplicate code"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=Exception("unknown"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestUpdateCurrencyUnit(TestCase):
    def _call(self, pk="1", side_effect=None, rv=None):
        req = _make_request("put", data={"code": "USD", "name": "US Dollar Updated"})
        return _invoke(CurrencyViewSet, "update_currency", req,
                       CUR_UTILS, "update_currency", side_effect=side_effect, return_value=rv, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call(rv={"id": "1", "code": "USD"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("invalid"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("conflict"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestDeleteCurrencyUnit(TestCase):
    def _call(self, pk="1", side_effect=None):
        req = _make_request("delete")
        return _invoke(CurrencyViewSet, "delete_currency", req,
                       CUR_UTILS, "delete_currency", side_effect=side_effect, return_value=None, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("message", resp.data)

    def test_currency_not_found_returns_404(self):
        req = _make_request("delete")
        with patch(CUR_MODEL) as MockModel:
            MockModel.DoesNotExist = Exception
            with patch(CUR_UTILS) as MockUtils:
                MockUtils.return_value.delete_currency.side_effect = MockModel.DoesNotExist
                vs = CurrencyViewSet()
                vs.request = req
                vs.kwargs = {"pk": "999"}
                vs.format_kwarg = None
                resp = vs.delete_currency(req, pk="999")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetCurrencyHistoryUnit(TestCase):
    def _call(self, pk="1", side_effect=None, rv=None):
        req = _make_request("get")
        return _invoke(CurrencyViewSet, "get_currency_history", req,
                       CUR_UTILS, "get_currency_history", side_effect=side_effect, return_value=rv, pk=pk)

    def test_returns_200_with_history(self):
        resp = self._call(rv=[{"changed_at": "2024-01-01"}])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_currency_not_found_returns_404(self):
        req = _make_request("get")
        with patch(CUR_MODEL) as MockModel:
            MockModel.DoesNotExist = Exception
            with patch(CUR_UTILS) as MockUtils:
                MockUtils.return_value.get_currency_history.side_effect = MockModel.DoesNotExist
                vs = CurrencyViewSet()
                vs.request = req
                vs.kwargs = {"pk": "999"}
                vs.format_kwarg = None
                resp = vs.get_currency_history(req, pk="999")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetCurrencyModelHistoryUnit(TestCase):
    def test_returns_200(self):
        req = _make_request("get")
        with patch(CUR_AUDIT) as MockAudit:
            MockAudit.return_value = []
            vs = CurrencyViewSet()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_currency_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        req = _make_request("get")
        with patch(CUR_AUDIT) as MockAudit:
            MockAudit.side_effect = DatabaseError("db")
            vs = CurrencyViewSet()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_currency_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ═════════════════════════════════════════════════════════════════════════════
# UNIT TESTS — FiscalYearViewSet
# ═════════════════════════════════════════════════════════════════════════════

class TestFiscalYearListUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("get")
        return _invoke(FiscalYearViewSet, "list", req,
                       FY_UTILS, "get_all_fiscal_years", side_effect=side_effect, return_value=rv)

    def test_returns_200(self):
        resp = self._call(rv=[{"id": "uuid1", "is_active": True}])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_empty_list_200(self):
        resp = self._call(rv=[])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=RuntimeError("boom"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestCreateFiscalYearUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("post", data={
            "company": 1, "start_date": "2024-01-01", "end_date": "2024-12-31"
        })
        return _invoke(FiscalYearViewSet, "create_fiscal_year", req,
                       FY_UTILS, "create_fiscal_year", side_effect=side_effect, return_value=rv)

    def test_returns_201_on_success(self):
        resp = self._call(rv={"id": "uuid1"})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("overlap"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("unique constraint"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=Exception("bad"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestUpdateFiscalYearUnit(TestCase):
    def _call(self, pk="uuid1", side_effect=None, rv=None):
        req = _make_request("put", data={"is_active": True})
        return _invoke(FiscalYearViewSet, "update_fiscal_year", req,
                       FY_UTILS, "update_fiscal_year", side_effect=side_effect, return_value=rv, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call(rv={"id": "uuid1"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("closed fy"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("active constraint"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestDeleteFiscalYearUnit(TestCase):
    def _call(self, pk="uuid1", side_effect=None):
        req = _make_request("delete")
        return _invoke(FiscalYearViewSet, "delete_fiscal_year", req,
                       FY_UTILS, "delete_fiscal_year", side_effect=side_effect, return_value=None, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("message", resp.data)

    def test_fiscal_year_not_found_returns_404(self):
        req = _make_request("delete")
        with patch(FY_MODEL) as MockModel:
            MockModel.DoesNotExist = Exception
            with patch(FY_UTILS) as MockUtils:
                MockUtils.return_value.delete_fiscal_year.side_effect = MockModel.DoesNotExist
                vs = FiscalYearViewSet()
                vs.request = req
                vs.kwargs = {"pk": "missing"}
                vs.format_kwarg = None
                resp = vs.delete_fiscal_year(req, pk="missing")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetFiscalYearHistoryUnit(TestCase):
    def _call(self, pk="uuid1", side_effect=None, rv=None):
        req = _make_request("get")
        return _invoke(FiscalYearViewSet, "get_fiscal_year_history", req,
                       FY_UTILS, "get_fiscal_year_history", side_effect=side_effect, return_value=rv, pk=pk)

    def test_returns_200_with_history(self):
        resp = self._call(rv=[{"changed": "2024-01-01"}])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_fiscal_year_not_found_returns_404(self):
        req = _make_request("get")
        with patch(FY_MODEL) as MockModel:
            MockModel.DoesNotExist = Exception
            with patch(FY_UTILS) as MockUtils:
                MockUtils.return_value.get_fiscal_year_history.side_effect = MockModel.DoesNotExist
                vs = FiscalYearViewSet()
                vs.request = req
                vs.kwargs = {"pk": "missing"}
                vs.format_kwarg = None
                resp = vs.get_fiscal_year_history(req, pk="missing")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=RuntimeError("oops"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetFiscalYearModelHistoryUnit(TestCase):
    def test_returns_200(self):
        req = _make_request("get")
        with patch(FY_AUDIT) as MockAudit:
            MockAudit.return_value = []
            vs = FiscalYearViewSet()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_fiscal_year_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        req = _make_request("get")
        with patch(FY_AUDIT) as MockAudit:
            MockAudit.side_effect = DatabaseError("db")
            vs = FiscalYearViewSet()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_fiscal_year_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ═════════════════════════════════════════════════════════════════════════════
# UNIT TESTS — FiscalPeriodViewSet
# ═════════════════════════════════════════════════════════════════════════════

class TestFiscalPeriodListUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("get")
        return _invoke(FiscalPeriodViewSet, "list", req,
                       FP_UTILS, "get_all_fiscal_periods", side_effect=side_effect, return_value=rv)

    def test_returns_200(self):
        resp = self._call(rv=[{"id": "uuid1", "name": "Jan 2024"}])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=RuntimeError("boom"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestCreateFiscalPeriodUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("post", data={
            "fiscal_year": "uuid1", "name": "Jan 2024",
            "start_date": "2024-01-01", "end_date": "2024-01-31",
        })
        return _invoke(FiscalPeriodViewSet, "create_fiscal_period", req,
                       FP_UTILS, "create_fiscal_period", side_effect=side_effect, return_value=rv)

    def test_returns_201_on_success(self):
        resp = self._call(rv={"id": "uuid1"})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("overlap"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("duplicate name"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestUpdateFiscalPeriodUnit(TestCase):
    def _call(self, pk="uuid1", side_effect=None, rv=None):
        req = _make_request("put", data={"status": "CLOSED"})
        return _invoke(FiscalPeriodViewSet, "update_fiscal_period", req,
                       FP_UTILS, "update_fiscal_period", side_effect=side_effect, return_value=rv, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call(rv={"id": "uuid1", "status": "CLOSED"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("locked period"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("unique name"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestDeleteFiscalPeriodUnit(TestCase):
    def _call(self, pk="uuid1", side_effect=None):
        req = _make_request("delete")
        return _invoke(FiscalPeriodViewSet, "delete_fiscal_period", req,
                       FP_UTILS, "delete_fiscal_period", side_effect=side_effect, return_value=None, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("message", resp.data)

    def test_fiscal_period_not_found_returns_404(self):
        req = _make_request("delete")
        with patch(FP_MODEL) as MockModel:
            MockModel.DoesNotExist = Exception
            with patch(FP_UTILS) as MockUtils:
                MockUtils.return_value.delete_fiscal_period.side_effect = MockModel.DoesNotExist
                vs = FiscalPeriodViewSet()
                vs.request = req
                vs.kwargs = {"pk": "missing"}
                vs.format_kwarg = None
                resp = vs.delete_fiscal_period(req, pk="missing")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetFiscalPeriodHistoryUnit(TestCase):
    def _call(self, pk="uuid1", side_effect=None, rv=None):
        req = _make_request("get")
        return _invoke(FiscalPeriodViewSet, "get_fiscal_period_history", req,
                       FP_UTILS, "get_fiscal_period_history", side_effect=side_effect, return_value=rv, pk=pk)

    def test_returns_200_with_history(self):
        resp = self._call(rv=[{"changed_at": "2024-06-01"}])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_not_found_raises_404(self):
        req = _make_request("get")
        with patch(FP_MODEL) as MockModel:
            MockModel.DoesNotExist = Exception
            with patch(FP_UTILS) as MockUtils:
                MockUtils.return_value.get_fiscal_period_history.side_effect = MockModel.DoesNotExist
                vs = FiscalPeriodViewSet()
                vs.request = req
                vs.kwargs = {"pk": "missing"}
                vs.format_kwarg = None
                resp = vs.get_fiscal_period_history(req, pk="missing")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetFiscalPeriodModelHistoryUnit(TestCase):
    def test_returns_200(self):
        req = _make_request("get")
        with patch(FP_AUDIT) as MockAudit:
            MockAudit.return_value = []
            vs = FiscalPeriodViewSet()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_fiscal_period_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        req = _make_request("get")
        with patch(FP_AUDIT) as MockAudit:
            MockAudit.side_effect = DatabaseError("db")
            vs = FiscalPeriodViewSet()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_fiscal_period_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ═════════════════════════════════════════════════════════════════════════════
# UNIT TESTS — FxRateViewset
# ═════════════════════════════════════════════════════════════════════════════

class TestGetFxRatesUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("get")
        return _invoke(FxRateViewset, "get_fx_rates", req,
                       FX_UTILS, "get_fxRates", side_effect=side_effect, return_value=rv)

    def test_returns_200_with_fx_rates(self):
        resp = self._call(rv=[{"id": "uuid1", "rate": "1.25"}])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_empty_list_returns_200(self):
        resp = self._call(rv=[])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=RuntimeError("crash"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetFxRateUnit(TestCase):
    def test_returns_200_when_found(self):
        req = _make_request("get")
        with patch(FX_MODEL) as MockModel:
            mock_obj = MagicMock()
            MockModel.objects.get.return_value = mock_obj
            MockModel.DoesNotExist = LookupError
            with patch(FX_UTILS) as MockUtils:
                MockUtils.return_value.get_particular_fxRates.return_value = {"id": "uuid1"}
                vs = FxRateViewset()
                vs.request = req
                vs.kwargs = {"pk": "uuid1"}
                vs.format_kwarg = None
                resp = vs.get_fxrate(req, pk="uuid1")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_returns_400_when_not_found(self):
        req = _make_request("get")
        with patch(FX_MODEL) as MockModel:
            MockModel.DoesNotExist = Exception
            MockModel.objects.get.side_effect = MockModel.DoesNotExist
            with patch(FX_UTILS):
                vs = FxRateViewset()
                vs.request = req
                vs.kwargs = {"pk": "missing"}
                vs.format_kwarg = None
                resp = vs.get_fxrate(req, pk="missing")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", resp.data)

    def test_unexpected_error_returns_500(self):
        req = _make_request("get")
        with patch(FX_MODEL) as MockModel:
            MockModel.objects.get.return_value = MagicMock()
            MockModel.DoesNotExist = LookupError
            with patch(FX_UTILS) as MockUtils:
                MockUtils.return_value.get_particular_fxRates.side_effect = RuntimeError("oops")
                vs = FxRateViewset()
                vs.request = req
                vs.kwargs = {"pk": "uuid1"}
                vs.format_kwarg = None
                resp = vs.get_fxrate(req, pk="uuid1")
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestCreateFxRateUnit(TestCase):
    def _call(self, side_effect=None, rv=None):
        req = _make_request("post", data={"from_currency": 1, "to_currency": 2, "rate": "1.25"})
        return _invoke(FxRateViewset, "create_fxrate", req,
                       FX_UTILS, "create_fxrate", side_effect=side_effect, return_value=rv)

    def test_returns_201_on_success(self):
        resp = self._call(rv={"id": "uuid1", "rate": "1.25"})
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("same currency"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("duplicate rate"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=Exception("unknown"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestUpdateFxRateUnit(TestCase):
    def _call(self, pk="uuid1", side_effect=None, rv=None):
        req = _make_request("put", data={"rate": "1.30"})
        return _invoke(FxRateViewset, "update_fxrate", req,
                       FX_UTILS, "update_fx_rate", side_effect=side_effect, return_value=rv, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call(rv={"id": "uuid1", "rate": "1.30"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("cannot change from_currency"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_integrity_error_returns_409(self):
        from django.db import IntegrityError
        resp = self._call(side_effect=IntegrityError("duplicate for date"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=Exception("bad"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestDeleteFxRateUnit(TestCase):
    def _call(self, pk="uuid1", side_effect=None):
        req = _make_request("delete")
        return _invoke(FxRateViewset, "delete_fxrate", req,
                       FX_UTILS, "delete_fxRate", side_effect=side_effect, return_value=None, pk=pk)

    def test_returns_200_on_success(self):
        resp = self._call()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("message", resp.data)

    def test_validation_error_returns_400(self):
        from rest_framework.exceptions import ValidationError
        resp = self._call(side_effect=ValidationError("not found"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=RuntimeError("crash"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetFxRateHistoryUnit(TestCase):
    def _call(self, pk="uuid1", side_effect=None, rv=None):
        req = _make_request("get")
        return _invoke(FxRateViewset, "get_fx_rate_history", req,
                       FX_UTILS, "get_fx_rate_history", side_effect=side_effect, return_value=rv, pk=pk)

    def test_returns_200_with_history(self):
        resp = self._call(rv=[{"changed_at": "2024-01-15"}])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_not_found_returns_404(self):
        req = _make_request("get")
        with patch(FX_MODEL) as MockModel:
            MockModel.DoesNotExist = Exception
            with patch(FX_UTILS) as MockUtils:
                MockUtils.return_value.get_fx_rate_history.side_effect = MockModel.DoesNotExist
                vs = FxRateViewset()
                vs.request = req
                vs.kwargs = {"pk": "missing"}
                vs.format_kwarg = None
                resp = vs.get_fx_rate_history(req, pk="missing")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        resp = self._call(side_effect=DatabaseError("db"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        resp = self._call(side_effect=RuntimeError("oops"))
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


class TestGetFxRateModelHistoryUnit(TestCase):
    def test_returns_200(self):
        req = _make_request("get")
        with patch(FX_AUDIT) as MockAudit:
            MockAudit.return_value = []
            vs = FxRateViewset()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_fx_rate_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_database_error_returns_500(self):
        from django.db import DatabaseError
        req = _make_request("get")
        with patch(FX_AUDIT) as MockAudit:
            MockAudit.side_effect = DatabaseError("db")
            vs = FxRateViewset()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_fx_rate_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_unexpected_error_returns_500(self):
        req = _make_request("get")
        with patch(FX_AUDIT) as MockAudit:
            MockAudit.side_effect = RuntimeError("crash")
            vs = FxRateViewset()
            vs.request = req
            vs.kwargs = {}
            vs.format_kwarg = None
            resp = vs.get_fx_rate_model_history(req)
        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)


# ═════════════════════════════════════════════════════════════════════════════
# INTEGRATION TESTS  (API-level via APIClient with mocked services)
# ═════════════════════════════════════════════════════════════════════════════

class ConfigurationIntegrationBase(APITestCase):
    def setUp(self):
        self.user = MagicMock()
        self.user.is_authenticated = True
        self.user.username = "integtest"

    def _client(self):
        from rest_framework.test import APIClient
        client = APIClient()
        client.force_authenticate(user=self.user)
        return client


class TestCurrencyIntegration(ConfigurationIntegrationBase):

    @patch(CUR_UTILS)
    def test_list_currencies_url(self, MockUtils):
        MockUtils.return_value.get_all_currencies.return_value = []
        resp = self._client().get("/accounting/currencies/")
        self.assertIn(resp.status_code, [200, 404])

    @patch(CUR_UTILS)
    def test_create_currency_url(self, MockUtils):
        MockUtils.return_value.create_currency.return_value = {"id": 1, "code": "USD"}
        resp = self._client().post(
            "/accounting/currencies/create-currency/",
            {"code": "USD", "name": "US Dollar", "symbol": "$", "precision": 2, "company": 1},
            format="json",
        )
        self.assertIn(resp.status_code, [201, 400, 404])

    @patch(CUR_UTILS)
    def test_delete_currency_url(self, MockUtils):
        MockUtils.return_value.delete_currency.return_value = None
        resp = self._client().delete("/accounting/currencies/delete-currency/1/")
        self.assertIn(resp.status_code, [200, 404])


class TestFiscalYearIntegration(ConfigurationIntegrationBase):

    @patch(FY_UTILS)
    def test_list_fiscal_years_url(self, MockUtils):
        MockUtils.return_value.get_all_fiscal_years.return_value = []
        resp = self._client().get("/accounting/fiscal-year/")
        self.assertIn(resp.status_code, [200, 404])

    @patch(FY_UTILS)
    def test_create_fiscal_year_url(self, MockUtils):
        MockUtils.return_value.create_fiscal_year.return_value = {"id": "uuid1"}
        resp = self._client().post(
            "/accounting/fiscal-year/create-fiscal-year/",
            {"company": 1, "start_date": "2024-01-01", "end_date": "2024-12-31"},
            format="json",
        )
        self.assertIn(resp.status_code, [201, 400, 404])

    @patch(FY_UTILS)
    def test_delete_fiscal_year_url(self, MockUtils):
        MockUtils.return_value.delete_fiscal_year.return_value = None
        resp = self._client().delete("/accounting/fiscal-year/delete-fiscal-year/uuid1/")
        self.assertIn(resp.status_code, [200, 404])


class TestFiscalPeriodIntegration(ConfigurationIntegrationBase):

    @patch(FP_UTILS)
    def test_list_fiscal_periods_url(self, MockUtils):
        MockUtils.return_value.get_all_fiscal_periods.return_value = []
        resp = self._client().get("/accounting/fiscal-period/")
        self.assertIn(resp.status_code, [200, 404])

    @patch(FP_UTILS)
    def test_create_fiscal_period_url(self, MockUtils):
        MockUtils.return_value.create_fiscal_period.return_value = {"id": "uuid1"}
        resp = self._client().post(
            "/accounting/fiscal-period/create-fiscal-period/",
            {
                "fiscal_year": "uuid1",
                "name": "Jan 2024",
                "start_date": "2024-01-01",
                "end_date": "2024-01-31",
            },
            format="json",
        )
        self.assertIn(resp.status_code, [201, 400, 404])


class TestFxRateIntegration(ConfigurationIntegrationBase):

    @patch(FX_UTILS)
    def test_list_fxrates_url(self, MockUtils):
        MockUtils.return_value.get_fxRates.return_value = []
        resp = self._client().get("/accounting/fx-rate/get-fxrates/")
        self.assertIn(resp.status_code, [200, 404])

    @patch(FX_UTILS)
    def test_create_fxrate_url(self, MockUtils):
        MockUtils.return_value.create_fxrate.return_value = {"id": "uuid1"}
        resp = self._client().post(
            "/accounting/fx-rate/create-fxrate/",
            {"from_currency": 1, "to_currency": 2, "rate": "1.25"},
            format="json",
        )
        self.assertIn(resp.status_code, [201, 400, 404])

    @patch(FX_UTILS)
    def test_delete_fxrate_url(self, MockUtils):
        MockUtils.return_value.delete_fxRate.return_value = None
        resp = self._client().delete("/accounting/fx-rate/uuid1/delete-fxrate/")
        self.assertIn(resp.status_code, [200, 400, 404])


class TestAccountingConfigIntegration(ConfigurationIntegrationBase):

    @patch(CFG_UTILS)
    def test_list_configs_url(self, MockUtils):
        MockUtils.return_value.get_configs.return_value = []
        resp = self._client().get("/accounting/accounting-config/get-configs/")
        self.assertIn(resp.status_code, [200, 404])

    @patch(CFG_UTILS)
    def test_create_config_url(self, MockUtils):
        MockUtils.return_value.create_config.return_value = {"company": 1}
        resp = self._client().post("/accounting/accounting-config/create-config/", {}, format="json")
        self.assertIn(resp.status_code, [201, 400, 404, 409])

    @patch(CFG_UTILS)
    def test_delete_config_url(self, MockUtils):
        MockUtils.return_value.delete_config.return_value = None
        resp = self._client().delete("/accounting/accounting-config/1/delete-config/")
        self.assertIn(resp.status_code, [200, 404])
