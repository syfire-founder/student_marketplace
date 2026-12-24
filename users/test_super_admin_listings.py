from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from .models import AdminProfile, BusinessProfile, Category, ListingImage, Product, School


class SuperAdminListingsTests(APITestCase):
    def setUp(self):
        self.a = School.objects.create(name="School A")
        self.b = School.objects.create(name="School B")
        self.category = Category.objects.create(name="Electronics")
        self.admin = User.objects.create_user(username="listing_admin")
        AdminProfile.objects.create(user=self.admin, role=AdminProfile.SUPER_ADMIN)
        self.owner = User.objects.create_user(username="listing_owner")
        other = User.objects.create_user(username="other_owner")
        self.business = BusinessProfile.objects.create(
            user=self.owner, name="Repair Shop", school=self.a, category=self.category,
        )
        other_business = BusinessProfile.objects.create(
            user=other, name="Market", school=self.b, category=self.category,
        )
        self.product = Product.objects.create(
            business=self.business, name="Mouse", category=self.category,
            price="2500.00", listing_type=Product.PRODUCT,
        )
        ListingImage.objects.create(product=self.product, image="listing_images/mouse.jpg")
        Product.objects.create(
            business=other_business, name="Repair", listing_type=Product.SERVICE,
            is_available=False, is_private=True,
        )
        self.url = "/api/admin-listings/"

    def test_global_and_filters(self):
        self.client.force_authenticate(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        for params in (
            {"school": self.a.pk}, {"category": self.category.pk},
            {"type": "product"}, {"availability": "available"},
            {"search": "Mouse"}, {"search": "Repair Shop"},
        ):
            result = self.client.get(self.url, params)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data["count"], 1)
            self.assertEqual(result.data["results"][0]["id"], self.product.pk)
        item = self.client.get(self.url, {"type": "service", "availability": "unavailable"}).data["results"][0]
        self.assertTrue(item["is_private"])
        self.assertIsNone(item["category"])
        product = self.client.get(self.url, {"type": "product"}).data["results"][0]
        self.assertEqual(product["price"], "2500.00")
        self.assertEqual(product["business"]["owner"], self.owner.username)
        self.assertEqual(len(product["images"]), 1)

    def test_invalid_filters(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(self.url, {"school": "bad"}).status_code, 400)
        self.assertEqual(self.client.get(self.url, {"category": 999999}).status_code, 404)
        self.assertEqual(self.client.get(self.url, {"type": "bad"}).status_code, 400)
        self.assertEqual(self.client.get(self.url, {"availability": "bad"}).status_code, 400)

    def test_directory_requires_super_admin(self):
        self.client.force_authenticate(self.owner)
        self.assertIn(self.client.get(self.url).status_code, (401, 403))
