from django.contrib import admin
from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase, override_settings

from users.models import AdminProfile


@override_settings(
    STORAGES={
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
)
class BluuBaseAdminSiteAccessTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def make_request(self, user):
        request = self.factory.get("/admin/")
        request.user = user
        return request

    def make_user(self, username, is_active=True, is_staff=True):
        return User.objects.create_user(
            username=username,
            password="StrongTestPassword!987",
            is_active=is_active,
            is_staff=is_staff,
        )

    def test_active_school_admin_can_access_admin_site(self):
        user = self.make_user("site_active_school_admin")
        AdminProfile.objects.create(
            user=user,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=True,
        )

        self.assertTrue(admin.site.has_permission(self.make_request(user)))

    def test_inactive_admin_profile_cannot_access_admin_site(self):
        user = self.make_user("site_inactive_profile")
        AdminProfile.objects.create(
            user=user,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=False,
        )

        self.assertFalse(admin.site.has_permission(self.make_request(user)))

    def test_invalid_admin_role_cannot_access_admin_site(self):
        user = self.make_user("site_invalid_role")
        AdminProfile.objects.create(
            user=user,
            role="invalid_role",
            is_active=True,
        )

        self.assertFalse(admin.site.has_permission(self.make_request(user)))

    def test_inactive_user_cannot_access_admin_site(self):
        user = self.make_user(
            "site_inactive_user",
            is_active=False,
        )
        AdminProfile.objects.create(
            user=user,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=True,
        )

        self.assertFalse(admin.site.has_permission(self.make_request(user)))

    def test_ordinary_staff_without_admin_profile_is_denied(self):
        user = self.make_user("site_ordinary_staff")

        self.assertFalse(admin.site.has_permission(self.make_request(user)))

    def test_valid_admin_profile_does_not_override_non_staff_status(self):
        user = self.make_user(
            "site_non_staff_admin",
            is_staff=False,
        )
        AdminProfile.objects.create(
            user=user,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=True,
        )

        self.assertFalse(admin.site.has_permission(self.make_request(user)))

    def test_active_admin_can_open_admin_dashboard_route(self):
        user = self.make_user("site_dashboard_admin")
        AdminProfile.objects.create(
            user=user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=True,
        )

        self.client.force_login(user)
        response = self.client.get("/admin/")

        self.assertEqual(response.status_code, 200)

    def test_revoked_admin_is_redirected_from_admin_dashboard_route(self):
        user = self.make_user("site_revoked_dashboard_admin")
        AdminProfile.objects.create(
            user=user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=False,
        )

        self.client.force_login(user)
        response = self.client.get("/admin/")

        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response.url)
