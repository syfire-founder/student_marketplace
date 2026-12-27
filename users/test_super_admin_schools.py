from django.contrib.auth.models import User
from rest_framework.test import APITestCase
from .models import AdminProfile, School, UserProfile


class SchoolManagementTests(APITestCase):
    def setUp(self):
        admin = User.objects.create_user(username="school_admin")
        AdminProfile.objects.create(user=admin, role=AdminProfile.SUPER_ADMIN)
        self.client.force_authenticate(admin)
        self.school = School.objects.create(name="School A", location="Accra")
        user = User.objects.create_user(username="student")
        UserProfile.objects.create(user=user, school=self.school)

    def test_directory_and_filters(self):
        r = self.client.get("/api/admin-schools/", {"search": "Accra", "status": "active"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["results"][0]["users"], 1)
        self.assertEqual(r.data["counts"]["total"], 1)

    def test_create_and_update(self):
        r = self.client.post("/api/admin-schools/", {"name": "School B"}, format="json")
        self.assertEqual(r.status_code, 201)
        r = self.client.patch(f"/api/admin-schools/{self.school.pk}/", {"is_active": False}, format="json")
        self.assertEqual(r.status_code, 200)
        self.school.refresh_from_db()
        self.assertFalse(self.school.is_active)
