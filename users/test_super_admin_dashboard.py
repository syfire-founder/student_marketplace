from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from .models import (
    AdminProfile, AppVisit, BusinessProfile, Category, Report, School, UserProfile,
)


class SuperAdminDashboardTests(APITestCase):
    def setUp(self):
        self.a = School.objects.create(name="School A")
        self.b = School.objects.create(name="School B")
        self.category = Category.objects.create(name="Services")
        self.admin = User.objects.create_user(username="dashboard_admin")
        AdminProfile.objects.create(user=self.admin, role=AdminProfile.SUPER_ADMIN)
        self.users = []
        for name, school in [("a", self.a), ("b", self.b)]:
            user = User.objects.create_user(username="dashboard_" + name)
            UserProfile.objects.create(user=user, school=school)
            business = BusinessProfile.objects.create(
                user=user, school=school, category=self.category, name="Business " + name,
            )
            AppVisit.objects.create(user=user)
            Report.objects.create(
                reporter=user, business=business, report_type=Report.BUSINESS,
                reason="Example report",
            )
            self.users.append(user)
        self.url = "/api/admin-analytics/"

    def test_global_and_school_dashboard(self):
        self.client.force_authenticate(self.admin)
        global_data = self.client.get(self.url)
        self.assertEqual(global_data.status_code, 200)
        self.assertEqual(global_data.data["total_users"], 2)
        self.assertEqual(global_data.data["total_business_profiles"], 2)
        self.assertEqual(global_data.data["app_visits_today"], 2)
        self.assertEqual(global_data.data["pending_reports"], 2)
        self.assertEqual(len(global_data.data["schools"]), 2)
        self.assertEqual(len(global_data.data["app_visits_daily"]), 30)
        scoped = self.client.get(self.url, {"school": self.a.pk})
        self.assertEqual(scoped.status_code, 200)
        for key in ["total_users", "total_business_profiles", "app_visits_today",
                    "pending_reports", "pending_business_reports"]:
            self.assertEqual(scoped.data[key], 1, key)
        self.assertEqual(scoped.data["business_profiles_by_category"][0]["count"], 1)
        self.assertEqual(sum(r["count"] for r in scoped.data["users_registered_daily"]), 1)

    def test_unknown_and_invalid_school(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(self.url, {"school": "invalid"}).status_code, 400)
        self.assertEqual(self.client.get(self.url, {"school": 999999}).status_code, 404)

    def test_regular_user_cannot_open_dashboard(self):
        self.client.force_authenticate(self.users[0])
        self.assertIn(self.client.get(self.url).status_code, (401, 403))

    def test_users_directory_global_school_and_search(self):
        self.client.force_authenticate(self.admin)
        url = "/api/admin-users/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        scoped = self.client.get(url, {"school": self.a.pk})
        self.assertEqual(scoped.data["count"], 1)
        self.assertEqual(scoped.data["results"][0]["username"], "dashboard_a")
        found = self.client.get(url, {"search": "Business b"})
        self.assertEqual(found.data["count"], 1)
        self.assertEqual(found.data["results"][0]["school"]["id"], self.b.pk)
        self.assertEqual(self.client.get(url, {"school": "bad"}).status_code, 400)
        self.assertEqual(self.client.get(url, {"school": 999999}).status_code, 404)

    def test_users_directory_pagination(self):
        for i in range(26):
            User.objects.create_user(username=f"extra_{i:02}")
        self.client.force_authenticate(self.admin)
        response = self.client.get("/api/admin-users/", {"page": 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 28)
        self.assertEqual(response.data["page"], 2)
        self.assertEqual(len(response.data["results"]), 3)

    def test_users_directory_requires_super_admin(self):
        self.client.force_authenticate(self.users[0])
        self.assertIn(self.client.get("/api/admin-users/").status_code, (401, 403))
