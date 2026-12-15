from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connections
from django.test import TestCase

from users.models import AdminProfile


class BootstrapSuperAdminCommandTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        settings = connections["default"].settings_dict

        self.database_identity = (
            f"{settings['ENGINE']}|"
            f"{settings.get('HOST') or '(local/default)'}|"
            f"{settings.get('PORT') or '(default)'}|"
            f"{settings['NAME']}"
        )

        self.password = "StrongTestPassword!987"

    def run_bootstrap(self, inputs, passwords=None):
        output = StringIO()

        with patch("builtins.input", side_effect=inputs):
            with patch(
                "users.management.commands.bootstrap_super_admin.getpass",
                side_effect=passwords or [],
            ):
                call_command(
                    "bootstrap_super_admin",
                    stdout=output,
                )

        return output.getvalue()

    def initial_inputs(self, username="bootstrap_admin"):
        return [
            self.database_identity,
            username,
            f"{username}@example.com",
            "Test",
            "Administrator",
        ]

    def test_creates_first_super_admin_successfully(self):
        output = self.run_bootstrap(
            self.initial_inputs(),
            passwords=[self.password, self.password],
        )

        user = self.User.objects.get(username="bootstrap_admin")
        profile = AdminProfile.objects.get(user=user)

        self.assertTrue(user.is_active)
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.check_password(self.password))

        self.assertEqual(profile.role, AdminProfile.SUPER_ADMIN)
        self.assertTrue(profile.is_active)
        self.assertIsNone(profile.created_by)

        self.assertIn("Super Admin created successfully", output)
        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN
            ).count(),
            1,
        )

    def test_refuses_when_active_super_admin_exists(self):
        existing_user = self.User.objects.create_user(
            username="existing_active_admin",
            password=self.password,
            is_staff=True,
        )
        AdminProfile.objects.create(
            user=existing_user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=True,
        )

        with self.assertRaisesMessage(
            CommandError,
            "A Super Admin profile already exists",
        ):
            self.run_bootstrap([self.database_identity])

        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN
            ).count(),
            1,
        )

    def test_refuses_when_inactive_super_admin_exists(self):
        existing_user = self.User.objects.create_user(
            username="existing_inactive_admin",
            password=self.password,
            is_staff=True,
        )
        AdminProfile.objects.create(
            user=existing_user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=False,
        )

        with self.assertRaisesMessage(
            CommandError,
            "A Super Admin profile already exists",
        ):
            self.run_bootstrap([self.database_identity])

        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN
            ).count(),
            1,
        )

    def test_rejects_weak_password_without_creating_user(self):
        with self.assertRaisesMessage(
            CommandError,
            "Password does not meet the configured policy",
        ):
            self.run_bootstrap(
                self.initial_inputs("weak_password_admin"),
                passwords=["password", "password"],
            )

        self.assertFalse(
            self.User.objects.filter(
                username="weak_password_admin"
            ).exists()
        )
        self.assertFalse(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN
            ).exists()
        )

    def test_rejects_duplicate_username(self):
        self.User.objects.create_user(
            username="duplicate_admin",
            email="original@example.com",
            password=self.password,
        )

        inputs = [
            self.database_identity,
            "DUPLICATE_ADMIN",
            "another@example.com",
            "",
            "",
        ]

        with self.assertRaisesMessage(
            CommandError,
            "username already exists",
        ):
            self.run_bootstrap(inputs)

        self.assertEqual(
            self.User.objects.filter(
                username__iexact="duplicate_admin"
            ).count(),
            1,
        )

    def test_rejects_duplicate_email(self):
        self.User.objects.create_user(
            username="original_email_user",
            email="taken@example.com",
            password=self.password,
        )

        inputs = [
            self.database_identity,
            "new_email_admin",
            "TAKEN@example.com",
            "",
            "",
        ]

        with self.assertRaisesMessage(
            CommandError,
            "email already exists",
        ):
            self.run_bootstrap(inputs)

        self.assertFalse(
            self.User.objects.filter(
                username="new_email_admin"
            ).exists()
        )

    def test_rolls_back_user_if_profile_creation_fails(self):
        with patch.object(
            AdminProfile,
            "save",
            side_effect=IntegrityError("Simulated profile creation failure"),
        ):
            with self.assertRaisesMessage(
                CommandError,
                "Database integrity protection prevented creation",
            ):
                self.run_bootstrap(
                    self.initial_inputs("rollback_admin"),
                    passwords=[self.password, self.password],
                )

        self.assertFalse(
            self.User.objects.filter(
                username="rollback_admin"
            ).exists()
        )
        self.assertFalse(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN
            ).exists()
        )

    def test_refuses_incorrect_database_confirmation(self):
        with self.assertRaisesMessage(
            CommandError,
            "Database confirmation did not match",
        ):
            self.run_bootstrap(["wrong-database-target"])

        self.assertFalse(
            self.User.objects.filter(
                username="bootstrap_admin"
            ).exists()
        )
        self.assertFalse(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN
            ).exists()
        )
