from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework import status
from django.contrib.auth import get_user_model


User = get_user_model()


class AccountAPITestCase(APITestCase):
    """
    Positive API tests for Account ViewSet
    """

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="api_test_user",
            password="strongpassword123"
        )

    def setUp(self):
        self.client.force_authenticate(user=self.user)
        self.list_url = reverse("accounts-list")

        # IMPORTANT:
        # You must replace this payload with EXACT required fields
        # from your Account serializer.
        self.valid_payload = {
            "code": "ACC1001",
            "name": "Test Account",
        }

    # -------------------------------------------------
    # ✅ Create Account → 201
    # -------------------------------------------------
    def test_create_account(self):
        response = self.client.post(
            self.list_url,
            self.valid_payload,
            format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    # -------------------------------------------------
    # ✅ Fetch Account List → 200
    # -------------------------------------------------
    def test_account_list(self):
        self.client.post(self.list_url, self.valid_payload, format="json")

        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    # -------------------------------------------------
    # ✅ Retrieve Account by ID → 200
    # -------------------------------------------------
    def test_account_retrieve(self):
        create_response = self.client.post(
            self.list_url,
            self.valid_payload,
            format="json"
        )

        account_id = create_response.data.get("id")

        detail_url = reverse("accounts-detail", args=[account_id])
        response = self.client.get(detail_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    # -------------------------------------------------
    # ✅ Update Account → 200
    # -------------------------------------------------
    def test_account_update(self):
        create_response = self.client.post(
            self.list_url,
            self.valid_payload,
            format="json"
        )

        account_id = create_response.data.get("id")

        updated_payload = self.valid_payload.copy()
        updated_payload["name"] = "Updated Account Name"

        detail_url = reverse("accounts-detail", args=[account_id])

        response = self.client.put(
            detail_url,
            updated_payload,
            format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    # -------------------------------------------------
    # ✅ Delete Account → 204
    # -------------------------------------------------
    def test_account_delete(self):
        create_response = self.client.post(
            self.list_url,
            self.valid_payload,
            format="json"
        )

        account_id = create_response.data.get("id")

        detail_url = reverse("accounts-detail", args=[account_id])

        response = self.client.delete(detail_url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
