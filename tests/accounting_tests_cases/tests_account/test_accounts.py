from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework import status
from django.contrib.auth import get_user_model

from accounting.models import Account  # adjust if model path differs


User = get_user_model()


class AccountAPITestCase(APITestCase):

    def setUp(self):
        """
        Setup user and authenticate before each test
        """
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass123"
        )
        self.client.force_authenticate(user=self.user)

        # Base valid payload
        self.valid_payload = {
            "name": "Cash Account",
            "code": "1001",
            "account_type": "ASSET",  # adjust according to your choices
            "is_active": True
        }

        self.base_url = "/api/accounts/"  # adjust if your route differs

    # -------------------------------------------------------
    # ✅ 1. Create account with valid data → 201
    # -------------------------------------------------------
    def test_create_account_success(self):
        response = self.client.post(self.base_url, self.valid_payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Account.objects.count(), 1)
        self.assertEqual(Account.objects.first().name, "Cash Account")

    # -------------------------------------------------------
    # ✅ 2. Fetch account list → 200
    # -------------------------------------------------------
    def test_fetch_account_list(self):
        Account.objects.create(**self.valid_payload)

        response = self.client.get(self.base_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    # -------------------------------------------------------
    # ✅ 3. Retrieve account by ID → 200
    # -------------------------------------------------------
    def test_retrieve_account_by_id(self):
        account = Account.objects.create(**self.valid_payload)

        response = self.client.get(f"{self.base_url}{account.id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], account.id)
        self.assertEqual(response.data["name"], account.name)

    # -------------------------------------------------------
    # ✅ 4. Update account → 200
    # -------------------------------------------------------
    def test_update_account_success(self):
        account = Account.objects.create(**self.valid_payload)

        updated_data = self.valid_payload.copy()
        updated_data["name"] = "Updated Cash Account"

        response = self.client.put(
            f"{self.base_url}{account.id}/",
            updated_data,
            format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        account.refresh_from_db()
        self.assertEqual(account.name, "Updated Cash Account")

    # -------------------------------------------------------
    # ✅ 5. Delete account → 204
    # -------------------------------------------------------
    def test_delete_account_success(self):
        account = Account.objects.create(**self.valid_payload)

        response = self.client.delete(f"{self.base_url}{account.id}/")

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(Account.objects.count(), 0)
