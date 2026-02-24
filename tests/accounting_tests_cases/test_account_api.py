# accounting/tests/test_account_api.py
#
# Django TestCase + DRF APIClient tests for AccountViewSet
# =========================================================
# Run with:
#   python manage.py test accounting.tests.test_account_api
#   pytest accounting/tests/test_account_api.py -v
#
# Mock target:
#   Every mock patches the *viewset module's* imported name, i.e.
#   "accounting.accounts.views.account_viewset.<Symbol>"
#   This is what the viewset actually calls at runtime.

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status
from django.contrib.auth import get_user_model
from unittest.mock import patch, MagicMock
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.db import DatabaseError, IntegrityError

User = get_user_model()

# ── convenience shorthand ────────────────────────────────────────────────────
VIEW = "accounting.accounts.views.account_viewset"


class AccountAPITest(TestCase):
    """
    Full coverage for AccountViewSet.

    Endpoints
    ---------
    GET    get-accounts                 (detail=False)
    GET    <pk>/get-account             (detail=True)
    POST   create-account               (detail=False)
    PUT    <pk>/update-account          (detail=True)
    DELETE <pk>/delete-account          (detail=True)
    GET    <pk>/get-hierarchy           (detail=True)
    GET    <pk>/get-descendants         (detail=True)
    GET    get-tree                     (detail=False)
    GET    get-tree-detailed            (detail=False)
    GET    get-mother-coa               (detail=False)
    GET    get-coa-by-entity            (detail=False)
    POST   create-coa-for-entity        (detail=False)
    POST   resync-coa-for-entity        (detail=False)
    GET    coa-sync-status              (detail=False)
    GET    get-entity                   (detail=False)
    GET    <pk>/get-account-history     (detail=True)
    GET    get-account-model-history    (detail=False)
    """

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass123",
        )
        self.client.force_authenticate(user=self.user)

    # ── helpers ──────────────────────────────────────────────────────────────

    @staticmethod
    def _url(name, pk=None):
        """Return the reversed URL for the AccountViewSet action."""
        if pk is not None:
            return reverse(f"accounting:account-{name}", kwargs={"pk": pk})
        return reverse(f"accounting:account-{name}")

    # ════════════════════════════════════════════════════════════════════════
    # AUTH GUARD — one sample endpoint to prove permission_classes=[IsAuthenticated]
    # ════════════════════════════════════════════════════════════════════════

    def test_get_accounts_unauthenticated_returns_401(self):
        """Unauthenticated request must be rejected with 401."""
        anon = APIClient()
        response = anon.get(self._url("get-accounts"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # ════════════════════════════════════════════════════════════════════════
    # GET get-accounts
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.get_accounts")
    def test_get_accounts_returns_200_with_data(self, mock_get):
        """Successful list returns 200 and the list from AccountUtils."""
        mock_get.return_value = [{"id": 1, "name": "Cash"}]

        response = self.client.get(self._url("get-accounts"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["name"], "Cash")
        mock_get.assert_called_once()

    @patch(f"{VIEW}.AccountUtils.get_accounts")
    def test_get_accounts_passes_query_filters(self, mock_get):
        """
        The view extracts account_type, is_header, is_active, etc. from
        query_params and forwards them as a `filters` dict to AccountUtils.
        """
        mock_get.return_value = []

        response = self.client.get(
            self._url("get-accounts"),
            {"account_type": "ASSET", "is_header": "true", "is_active": "false"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        called_filters = mock_get.call_args.kwargs["filters"]
        self.assertEqual(called_filters["account_type"], "ASSET")
        self.assertTrue(called_filters["is_header"])
        self.assertFalse(called_filters["is_active"])

    @patch(f"{VIEW}.AccountUtils.get_accounts")
    def test_get_accounts_database_error_returns_500(self, mock_get):
        """DatabaseError inside the view returns 500 with an error key."""
        mock_get.side_effect = DatabaseError("db failure")

        response = self.client.get(self._url("get-accounts"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.get_accounts")
    def test_get_accounts_unexpected_exception_returns_500(self, mock_get):
        """Unexpected exception returns 500 with an error key."""
        mock_get.side_effect = RuntimeError("boom")

        response = self.client.get(self._url("get-accounts"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    # ════════════════════════════════════════════════════════════════════════
    # GET <pk>/get-account
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.get_particular_account")
    @patch(f"{VIEW}.Account.objects.get")
    def test_get_account_existing_pk_returns_200(self, mock_db_get, mock_get_particular):
        """Retrieving an existing account returns 200 with account data."""
        mock_db_get.return_value = MagicMock()
        mock_get_particular.return_value = {"id": 1, "name": "Cash"}

        response = self.client.get(self._url("get-account", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Cash")

    @patch(f"{VIEW}.Account.objects.get")
    def test_get_account_nonexistent_pk_returns_404(self, mock_db_get):
        """Non-existent pk raises Account.DoesNotExist → 404 with error key."""
        from accounting.models import Account
        mock_db_get.side_effect = Account.DoesNotExist

        response = self.client.get(self._url("get-account", pk=9999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.get_particular_account")
    @patch(f"{VIEW}.Account.objects.get")
    def test_get_account_unexpected_error_returns_500(self, mock_db_get, mock_get_particular):
        """Unexpected error inside get_particular_account returns 500."""
        mock_db_get.return_value = MagicMock()
        mock_get_particular.side_effect = RuntimeError("unexpected")

        response = self.client.get(self._url("get-account", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    # ════════════════════════════════════════════════════════════════════════
    # POST create-account
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.create_account")
    def test_create_account_valid_payload_returns_201(self, mock_create):
        """Valid payload returns 201 and the created account dict."""
        mock_create.return_value = {"id": 1, "name": "New Account"}

        response = self.client.post(
            self._url("create-account"),
            {"name": "New Account"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["name"], "New Account")

    @patch(f"{VIEW}.AccountUtils.create_account")
    def test_create_account_django_validation_error_returns_400(self, mock_create):
        """DjangoValidationError from utility → 400 with error key."""
        mock_create.side_effect = DjangoValidationError("Invalid data")

        response = self.client.post(self._url("create-account"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.create_account")
    def test_create_account_drf_validation_error_returns_400(self, mock_create):
        """DRFValidationError from utility → 400 with error key."""
        mock_create.side_effect = DRFValidationError("Invalid data")

        response = self.client.post(self._url("create-account"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.create_account")
    def test_create_account_integrity_error_returns_400(self, mock_create):
        """
        IntegrityError (duplicate account) → 400.
        Note: the viewset catches IntegrityError and returns 400, NOT 409.
        """
        mock_create.side_effect = IntegrityError("unique constraint")

        response = self.client.post(self._url("create-account"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.create_account")
    def test_create_account_database_error_returns_500(self, mock_create):
        """DatabaseError → 500."""
        mock_create.side_effect = DatabaseError("db error")

        response = self.client.post(self._url("create-account"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    # ════════════════════════════════════════════════════════════════════════
    # PUT <pk>/update-account
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.update_account")
    def test_update_account_valid_data_returns_200(self, mock_update):
        """Valid update returns 200 with the updated account dict."""
        mock_update.return_value = {"id": 1, "name": "Updated"}

        response = self.client.put(
            self._url("update-account", pk=1),
            {"name": "Updated"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Updated")

    @patch(f"{VIEW}.AccountUtils.update_account")
    def test_update_account_django_validation_error_returns_400(self, mock_update):
        """DjangoValidationError → 400."""
        mock_update.side_effect = DjangoValidationError("bad data")

        response = self.client.put(
            self._url("update-account", pk=1), {"name": ""}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.update_account")
    def test_update_account_integrity_error_returns_409(self, mock_update):
        """
        IntegrityError on update → 409 CONFLICT.
        (Different from create which returns 400 — the viewset uses different
        status codes per action.)
        """
        mock_update.side_effect = IntegrityError("unique constraint")

        response = self.client.put(
            self._url("update-account", pk=1), {"name": "x"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.update_account")
    def test_update_account_database_error_returns_500(self, mock_update):
        """DatabaseError → 500."""
        mock_update.side_effect = DatabaseError("db failure")

        response = self.client.put(
            self._url("update-account", pk=1), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ════════════════════════════════════════════════════════════════════════
    # DELETE <pk>/delete-account
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.delete_account")
    def test_delete_account_success_returns_200_with_message(self, mock_delete):
        """
        Successful deletion returns 200 and a message containing
        'deleted successfully'.
        """
        mock_delete.return_value = None

        response = self.client.delete(self._url("delete-account", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("deleted successfully", response.data["message"])

    @patch(f"{VIEW}.AccountUtils.delete_account")
    def test_delete_account_django_validation_error_returns_400(self, mock_delete):
        """DjangoValidationError (e.g. account has children) → 400."""
        mock_delete.side_effect = DjangoValidationError(
            "Cannot delete account with child accounts."
        )

        response = self.client.delete(self._url("delete-account", pk=1))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.delete_account")
    def test_delete_account_database_error_returns_500(self, mock_delete):
        """DatabaseError → 500."""
        mock_delete.side_effect = DatabaseError("db crash")

        response = self.client.delete(self._url("delete-account", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ════════════════════════════════════════════════════════════════════════
    # GET <pk>/get-hierarchy
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.get_account_hierarchy")
    def test_get_hierarchy_returns_200_with_data(self, mock_hierarchy):
        """Valid pk returns 200 with hierarchy data."""
        mock_hierarchy.return_value = {"path": "Assets > Cash"}

        response = self.client.get(self._url("get-account-hierarchy", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["path"], "Assets > Cash")

    @patch(f"{VIEW}.AccountUtils.get_account_hierarchy")
    def test_get_hierarchy_django_validation_error_returns_404(self, mock_hierarchy):
        """
        DjangoValidationError inside get_account_hierarchy → 404.
        (The viewset maps this specific error to 404, not 400.)
        """
        mock_hierarchy.side_effect = DjangoValidationError("Account not found.")

        response = self.client.get(self._url("get-account-hierarchy", pk=9999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.get_account_hierarchy")
    def test_get_hierarchy_unexpected_error_returns_500(self, mock_hierarchy):
        """Unexpected exception → 500."""
        mock_hierarchy.side_effect = RuntimeError("unexpected")

        response = self.client.get(self._url("get-account-hierarchy", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ════════════════════════════════════════════════════════════════════════
    # GET <pk>/get-descendants
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.get_account_descendants")
    def test_get_descendants_returns_200_with_list(self, mock_desc):
        """Valid pk returns 200 with descendant list."""
        mock_desc.return_value = [{"id": 2, "name": "Cash Sub"}]

        response = self.client.get(self._url("get-account-descendants", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["name"], "Cash Sub")

    @patch(f"{VIEW}.AccountUtils.get_account_descendants")
    def test_get_descendants_django_validation_error_returns_404(self, mock_desc):
        """DjangoValidationError → 404."""
        mock_desc.side_effect = DjangoValidationError("Account not found.")

        response = self.client.get(self._url("get-account-descendants", pk=9999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @patch(f"{VIEW}.AccountUtils.get_account_descendants")
    def test_get_descendants_unexpected_error_returns_500(self, mock_desc):
        """Unexpected exception → 500."""
        mock_desc.side_effect = RuntimeError("boom")

        response = self.client.get(self._url("get-account-descendants", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ════════════════════════════════════════════════════════════════════════
    # GET get-tree
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.get_account_tree")
    def test_get_tree_returns_200_with_success_true(self, mock_tree):
        """
        get-tree returns 200 with {'success': True, 'tree': [...]} structure.
        """
        mock_tree.return_value = [{"id": 1, "children": []}]

        response = self.client.get(self._url("get-account-tree"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["success"])
        self.assertIn("tree", response.data)
        self.assertEqual(response.data["tree"][0]["id"], 1)

    @patch(f"{VIEW}.AccountUtils.get_account_tree")
    def test_get_tree_passes_filters_to_utils(self, mock_tree):
        """coa_entity_type and is_mother_coa query params reach the utility."""
        mock_tree.return_value = []

        self.client.get(
            self._url("get-account-tree"),
            {"coa_entity_type": "LOCATION", "is_mother_coa": "true"},
        )

        called_filters = mock_tree.call_args.kwargs["filters"]
        self.assertEqual(called_filters["coa_entity_type"], "LOCATION")
        self.assertTrue(called_filters["is_mother_coa"])

    @patch(f"{VIEW}.AccountUtils.get_account_tree")
    def test_get_tree_django_validation_error_returns_400(self, mock_tree):
        """DjangoValidationError → 400."""
        mock_tree.side_effect = DjangoValidationError("bad filter")

        response = self.client.get(self._url("get-account-tree"))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.get_account_tree")
    def test_get_tree_unexpected_error_returns_500(self, mock_tree):
        """Unexpected exception → 500."""
        mock_tree.side_effect = RuntimeError("crash")

        response = self.client.get(self._url("get-account-tree"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ════════════════════════════════════════════════════════════════════════
    # GET get-tree-detailed
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.get_account_tree_detailed")
    def test_get_tree_detailed_returns_200_with_success_true(self, mock_detailed):
        """get-tree-detailed returns {'success': True, 'data': [...]}."""
        mock_detailed.return_value = [{"id": 1, "stats": {}}]

        response = self.client.get(self._url("get-account-tree-detailed"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["success"])
        self.assertIn("data", response.data)

    @patch(f"{VIEW}.AccountUtils.get_account_tree_detailed")
    def test_get_tree_detailed_drf_validation_error_returns_400(self, mock_detailed):
        """DRFValidationError → 400."""
        mock_detailed.side_effect = DRFValidationError("bad request")

        response = self.client.get(self._url("get-account-tree-detailed"))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # ════════════════════════════════════════════════════════════════════════
    # GET get-mother-coa
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.get_mother_coa_accounts")
    def test_get_mother_coa_returns_200_with_total(self, mock_mother):
        """
        get-mother-coa returns 200 with {'success', 'accounts', 'total'}.
        total must equal len(accounts).
        """
        mock_mother.return_value = [{"id": 1}, {"id": 2}]

        response = self.client.get(self._url("get-mother-coa-accounts"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["success"])
        self.assertEqual(response.data["total"], 2)
        self.assertEqual(len(response.data["accounts"]), 2)

    @patch(f"{VIEW}.AccountUtils.get_mother_coa_accounts")
    def test_get_mother_coa_empty_list_returns_200_total_zero(self, mock_mother):
        """Empty account list → 200 with total=0."""
        mock_mother.return_value = []

        response = self.client.get(self._url("get-mother-coa-accounts"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total"], 0)

    @patch(f"{VIEW}.AccountUtils.get_mother_coa_accounts")
    def test_get_mother_coa_unexpected_error_returns_500(self, mock_mother):
        """Unexpected exception → 500."""
        mock_mother.side_effect = RuntimeError("unexpected")

        response = self.client.get(self._url("get-mother-coa-accounts"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ════════════════════════════════════════════════════════════════════════
    # GET get-coa-by-entity
    # ════════════════════════════════════════════════════════════════════════

    def test_get_coa_by_entity_missing_both_params_returns_400(self):
        """
        entity_type and entity_id are both required.
        Missing both → 400 with error key.
        """
        response = self.client.get(self._url("get-coa-by-entity"))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)
        self.assertIn("entity_type", response.data["error"])
        self.assertIn("entity_id", response.data["error"])

    def test_get_coa_by_entity_missing_entity_id_returns_400(self):
        """entity_type present but entity_id missing → 400."""
        response = self.client.get(
            self._url("get-coa-by-entity"), {"entity_type": "LOCATION"}
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_get_coa_by_entity_missing_entity_type_returns_400(self):
        """entity_id present but entity_type missing → 400."""
        response = self.client.get(
            self._url("get-coa-by-entity"), {"entity_id": "123"}
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(f"{VIEW}.AccountUtils.get_coa_by_entity")
    def test_get_coa_by_entity_valid_params_returns_200(self, mock_coa):
        """
        Both params present → 200 with {'success', 'entity_type',
        'entity_id', 'accounts', 'total'}.
        """
        mock_coa.return_value = [{"id": 10, "name": "Cash"}]

        response = self.client.get(
            self._url("get-coa-by-entity"),
            {"entity_type": "LOCATION", "entity_id": "abc-123"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["success"])
        self.assertEqual(response.data["entity_type"], "LOCATION")
        self.assertEqual(response.data["entity_id"], "abc-123")
        self.assertEqual(response.data["total"], 1)

    @patch(f"{VIEW}.AccountUtils.get_coa_by_entity")
    def test_get_coa_by_entity_unexpected_error_returns_500(self, mock_coa):
        """Unexpected exception → 500."""
        mock_coa.side_effect = RuntimeError("crash")

        response = self.client.get(
            self._url("get-coa-by-entity"),
            {"entity_type": "LOCATION", "entity_id": "abc"},
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ════════════════════════════════════════════════════════════════════════
    # POST create-coa-for-entity
    # ════════════════════════════════════════════════════════════════════════

    def test_create_coa_for_entity_missing_all_fields_returns_400(self):
        """
        entity_type, entity_id, entity_number are all required.
        Empty payload → 400.
        """
        response = self.client.post(
            self._url("create-coa-for-entity"), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    def test_create_coa_for_entity_missing_entity_number_returns_400(self):
        """entity_number missing → 400."""
        response = self.client.post(
            self._url("create-coa-for-entity"),
            {"entity_type": "LOCATION", "entity_id": "abc"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_coa_for_entity_unknown_entity_type_returns_404(self):
        """
        _get_entity_instance returns None for unknown entity_type
        → 404 "not found".
        """
        response = self.client.post(
            self._url("create-coa-for-entity"),
            {
                "entity_type": "UNKNOWN_TYPE",
                "entity_id": "abc",
                "entity_number": 1,
            },
            format="json",
        )

        # entity_model_map doesn't have UNKNOWN_TYPE → _get_entity_instance → None → 404
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountViewSet._get_entity_instance")
    @patch(f"{VIEW}.AccountingUtils.get_user_company")
    @patch(f"{VIEW}.COASyncUtils.create_coa_for_new_entity")
    def test_create_coa_for_entity_valid_returns_201(
        self, mock_create_coa, mock_get_company, mock_get_entity
    ):
        """All required fields + a known entity_type → 201."""
        mock_company = MagicMock()
        mock_get_company.return_value = [mock_company]
        mock_get_entity.return_value = MagicMock()
        mock_create_coa.return_value = {"created": 15, "entity_type": "LOCATION"}

        response = self.client.post(
            self._url("create-coa-for-entity"),
            {"entity_type": "LOCATION", "entity_id": "abc-123", "entity_number": 1},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("created", response.data)

    # ════════════════════════════════════════════════════════════════════════
    # POST resync-coa-for-entity
    # ════════════════════════════════════════════════════════════════════════

    def test_resync_coa_for_entity_missing_fields_returns_400(self):
        """Missing required fields → 400."""
        response = self.client.post(
            self._url("resync-coa-for-entity"), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountViewSet._get_entity_instance")
    @patch(f"{VIEW}.AccountingUtils.get_user_company")
    @patch(f"{VIEW}.COASyncUtils.resync_coa_for_entity")
    def test_resync_coa_for_entity_valid_returns_200(
        self, mock_resync, mock_get_company, mock_get_entity
    ):
        """Valid payload → 200 with resync result."""
        mock_get_company.return_value = [MagicMock()]
        mock_get_entity.return_value = MagicMock()
        mock_resync.return_value = {"updated": 10, "skipped": 2}

        response = self.client.post(
            self._url("resync-coa-for-entity"),
            {
                "entity_type": "LOCATION",
                "entity_id": "abc",
                "entity_number": 1,
                "force_recreate": False,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("updated", response.data)

    # ════════════════════════════════════════════════════════════════════════
    # GET coa-sync-status
    # ════════════════════════════════════════════════════════════════════════

    def test_coa_sync_status_missing_params_returns_400(self):
        """entity_type and entity_id both required → 400 when missing."""
        response = self.client.get(self._url("get-coa-sync-status"))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountingUtils.get_user_company")
    @patch(f"{VIEW}.COASyncUtils.get_coa_sync_status")
    def test_coa_sync_status_valid_params_returns_200(self, mock_status, mock_company):
        """Valid entity_type + entity_id → 200 with status info."""
        mock_company.return_value = [MagicMock()]
        mock_status.return_value = {"synced": True, "last_synced_at": "2025-01-01"}

        response = self.client.get(
            self._url("get-coa-sync-status"),
            {"entity_type": "LOCATION", "entity_id": "abc-123"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("synced", response.data)

    # ════════════════════════════════════════════════════════════════════════
    # GET get-entity
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.get_entities")
    def test_get_entity_returns_200_with_data_key(self, mock_entities):
        """
        get-entity returns 200 with {'data': [...]}.
        """
        mock_entities.return_value = [{"id": 5, "name": "Head Office"}]

        response = self.client.get(self._url("get-entity"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("data", response.data)
        self.assertEqual(response.data["data"][0]["id"], 5)

    @patch(f"{VIEW}.AccountUtils.get_entities")
    def test_get_entity_unexpected_error_returns_500(self, mock_entities):
        """Unexpected exception → 500."""
        mock_entities.side_effect = RuntimeError("crash")

        response = self.client.get(self._url("get-entity"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ════════════════════════════════════════════════════════════════════════
    # GET <pk>/get-account-history
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.AccountUtils.get_account_history")
    def test_get_account_history_returns_200(self, mock_history):
        """Valid pk returns 200 with history list."""
        mock_history.return_value = [{"changed_at": "2025-01-01", "field": "name"}]

        response = self.client.get(self._url("get-account-history", pk=1))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["field"], "name")

    @patch(f"{VIEW}.AccountUtils.get_account_history")
    def test_get_account_history_account_does_not_exist_returns_404(self, mock_history):
        """Account.DoesNotExist → 404."""
        from accounting.models import Account
        mock_history.side_effect = Account.DoesNotExist

        response = self.client.get(self._url("get-account-history", pk=9999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.AccountUtils.get_account_history")
    def test_get_account_history_database_error_returns_500(self, mock_history):
        """DatabaseError → 500."""
        mock_history.side_effect = DatabaseError("db failure")

        response = self.client.get(self._url("get-account-history", pk=1))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ════════════════════════════════════════════════════════════════════════
    # GET get-account-model-history
    # ════════════════════════════════════════════════════════════════════════

    @patch(f"{VIEW}.get_model_class_history")
    def test_get_account_model_history_returns_200(self, mock_model_history):
        """get-account-model-history returns 200 with the history list."""
        mock_model_history.return_value = [{"version": 1, "changed_at": "2025-01-01"}]

        response = self.client.get(self._url("get-account-model-history"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["version"], 1)

    @patch(f"{VIEW}.get_model_class_history")
    def test_get_account_model_history_database_error_returns_500(self, mock_model_history):
        """DatabaseError → 500."""
        mock_model_history.side_effect = DatabaseError("db crash")

        response = self.client.get(self._url("get-account-model-history"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIn("error", response.data)

    @patch(f"{VIEW}.get_model_class_history")
    def test_get_account_model_history_unexpected_error_returns_500(self, mock_model_history):
        """Unexpected exception → 500."""
        mock_model_history.side_effect = RuntimeError("unexpected")

        response = self.client.get(self._url("get-account-model-history"))

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
