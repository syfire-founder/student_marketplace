from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APITestCase

from .models import School, UserProfile


class UserProfileAPITests(APITestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Profile Test University"
        )

        self.user = User.objects.create_user(
            username="profile_test_user",
            email="profile@example.com",
            password="TestPassword123!",
        )

        UserProfile.objects.update_or_create(
            user=self.user,
            defaults={"school": self.school},
        )

        self.url = "/api/profile/"

    def test_authenticated_user_can_retrieve_personal_profile(self):
        self.client.force_authenticate(user=self.user)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["username"], "profile_test_user")
        self.assertEqual(response.data["email"], "profile@example.com")
        self.assertEqual(
            response.data["school_name"],
            "Profile Test University",
        )

    def test_unauthenticated_user_cannot_retrieve_personal_profile(self):
        response = self.client.get(self.url)

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_email_is_read_only(self):
        self.client.force_authenticate(user=self.user)

        response = self.client.patch(
            self.url,
            {"email": "changed@example.com"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "profile@example.com")
