from django.contrib.auth.models import User
from rest_framework.test import APITestCase
from .models import AdminProfile, School, CampusLocation


class SchoolLocationsTests(APITestCase):
    def setUp(self):
        user = User.objects.create_user(username="location_admin")
        AdminProfile.objects.create(user=user, role=AdminProfile.SUPER_ADMIN)
        self.client.force_authenticate(user)
        self.school = School.objects.create(name="School A")
        self.url = f"/api/admin-schools/{self.school.pk}/locations/"

    def test_list_create_edit(self):
        location = CampusLocation.objects.create(school=self.school, name="Main campus")
        self.assertEqual(self.client.get(self.url).data[0]["id"], location.pk)
        r = self.client.post(self.url, {"name": "North campus"}, format="json")
        self.assertEqual(r.status_code, 201)
        r = self.client.patch(f"{self.url}{location.pk}/", {"name": "Central campus"}, format="json")
        self.assertEqual(r.status_code, 200)
        location.refresh_from_db()
        self.assertEqual(location.name, "Central campus")
        self.assertEqual(self.client.post(self.url, {"name": "central campus"}, format="json").status_code, 400)
