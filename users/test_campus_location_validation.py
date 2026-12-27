from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, APITestCase
from users.serializers import BusinessProfileSerializer

from users.admin import BusinessProfileAdminForm
from users.models import (
    BusinessProfile,
    CampusLocation,
    Category,
    School,
    UserProfile,
)


class BusinessProfileCampusLocationAPITests(APITestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="Campus API School A")
        self.school_b = School.objects.create(name="Campus API School B")
        self.category = Category.objects.create(name="Campus API Category")

        self.location_a = CampusLocation.objects.create(
            school=self.school_a,
            name="Main Hall",
        )
        self.location_b = CampusLocation.objects.create(
            school=self.school_b,
            name="Other Campus Hall",
        )

        self.user = User.objects.create_user(
            username="campus_api_owner",
            password="StrongTestPassword!987",
        )
        UserProfile.objects.create(user=self.user, school=self.school_a)

        self.business = BusinessProfile.objects.create(
            user=self.user,
            name="Campus API Business",
            category=self.category,
            school=self.school_a,
            campus_location=self.location_a,
        )
        self.url = f"/api/businessprofiles/{self.business.pk}/"

        self.client.force_authenticate(user=self.user)

    def test_owner_can_update_to_location_in_their_school(self):
        response = self.client.patch(
            self.url,
            {"campus_location": self.location_a.pk},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.business.refresh_from_db()
        self.assertEqual(self.business.campus_location_id, self.location_a.pk)

    def test_owner_cannot_assign_location_from_another_school(self):
        response = self.client.patch(
            self.url,
            {"campus_location": self.location_b.pk},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.business.refresh_from_db()
        self.assertEqual(self.business.campus_location_id, self.location_a.pk)

    def test_other_location_requires_details(self):
        other_location = CampusLocation.objects.create(
            school=self.school_a,
            name="Others",
            is_other=True,
        )

        response = self.client.patch(
            self.url,
            {"campus_location": other_location.pk},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("location_details", response.data)

    def test_other_location_accepts_details(self):
        other_location = CampusLocation.objects.create(
            school=self.school_a,
            name="Others",
            is_other=True,
        )

        response = self.client.patch(
            self.url,
            {
                "campus_location": other_location.pk,
                "location_details": "Near the library",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.business.refresh_from_db()
        self.assertEqual(self.business.campus_location_id, other_location.pk)
        self.assertEqual(self.business.location_details, "Near the library")

    def test_switching_from_other_to_normal_location_clears_details(self):
        other_location = CampusLocation.objects.create(
            school=self.school_a,
            name="Others",
            is_other=True,
        )
        self.business.campus_location = other_location
        self.business.location_details = "Behind the student centre"
        self.business.save()

        response = self.client.patch(
            self.url,
            {"campus_location": self.location_a.pk},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.business.refresh_from_db()
        self.assertEqual(self.business.campus_location_id, self.location_a.pk)
        self.assertEqual(self.business.location_details, "")

    def test_cannot_clear_location_when_school_has_locations(self):
        response = self.client.patch(
            self.url,
            {"campus_location": None},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("campus_location", response.data)
        self.business.refresh_from_db()
        self.assertEqual(self.business.campus_location_id, self.location_a.pk)
    def test_null_location_clears_details_when_school_has_no_locations(self):
        empty_school = School.objects.create(name="Campus API Empty School")
        empty_user = User.objects.create_user(
            username="campus_api_empty_owner",
            password="StrongTestPassword!987",
        )
        UserProfile.objects.create(user=empty_user, school=empty_school)
        business = BusinessProfile.objects.create(
            user=empty_user,
            name="Legacy Location Business",
            category=self.category,
            school=empty_school,
            location_details="Old location details",
        )

        self.client.force_authenticate(user=empty_user)
        response = self.client.patch(
            f"/api/businessprofiles/{business.pk}/",
            {"name": "Updated Business"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        business.refresh_from_db()
        self.assertEqual(business.location_details, "")

    def test_partial_update_preserves_existing_location_and_details(self):
        other_location = CampusLocation.objects.create(
            school=self.school_a,
            name="Others",
            is_other=True,
        )
        self.business.campus_location = other_location
        self.business.location_details = "Behind the student centre"
        self.business.save()

        response = self.client.patch(
            self.url,
            {"name": "Renamed Campus Business"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.business.refresh_from_db()
        self.assertEqual(self.business.campus_location_id, other_location.pk)
        self.assertEqual(
            self.business.location_details,
            "Behind the student centre",
        )
class BusinessProfileCampusLocationSerializerTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="Serializer School A")
        self.school_b = School.objects.create(name="Serializer School B")
        self.category = Category.objects.create(name="Serializer Category")

        self.location_a = CampusLocation.objects.create(
            school=self.school_a,
            name="School A Hall",
        )
        self.location_b = CampusLocation.objects.create(
            school=self.school_b,
            name="School B Hall",
        )

        self.user = User.objects.create_user(
            username="serializer_owner",
            password="StrongTestPassword!987",
        )
        self.user_profile = UserProfile.objects.create(
            user=self.user,
            school=self.school_a,
        )

        self.business = BusinessProfile.objects.create(
            user=self.user,
            name="Serializer Test Business",
            category=self.category,
            school=self.school_a,
            campus_location=self.location_a,
        )

        self.factory = APIRequestFactory()

    def make_request(self, user):
        request = self.factory.patch("/")
        request.user = user
        return request

    def test_update_accepts_location_from_business_school(self):
        serializer = BusinessProfileSerializer(
            self.business,
            data={"campus_location": self.location_a.pk},
            partial=True,
            context={"request": self.make_request(self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_update_rejects_when_owner_school_differs_from_business_school(self):
        self.user_profile.school = self.school_b
        self.user_profile.save(update_fields=["school"])

        serializer = BusinessProfileSerializer(
            self.business,
            data={"campus_location": self.location_a.pk},
            partial=True,
            context={"request": self.make_request(self.user)},
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("campus_location", serializer.errors)

    def test_creation_accepts_location_from_owner_school(self):
        serializer = BusinessProfileSerializer(
            data={
                "name": "New Serializer Business",
                "category": self.category.pk,
                "campus_location": self.location_a.pk,
            },
            context={"request": self.make_request(self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_creation_rejects_location_from_another_school(self):
        serializer = BusinessProfileSerializer(
            data={
                "name": "Invalid Serializer Business",
                "category": self.category.pk,
                "campus_location": self.location_b.pk,
            },
            context={"request": self.make_request(self.user)},
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("campus_location", serializer.errors)

class BusinessProfileCampusLocationAdminFormTests(TestCase):
    def setUp(self):
        self.school_a = School.objects.create(name="Campus Admin School A")
        self.school_b = School.objects.create(name="Campus Admin School B")
        self.category = Category.objects.create(name="Campus Admin Category")
        self.location_b = CampusLocation.objects.create(
            school=self.school_b,
            name="School B Hall",
        )
        self.user = User.objects.create_user(
            username="campus_admin_form_owner",
            password="StrongTestPassword!987",
        )
        UserProfile.objects.create(
            user=self.user,
            school=self.school_a,
        )

    def form_data(self, school, campus_location):
        return {
            "user": self.user.pk,
            "name": "Admin Form Business",
            "description": "",
            "is_suspended": False,
            "category": self.category.pk,
            "school": school.pk,
            "campus_location": campus_location.pk if campus_location else "",
            "location_details": "",
        }

    def test_admin_form_rejects_location_from_another_school(self):
        form = BusinessProfileAdminForm(
            data=self.form_data(self.school_a, self.location_b)
        )

        self.assertFalse(form.is_valid())
        self.assertIn("campus_location", form.errors)

    def test_admin_form_accepts_location_from_selected_school(self):
        location_a = CampusLocation.objects.create(
            school=self.school_a,
            name="School A Hall",
        )
        form = BusinessProfileAdminForm(
            data=self.form_data(self.school_a, location_a)
        )

        self.assertTrue(form.is_valid(), form.errors)

    def test_admin_form_rejects_business_school_different_from_owner_school(self):
        form = BusinessProfileAdminForm(
            data=self.form_data(self.school_b, None)
        )

        self.assertFalse(form.is_valid())
        self.assertIn("school", form.errors)

    def test_admin_form_rejects_owner_without_selected_school(self):
        UserProfile.objects.filter(user=self.user).update(school=None)

        form = BusinessProfileAdminForm(
            data=self.form_data(self.school_a, None)
        )

        self.assertFalse(form.is_valid())
        self.assertIn("user", form.errors)

    def test_admin_form_accepts_matching_owner_and_business_school(self):
        form = BusinessProfileAdminForm(
            data=self.form_data(self.school_a, None)
        )

        self.assertTrue(form.is_valid(), form.errors)
