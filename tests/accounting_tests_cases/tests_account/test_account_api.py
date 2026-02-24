# accounting/tests/test_account_api.py

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status
from django.contrib.auth import get_user_model
from unittest.mock import patch

User = get_user_model()


class AccountAPITest(TestCase):

    def setUp(self):
        self.client = APIClient()

        # Create authenticated user
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass123"
        )

        self.client.force_authenticate(user=self.user)

    # 1️⃣ GET ACCOUNTS (SUCCESS)
    @patch("accounting.accounts.views.account_viewset.AccountUtils.get_accounts")
    def test_get_accounts_success(self, mock_get_accounts):
        mock_get_accounts.return_value = [{"id": 1, "name": "Cash"}]

        url = reverse("accounting:account-get-accounts")
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]["name"], "Cash")

    # 2️⃣ CREATE ACCOUNT (SUCCESS)
    @patch("accounting.accounts.views.account_viewset.AccountUtils.create_account")
    def test_create_account_success(self, mock_create_account):
        mock_create_account.return_value = {"id": 1, "name": "New Account"}

        url = reverse("accounting:account-create-account")
        response = self.client.post(url, {"name": "New Account"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["name"], "New Account")

    # 3️⃣ CREATE ACCOUNT VALIDATION ERROR
    @patch("accounting.accounts.views.account_viewset.AccountUtils.create_account")
    def test_create_account_validation_error(self, mock_create_account):
        from django.core.exceptions import ValidationError
        mock_create_account.side_effect = ValidationError("Invalid data")

        url = reverse("accounting:account-create-account")
        response = self.client.post(url, {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # 4️⃣ UPDATE ACCOUNT SUCCESS
    @patch("accounting.accounts.views.account_viewset.AccountUtils.update_account")
    def test_update_account_success(self, mock_update_account):
        mock_update_account.return_value = {"id": 1, "name": "Updated"}

        url = reverse("accounting:account-update-account", args=[1])
        response = self.client.put(url, {"name": "Updated"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Updated")

    # 5️⃣ DELETE ACCOUNT SUCCESS
    @patch("accounting.accounts.views.account_viewset.AccountUtils.delete_account")
    def test_delete_account_success(self, mock_delete_account):
        mock_delete_account.return_value = None

        url = reverse("accounting:account-delete-account", args=[1])
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("deleted successfully", response.data["message"])

    # 6️⃣ GET ACCOUNT DETAIL SUCCESS
    @patch("accounting.accounts.views.account_viewset.AccountUtils.get_particular_account")
    @patch("accounting.accounts.views.account_viewset.Account.objects.get")
    def test_get_account_success(self, mock_get, mock_get_particular):
        mock_account = object()
        mock_get.return_value = mock_account
        mock_get_particular.return_value = {"id": 1, "name": "Cash"}

        url = reverse("accounting:account-get-account", args=[1])
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["name"], "Cash")

    # 7️⃣ GET TREE SUCCESS
    @patch("accounting.accounts.views.account_viewset.AccountUtils.get_account_tree")
    def test_get_tree_success(self, mock_get_tree):
        mock_get_tree.return_value = [{"id": 1, "children": []}]
        url = reverse("accounting:account-get-account-tree")  
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["success"])
    # 8️⃣ GET MOTHER COA SUCCESS
    @patch("accounting.accounts.views.account_viewset.AccountUtils.get_mother_coa_accounts")
    def test_get_mother_coa(self, mock_method):
        mock_method.return_value = [{"id": 1}]
        url = reverse("accounting:account-get-mother-coa-accounts") 
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total"], 1)
    # 9️⃣ GET COA BY ENTITY MISSING PARAMS
    def test_get_coa_by_entity_missing_params(self):
        url = reverse("accounting:account-get-coa-by-entity")
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # 🔟 CREATE COA FOR ENTITY MISSING PARAMS
    def test_create_coa_for_entity_missing_data(self):
        url = reverse("accounting:account-create-coa-for-entity")
        response = self.client.post(url, {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)