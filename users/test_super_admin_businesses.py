from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from .models import AdminProfile, BusinessProfile, Category, Product, School


class SuperAdminBusinessesTests(APITestCase):
    def setUp(self):
        self.a = School.objects.create(name="School A")
        self.b = School.objects.create(name="School B")
        self.services = Category.objects.create(name="Services")
        self.food = Category.objects.create(name="Food")
        self.admin = User.objects.create_user(username="super_admin")
        AdminProfile.objects.create(user=self.admin, role=AdminProfile.SUPER_ADMIN)
        self.owner = User.objects.create_user(username="owner_a", email="a@example.com")
        other = User.objects.create_user(username="owner_b")
        self.business = BusinessProfile.objects.create(
            user=self.owner, name="Repair Shop", school=self.a, category=self.services,
        )
        BusinessProfile.objects.create(
            user=other, name="Cafe", school=self.b, category=self.food, is_suspended=True,
        )
        self.url = "/api/admin-businesses/"

    def test_global_and_filters(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(len(response.data["categories"]), 2)
        for params in (
            {"school": self.a.pk}, {"category": self.services.pk},
            {"status": "active"}, {"search": "owner_a"}, {"search": "Repair"},
        ):
            result = self.client.get(self.url, params)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data["count"], 1)
            self.assertEqual(result.data["results"][0]["id"], self.business.pk)
        suspended = self.client.get(self.url, {"status": "suspended"})
        self.assertTrue(suspended.data["results"][0]["is_suspended"])
        self.assertEqual(response.data["results"][1]["listing_count"], 0)

    def test_invalid_filters(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(self.url, {"school": "bad"}).status_code, 400)
        self.assertEqual(self.client.get(self.url, {"category": 999999}).status_code, 404)
        self.assertEqual(self.client.get(self.url, {"status": "bad"}).status_code, 400)

    def test_directory_requires_super_admin(self):
        self.client.force_authenticate(self.owner)
        self.assertIn(self.client.get(self.url).status_code, (401, 403))
