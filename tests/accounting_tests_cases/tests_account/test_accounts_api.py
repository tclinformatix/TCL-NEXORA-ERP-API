from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework import status
from django.contrib.auth import get_user_model
from unittest.mock import patch

User = get_user_model()


class AccountAPITestCase(APITestCase):
    """
    Full API tests for Account ViewSet
    """

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="api_test_user",
            password="strongpassword123"
        )

    def setUp(self):
        self.client.force_authenticate(user=self.user)
        # Router basename assumed 'accounting:account'
        self.list_url = reverse("accounting:account-get-accounts")

        # Replace with required fields for your Account serializer
        self.valid_payload = {
            "code": "ACC1001",
            "name": "Test Account",
        }

    # -----------------------------
    # ✅ GET accounts list → 200
    # -----------------------------
    @patch("accounting.accounts.views.account_viewset.AccountUtils.get_accounts")
    def test_account_list(self, mock_get_accounts):
        mock_get_accounts.return_value = [self.valid_payload]

        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["name"], "Test Account")

    # -----------------------------
    # ✅ CREATE account → 201
    # -----------------------------
    @patch("accounting.accounts.views.account_viewset.AccountUtils.create_account")
    def test_create_account(self, mock_create_account):
        mock_create_account.return_value = self.valid_payload

        url = reverse("accounting:account-create-account")
        response = self.client.post(url, self.valid_payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["name"], "Test Account")

    # -----------------------------
    # ✅ RETRIEVE account → 200
    # -----------------------------
    @patch("accounting.accounts.views.account_viewset.AccountUtils.get_particular_account")
    @patch("accounting.accounts.views.account_viewset.Account.objects.get")
    def test_account_retrieve(self, mock_get, mock_get_particular):
        mock_account = object()
        mock_get.return_value = mock_account
        mock_get_particular.return_value = self.valid_payload

        url = reverse("accounting:account-get-account", args=[1])
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Test Account")

    # -----------------------------
    # ✅ UPDATE account → 200
    # -----------------------------
    @patch("accounting.accounts.views.account_viewset.AccountUtils.update_account")
    def test_account_update(self, mock_update_account):
        mock_update_account.return_value = {"code": "ACC1001", "name": "Updated Account"}

        url = reverse("accounting:account-update-account", args=[1])
        updated_payload = {"name": "Updated Account"}

        response = self.client.put(url, updated_payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Updated Account")

    # -----------------------------
    # ✅ DELETE account → 200
    # -----------------------------
    @patch("accounting.accounts.views.account_viewset.AccountUtils.delete_account")
    def test_account_delete(self, mock_delete_account):
        mock_delete_account.return_value = None

        url = reverse("accounting:account-delete-account", args=[1])
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("deleted successfully", response.data["message"])