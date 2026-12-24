from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import IntegrityError, connections, transaction

from users.models import AdminProfile


class Command(BaseCommand):
    help = (
        "Interactively create the first BluuBase Super Admin. "
        "Refuses to run if any Super Admin profile already exists."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--database",
            default="default",
            help="Database alias to use (default: default).",
        )

    def handle(self, *args, **options):
        database = options["database"]

        if database not in connections:
            raise CommandError(f"Unknown database alias: {database}")

        connection = connections[database]
        settings = connection.settings_dict

        database_name = str(settings["NAME"])
        engine = settings["ENGINE"]
        host = settings.get("HOST") or "(local/default)"
        port = settings.get("PORT") or "(default)"

        database_identity = (
            f"{engine}|{host}|{port}|{database_name}"
        )

        self.stdout.write("")
        self.stdout.write(
            self.style.WARNING("SUPER ADMIN INITIAL PROVISIONING")
        )
        self.stdout.write(f"Database target: {database_identity}")

        confirmation = input(
            "\nType the complete database target exactly to continue: "
        ).strip()

        if confirmation != database_identity:
            raise CommandError(
                "Database confirmation did not match. Nothing was created."
            )

        User = get_user_model()

        if User._meta.label_lower != "auth.user":
            raise CommandError(
                "This command currently supports Django's default "
                "auth.User model only."
            )

        profiles = AdminProfile.objects.using(database)

        if profiles.filter(role=AdminProfile.SUPER_ADMIN).exists():
            raise CommandError(
                "A Super Admin profile already exists in this database. "
                "This command is for first-time provisioning only. "
                "No changes were made."
            )

        username = input("Super Admin username: ").strip()
        email = input("Super Admin email: ").strip()
        first_name = input("First name (optional): ").strip()
        last_name = input("Last name (optional): ").strip()

        if not username:
            raise CommandError("Username cannot be empty.")

        if not email:
            raise CommandError("Email cannot be empty.")

        try:
            User._meta.get_field("username").clean(username, None)
            validate_email(email)
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages))

        email = User.objects.normalize_email(email)
        users = User.objects.using(database)

        if users.filter(username__iexact=username).exists():
            raise CommandError(
                "A user with that username already exists. Nothing was created."
            )

        if users.filter(email__iexact=email).exists():
            raise CommandError(
                "A user with that email already exists. Nothing was created."
            )

        password = getpass("Password (input hidden): ")
        password_confirmation = getpass(
            "Confirm password (input hidden): "
        )

        if not password:
            raise CommandError("Password cannot be empty.")

        if password != password_confirmation:
            raise CommandError(
                "Passwords do not match. Nothing was created."
            )

        user_for_validation = User(
            username=username,
            email=email,
            first_name=first_name,
            last_name=last_name,
            is_active=True,
            is_staff=True,
            is_superuser=False,
        )

        try:
            validate_password(password, user=user_for_validation)
        except ValidationError as exc:
            raise CommandError(
                "Password does not meet the configured policy:\n- "
                + "\n- ".join(exc.messages)
            )

        try:
            with transaction.atomic(using=database):
                # Recheck immediately before creation.
                if profiles.filter(
                    role=AdminProfile.SUPER_ADMIN
                ).exists():
                    raise CommandError(
                        "A Super Admin profile now exists. "
                        "Nothing was created."
                    )

                if users.filter(username__iexact=username).exists():
                    raise CommandError(
                        "That username is already in use. Nothing was created."
                    )

                if users.filter(email__iexact=email).exists():
                    raise CommandError(
                        "That email is already in use. Nothing was created."
                    )

                user = User.objects.db_manager(database).create_user(
                    username=username,
                    email=email,
                    password=password,
                    first_name=first_name,
                    last_name=last_name,
                    is_active=True,
                    is_staff=True,
                    is_superuser=False,
                )

                AdminProfile.objects.using(database).create(
                    user=user,
                    role=AdminProfile.SUPER_ADMIN,
                    is_active=True,
                    created_by=None,
                )

        except IntegrityError as exc:
            raise CommandError(
                "Database integrity protection prevented creation. "
                "The transaction was rolled back. Check for a conflicting "
                "user or Super Admin profile."
            ) from exc

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS("Super Admin created successfully.")
        )
        self.stdout.write(f"Username: {user.username}")
        self.stdout.write(f"Email: {user.email}")
        self.stdout.write("Role: super_admin")
        self.stdout.write("Active: yes")
        self.stdout.write("Django staff: yes")
        self.stdout.write("Django superuser: no")
