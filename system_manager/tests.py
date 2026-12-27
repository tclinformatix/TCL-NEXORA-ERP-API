from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from system_manager.utils.metadata_builder import MetadataBuilder


class MetadataBuilderAddContractTests(SimpleTestCase):
    def _make_builder(self, query_params):
        request = SimpleNamespace(query_params=query_params)
        with patch("system_manager.utils.metadata_builder.UserAccessServiceUtils") as mock_access:
            mock_access.return_value.get_user_location.return_value = (None, [])
            builder = MetadataBuilder(request)
        builder.require_company = MagicMock(return_value="comp-1")
        builder.company_id = "comp-1"
        builder.add_queryset = MagicMock()
        return builder

    def test_add_contract_filters_by_project_code_when_provided(self):
        builder = self._make_builder({"company_id": "comp-1", "project_code": "PRJ-01"})
        mock_qs = MagicMock()
        mock_qs.filter.return_value = mock_qs
        mock_contract = MagicMock()
        mock_contract.objects.filter.return_value = mock_qs

        with patch(
            "project_management.planning_and_forecasting.models.construction_contract.Contract",
            mock_contract,
        ):
            builder.add_contract()

        mock_contract.objects.filter.assert_called_once_with(company__id="comp-1")
        mock_qs.filter.assert_called_once_with(project__project_code="PRJ-01")
        builder.add_queryset.assert_called_once()
        self.assertIs(builder.add_queryset.call_args.kwargs["queryset"], mock_qs)

    def test_add_contract_keeps_company_scope_only_when_project_code_missing_or_blank(self):
        for params in ({"company_id": "comp-1"}, {"company_id": "comp-1", "project_code": "   "}):
            builder = self._make_builder(params)
            mock_qs = MagicMock()
            mock_contract = MagicMock()
            mock_contract.objects.filter.return_value = mock_qs

            with patch(
                "project_management.planning_and_forecasting.models.construction_contract.Contract",
                mock_contract,
            ):
                builder.add_contract()

            mock_contract.objects.filter.assert_called_once_with(company__id="comp-1")
            mock_qs.filter.assert_not_called()
            self.assertIs(builder.add_queryset.call_args.kwargs["queryset"], mock_qs)
