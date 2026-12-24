from django.contrib.auth.models import User
from rest_framework.test import APITestCase
from .models import AdminProfile, BusinessProfile, Category, Product, Report, School


class ModerationTests(APITestCase):
    def setUp(self):
        school = School.objects.create(name="School A")
        other = School.objects.create(name="School B")
        category = Category.objects.create(name="Services")
        self.admin = User.objects.create_user(username="moderator")
        AdminProfile.objects.create(user=self.admin, role=AdminProfile.SUPER_ADMIN)
        owner = User.objects.create_user(username="owner")
        other_owner = User.objects.create_user(username="other")
        business = BusinessProfile.objects.create(user=owner, name="Shop", school=school, category=category)
        second = BusinessProfile.objects.create(user=other_owner, name="Store", school=other, category=category)
        product = Product.objects.create(business=business, name="Repair", price="10")
        self.report = Report.objects.create(reporter=owner, report_type=Report.PRODUCT, product=product, reason="Listing issue")
        Report.objects.create(reporter=owner, report_type=Report.BUSINESS, business=second, reason="Business issue", review_status=Report.DISMISSED)
        self.school = school
        self.client.force_authenticate(self.admin)

    def test_counts_and_filters(self):
        response = self.client.get("/api/admin-moderation/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["counts"], {"pending": 1, "resolved": 0, "dismissed": 1, "total": 2})
        filtered = self.client.get("/api/admin-moderation/", {"school": self.school.pk, "type": "product", "search": "Repair"})
        self.assertEqual(filtered.data["count"], 1)
        self.assertEqual(filtered.data["results"][0]["target"], "Repair")

    def test_review_updates_summary(self):
        result = self.client.post(f"/api/reports/{self.report.pk}/review/", {"outcome": "reviewed"}, format="json")
        self.assertEqual(result.status_code, 200)
        counts = self.client.get("/api/admin-moderation/").data["counts"]
        self.assertEqual(counts["resolved"], 1)
        self.assertEqual(counts["pending"], 0)
