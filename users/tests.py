from io import BytesIO

import av
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import datetime, timezone

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import (
    IntegrityError,
    transaction,
    connection,
    close_old_connections,
)
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings
from PIL import Image
from unittest.mock import patch
from rest_framework import status
from rest_framework.test import APIClient, APITestCase
from rest_framework.authtoken.models import Token

from .models import (
    BusinessProfile,
    Category,
    Conversation,
    ConversationPair,
    Product,
    School,
    Report,
)
from django.db.models import ProtectedError
from .models import UserProfile
from .models import ListingImage, Message, Notification, AdminProfile, AdminSchoolAssignment, BusinessSuspension, AccountRecoveryCode
from .serializers import MessageSerializer

class ConversationDuplicateAPITest(APITestCase):

    def setUp(self):
        self.first_user = User.objects.create_user(
            username="conversation_first",
            password="password123",
        )
        self.second_user = User.objects.create_user(
            username="conversation_second",
            password="password123",
        )
        self.conversations_url = "/api/conversations/"

    def test_repeated_requests_in_either_user_order_reuse_conversation(self):
        self.client.force_authenticate(user=self.first_user)
        first_response = self.client.post(
            self.conversations_url,
            {"participants": [self.second_user.id]},
            format="json",
        )

        self.client.force_authenticate(user=self.second_user)
        reversed_response = self.client.post(
            self.conversations_url,
            {"participants": [self.first_user.id]},
            format="json",
        )
        repeated_response = self.client.post(
            self.conversations_url,
            {"participants": [self.first_user.id]},
            format="json",
        )

        self.assertEqual(first_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(reversed_response.status_code, status.HTTP_200_OK)
        self.assertEqual(repeated_response.status_code, status.HTTP_200_OK)
        self.assertEqual(first_response.data["id"], reversed_response.data["id"])
        self.assertEqual(first_response.data["id"], repeated_response.data["id"])
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(ConversationPair.objects.count(), 1)

    def test_database_rejects_duplicate_user_pair(self):
        conversation = Conversation.objects.create()
        conversation.participants.add(self.first_user, self.second_user)
        ConversationPair.objects.create(
            user_low_id=min(self.first_user.id, self.second_user.id),
            user_high_id=max(self.first_user.id, self.second_user.id),
            conversation=conversation,
        )

        duplicate_conversation = Conversation.objects.create()
        duplicate_conversation.participants.add(
            self.first_user,
            self.second_user,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ConversationPair.objects.create(
                    user_low_id=min(self.first_user.id, self.second_user.id),
                    user_high_id=max(self.first_user.id, self.second_user.id),
                    conversation=duplicate_conversation,
                )

    def test_unique_constraint_race_reuses_winning_conversation(self):
        winning_conversation = Conversation.objects.create()
        winning_conversation.participants.add(
            self.first_user,
            self.second_user,
        )
        ConversationPair.objects.create(
            user_low_id=min(self.first_user.id, self.second_user.id),
            user_high_id=max(self.first_user.id, self.second_user.id),
            conversation=winning_conversation,
        )

        original_filter = ConversationPair.objects.filter
        filter_calls = 0

        def miss_first_lookup(*args, **kwargs):
            nonlocal filter_calls
            filter_calls += 1
            if filter_calls == 1:
                return ConversationPair.objects.none()
            return original_filter(*args, **kwargs)

        self.client.force_authenticate(user=self.first_user)
        with patch.object(
            ConversationPair.objects,
            "filter",
            side_effect=miss_first_lookup,
        ):
            response = self.client.post(
                self.conversations_url,
                {"participants": [self.second_user.id]},
                format="json",
            )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], winning_conversation.id)
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(ConversationPair.objects.count(), 1)

class ProductAPITest(APITestCase):

    def setUp(self):
        # users
        self.user = User.objects.create_user(
            username="owner",
            password="password123"
        )

        self.other_user = User.objects.create_user(
            username="outsider",
            password="password123"
        )



        # category
        self.category = Category.objects.create(name="Electronics")

        #school

        self.school = School.objects.create(name="Test University")

        UserProfile.objects.create(user=self.user, school=self.school)
        UserProfile.objects.create(user=self.other_user, school=self.school)


        # business
        self.business = BusinessProfile.objects.create(
            user=self.user,
            name="Owner Business",
            category=self.category,
            school = self.school
        )

        # product
        self.product = Product.objects.create(
            name="Test Product",
            price=1000.00,
            is_private=False,
            business=self.business
        )

        self.products_url = "/api/products/"

        self.private_product = Product.objects.create(
            name="Private Product",
            business=self.business,
            price=100,
            is_private=True
            )

    # -------------------------
    # LIST PRODUCTS
    # -------------------------
    def test_list_products(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["results"]), 2)

    # -------------------------
    # CREATE PRODUCT (OWNER)
    # -------------------------
    def test_create_product(self):
        self.client.force_authenticate(user=self.user)

        image_buffer = BytesIO()
        Image.new("RGB", (1, 1), color="blue").save(image_buffer, format="PNG")

        data = {
            "name": "Phone",
            "description": "A test phone",
            "price": "500",
            "category": self.category.id,
            "images": [
                SimpleUploadedFile(
                    "phone.png",
                    image_buffer.getvalue(),
                    content_type="image/png",
                )
            ],
        }

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    self.products_url,
                    data,
                    format="multipart",
                )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Product.objects.count(), 3)
        self.assertEqual(len(response.data["images"]), 1)

    # -------------------------
    # CREATE PRODUCT (NO BUSINESS)
    # -------------------------

    def test_failed_second_image_creation_rolls_back_product_and_first_image_file(self):
        self.client.force_authenticate(user=self.user)

        image_buffer = BytesIO()
        Image.new("RGB", (1, 1), color="green").save(
            image_buffer,
            format="PNG",
        )
        image_data = image_buffer.getvalue()

        data = {
            "name": "Rollback Phone",
            "description": "A product that should not be created",
            "price": "500",
            "category": self.category.id,
            "images": [
                SimpleUploadedFile(
                    "rollback-first.png",
                    image_data,
                    content_type="image/png",
                ),
                SimpleUploadedFile(
                    "rollback-second.png",
                    image_data,
                    content_type="image/png",
                ),
            ],
        }

        original_create = ListingImage.objects.create
        create_count = {"value": 0}
        def create_listing_image(*args, **kwargs):
            create_count["value"] += 1

            if create_count["value"] == 2:
                raise RuntimeError(
                    "Simulated failure while creating the second image"
                )

            return original_create(*args, **kwargs)

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                storage = ListingImage._meta.get_field("image").storage

                with self.assertRaises(RuntimeError):
                    with transaction.atomic():
                        with patch.object(
                            ListingImage.objects,
                            "create",
                            side_effect=create_listing_image,
                        ):
                            self.client.post(
                                self.products_url,
                                data,
                                format="multipart",
                            )

                self.assertEqual(create_count["value"], 2)

                self.assertFalse(
                    Product.objects.filter(name="Rollback Phone").exists(),
                )

                self.assertFalse(
                    ListingImage.objects.filter(
                        product__name="Rollback Phone"
                    ).exists(),
                )

                self.assertFalse(
                    storage.exists("listing_images/rollback-first.png"),
                )

                self.assertFalse(
                    storage.exists("listing_images/rollback-second.png"),
                )

    def test_user_without_business_cannot_create(self):
        self.client.force_authenticate(user=self.other_user)

        data = {
            "name": "Tablet",
            "price": 300
        }

        response = self.client.post(self.products_url, data)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


    def test_other_user_cannot_update_product(self):
        self.client.force_authenticate(user=self.other_user)

        url = f"/api/products/{self.product.id}/"

        response = self.client.patch(url, {"name": "Hacked"})
        self.assertEqual(response.status_code, 403)




    def test_other_user_cannot_delete_product(self):
        self.client.force_authenticate(user=self.other_user)

        url = f"/api/products/{self.product.id}/"

        response = self.client.delete(url)
        self.assertEqual(response.status_code, 403)


    def test_other_user_can_view_product(self):
        self.client.force_authenticate(user=self.other_user)

        url = f"/api/products/{self.product.id}/"

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)


    def test_cannot_view_private_product_of_other_user(self):
        other_user = User.objects.create_user(
            username="other",
         password="password123"
    )

        other_business = BusinessProfile.objects.create(
            user=other_user,
            name="Other Biz",
            category=self.category,
            school=self.school
    )

        private_product = Product.objects.create(
            name="Secret Product",
            price=50000,
        business=other_business,
        is_private=True
    )

        self.client.force_authenticate(user=self.user)

        response = self.client.get(f"/api/products/{private_product.id}/")

        self.assertEqual(response.status_code, 404)



    def test_anonymous_cannot_see_private_product(self):
        private_product = Product.objects.create(
            name="Private",
            price=4000,
            business=self.business,
            is_private=True
    )

        response = self.client.get(f"/api/products/{private_product.id}/")

        self.assertEqual(response.status_code, 404)


    def test_owner_can_see_own_private_product(self):
        private_product = Product.objects.create(
            name="Mine",
            price=30000,
            business=self.business,
            is_private=True
    )

        self.client.force_authenticate(user=self.user)

        response = self.client.get(f"/api/products/{private_product.id}/")

        self.assertEqual(response.status_code, 200)

    def test_category_cannot_be_deleted_if_business_exists(self):
        with self.assertRaises(ProtectedError):
            self.category.delete()



    def test_private_product_not_in_list_for_other_user(self):
        other_user = User.objects.create_user(
            username="other",
            password="password123"
        )
        self.client.force_authenticate(user=other_user)
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.private_product.name)


class ReportDuplicateAPITest(APITestCase):

    def setUp(self):
        self.reporter = User.objects.create_user(
            username="reporter",
            password="password123",
        )

        self.other_reporter = User.objects.create_user(
            username="other_reporter",
            password="password123",
        )

        self.category = Category.objects.create(
            name="Report Test Category",
        )

        self.school = School.objects.create(
            name="Report Test University",
        )

        self.business = BusinessProfile.objects.create(
            user=User.objects.create_user(
                username="report_business_owner",
                password="password123",
            ),
            name="Report Test Business",
            category=self.category,
            school=self.school,
        )

        self.product = Product.objects.create(
            name="Report Test Product",
            price=1000,
            business=self.business,
        )

        self.reports_url = "/api/reports/"

    def submit_product_report(self, user):
        self.client.force_authenticate(user=user)

        return self.client.post(
            self.reports_url,
            {
                "report_type": Report.PRODUCT,
                "product": self.product.id,
                "reason": "This product appears to be misleading.",
            },
            format="json",
        )

    def submit_business_report(self, user):
        self.client.force_authenticate(user=user)

        return self.client.post(
            self.reports_url,
            {
                "report_type": Report.BUSINESS,
                "business": self.business.id,
                "reason": "This business appears to be fraudulent.",
            },
            format="json",
        )

    def test_user_cannot_submit_duplicate_pending_product_report(self):
        first_response = self.submit_product_report(self.reporter)

        self.assertEqual(
            first_response.status_code,
            status.HTTP_201_CREATED,
        )

        second_response = self.submit_product_report(self.reporter)

        self.assertEqual(
            second_response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertEqual(
            Report.objects.filter(
                reporter=self.reporter,
                product=self.product,
                review_status=Report.PENDING,
            ).count(),
            1,
        )

    def test_user_cannot_submit_duplicate_pending_business_report(self):
        first_response = self.submit_business_report(self.reporter)

        self.assertEqual(
            first_response.status_code,
            status.HTTP_201_CREATED,
        )

        second_response = self.submit_business_report(self.reporter)

        self.assertEqual(
            second_response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertEqual(
            Report.objects.filter(
                reporter=self.reporter,
                business=self.business,
                review_status=Report.PENDING,
            ).count(),
            1,
        )

    def test_different_users_can_report_same_product(self):
        first_response = self.submit_product_report(self.reporter)
        second_response = self.submit_product_report(self.other_reporter)

        self.assertEqual(
            first_response.status_code,
            status.HTTP_201_CREATED,
        )

        self.assertEqual(
            second_response.status_code,
            status.HTTP_201_CREATED,
        )

        self.assertEqual(
            Report.objects.filter(
                product=self.product,
                review_status=Report.PENDING,
            ).count(),
            2,
        )

    def test_user_can_report_product_again_after_previous_report_is_resolved(self):
        first_response = self.submit_product_report(self.reporter)

        self.assertEqual(
            first_response.status_code,
            status.HTTP_201_CREATED,
        )

        Report.objects.filter(
            reporter=self.reporter,
            product=self.product,
        ).update(
            review_status=Report.REVIEWED,
        )

        second_response = self.submit_product_report(self.reporter)

        self.assertEqual(
            second_response.status_code,
            status.HTTP_201_CREATED,
        )

        self.assertEqual(
            Report.objects.filter(
                reporter=self.reporter,
                product=self.product,
            ).count(),
            2,
        )

        self.assertEqual(
            Report.objects.filter(
                reporter=self.reporter,
                product=self.product,
                review_status=Report.PENDING,
            ).count(),
            1,
        )

    def test_database_rejects_duplicate_pending_product_report(self):
        Report.objects.create(
            reporter=self.reporter,
            report_type=Report.PRODUCT,
            product=self.product,
            reason="First report.",
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Report.objects.create(
                    reporter=self.reporter,
                    report_type=Report.PRODUCT,
                    product=self.product,
                    reason="Duplicate report.",
                )

    def test_database_rejects_duplicate_pending_business_report(self):
        Report.objects.create(
            reporter=self.reporter,
            report_type=Report.BUSINESS,
            business=self.business,
            reason="First report.",
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Report.objects.create(
                    reporter=self.reporter,
                    report_type=Report.BUSINESS,
                    business=self.business,
                    reason="Duplicate report.",
                )

    def test_database_rejects_invalid_report_type(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Report.objects.create(
                    reporter=self.reporter,
                    report_type="invalid",
                    product=self.product,
                    reason="Invalid report type.",
                )

    def test_database_rejects_invalid_report_target_combinations(self):
        invalid_reports = [
            {"report_type": Report.PRODUCT, "business": self.business},
            {"report_type": Report.BUSINESS, "product": self.product},
            {"report_type": Report.PRODUCT},
            {"report_type": Report.BUSINESS},
        ]

        for index, report_data in enumerate(invalid_reports):
            with self.subTest(index=index):
                reporter = User.objects.create_user(
                    username=f"invalid_target_reporter_{index}",
                    password="password123",
                )

                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        Report.objects.create(
                            reporter=reporter,
                            reason="Invalid report target.",
                            **report_data,
                        )

    def test_database_rejects_invalid_review_status(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Report.objects.create(
                    reporter=self.reporter,
                    report_type=Report.PRODUCT,
                    product=self.product,
                    reason="Invalid review status.",
                    review_status="invalid",
                )

    def test_database_rejects_invalid_priority(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Report.objects.create(
                    reporter=self.reporter,
                    report_type=Report.PRODUCT,
                    product=self.product,
                    reason="Invalid priority.",
                    priority="urgent",
                )
class ReportAdminAccessAPITest(APITestCase):

    def setUp(self):
        self.category = Category.objects.create(
            name="Admin Access Test Category",
        )

        self.school_a = School.objects.create(
            name="Admin Access University A",
        )

        self.school_b = School.objects.create(
            name="Admin Access University B",
        )

        self.student = User.objects.create_user(
            username="access_student",
            password="password123",
        )

        self.business_a = BusinessProfile.objects.create(
            user=User.objects.create_user(
                username="access_owner_a",
                password="password123",
            ),
            name="Business A",
            category=self.category,
            school=self.school_a,
        )

        self.business_b = BusinessProfile.objects.create(
            user=User.objects.create_user(
                username="access_owner_b",
                password="password123",
            ),
            name="Business B",
            category=self.category,
            school=self.school_b,
        )

        self.product_a = Product.objects.create(
            name="Product A",
            price=1000,
            business=self.business_a,
        )

        self.product_b = Product.objects.create(
            name="Product B",
            price=2000,
            business=self.business_b,
        )

        self.report_a = Report.objects.create(
            reporter=self.student,
            report_type=Report.PRODUCT,
            product=self.product_a,
            reason="Report for school A.",
        )

        self.report_b = Report.objects.create(
            reporter=self.student,
            report_type=Report.PRODUCT,
            product=self.product_b,
            reason="Report for school B.",
        )

        self.reports_url = "/api/reports/"

    def create_admin(self, username, role, is_active=True):
        user = User.objects.create_user(
            username=username,
            password="password123",
            is_staff=True,
        )

        profile = AdminProfile.objects.create(
            user=user,
            role=role,
            is_active=is_active,
        )

        return user, profile

    def test_student_can_submit_report_but_cannot_list_reports(self):
        self.client.force_authenticate(user=self.student)

        list_response = self.client.get(self.reports_url)

        self.assertEqual(
            list_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        another_student = User.objects.create_user(
            username="another_access_student",
            password="password123",
        )

        self.client.force_authenticate(user=another_student)

        create_response = self.client.post(
            self.reports_url,
            {
                "report_type": Report.PRODUCT,
                "product": self.product_a.id,
                "reason": "This listing needs investigation.",
            },
            format="json",
        )

        self.assertEqual(
            create_response.status_code,
            status.HTTP_201_CREATED,
        )

    def test_staff_user_without_admin_profile_cannot_list_reports(self):
        staff_user = User.objects.create_user(
            username="ordinary_staff",
            password="password123",
            is_staff=True,
        )

        self.client.force_authenticate(user=staff_user)

        response = self.client.get(self.reports_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_inactive_admin_cannot_list_reports(self):
        inactive_admin, _ = self.create_admin(
            "inactive_school_admin",
            AdminProfile.SCHOOL_ADMIN,
            is_active=False,
        )

        self.client.force_authenticate(user=inactive_admin)

        response = self.client.get(self.reports_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_school_admin_can_only_see_assigned_school_reports(self):
        school_admin, profile = self.create_admin(
            "school_a_admin",
            AdminProfile.SCHOOL_ADMIN,
        )

        AdminSchoolAssignment.objects.create(
            admin_profile=profile,
            school=self.school_a,
        )

        self.client.force_authenticate(user=school_admin)

        response = self.client.get(self.reports_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        returned_ids = {
            report["id"]
            for report in response.data
        }

        self.assertIn(self.report_a.id, returned_ids)
        self.assertNotIn(self.report_b.id, returned_ids)

    def test_school_admin_cannot_retrieve_or_review_another_school_report(self):
        school_admin, profile = self.create_admin(
            "restricted_school_admin",
            AdminProfile.SCHOOL_ADMIN,
        )

        AdminSchoolAssignment.objects.create(
            admin_profile=profile,
            school=self.school_a,
        )

        self.client.force_authenticate(user=school_admin)

        detail_url = f"{self.reports_url}{self.report_b.id}/"

        retrieve_response = self.client.get(detail_url)

        self.assertEqual(
            retrieve_response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

        review_response = self.client.post(
            f"{detail_url}review/",
            {"outcome": Report.REVIEWED},
            format="json",
        )

        self.assertEqual(
            review_response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

        self.report_b.refresh_from_db()

        self.assertEqual(
            self.report_b.review_status,
            Report.PENDING,
        )

    def test_school_admin_can_review_assigned_school_report(self):
        school_admin, profile = self.create_admin(
            "review_school_admin",
            AdminProfile.SCHOOL_ADMIN,
        )

        AdminSchoolAssignment.objects.create(
            admin_profile=profile,
            school=self.school_a,
        )

        self.client.force_authenticate(user=school_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/review/",
            {"outcome": Report.REVIEWED},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.report_a.refresh_from_db()

        self.assertEqual(
            self.report_a.review_status,
            Report.REVIEWED,
        )

        self.assertEqual(
            self.report_a.reviewed_by,
            school_admin,
        )



    @patch("users.views.create_notification", side_effect=RuntimeError("Notification failure"))
    def test_dismissing_report_commits_when_inbox_notifications_fail(self, mock_notification):
        super_admin, _ = self.create_admin(
            "dismissal_inbox_failure_admin",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/review/",
            {"outcome": Report.DISMISSED},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )

        self.report_a.refresh_from_db()
        self.assertEqual(self.report_a.review_status, Report.DISMISSED)
        self.assertEqual(self.report_a.reviewed_by, super_admin)

        self.assertFalse(response.data["reporter_notified"])
        self.assertFalse(response.data["owner_notified"])

        self.assertEqual(Message.objects.count(), 0)
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(Conversation.objects.count(), 0)
        self.assertEqual(ConversationPair.objects.count(), 0)
        self.assertGreaterEqual(mock_notification.call_count, 1)

    def test_dismissing_product_report_notifies_reporter_and_owner_without_disclosing_identity(self):
        super_admin, _ = self.create_admin(
            "dismissal_super_admin",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/review/",
            {"outcome": Report.DISMISSED},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["reporter_notified"])
        self.assertTrue(response.data["owner_notified"])

        reporter_message = Message.objects.get(
            sender=super_admin,
            conversation__participants=self.student,
        )
        owner_message = Message.objects.get(
            sender=super_admin,
            conversation__participants=self.business_a.user,
        )

        self.assertIn("Thank you for reporting", reporter_message.text)
        self.assertIn("Product A", reporter_message.text)

        self.assertIn("identity is not shared", owner_message.text)
        self.assertNotIn(
            self.student.username,
            owner_message.text,
        )

        self.report_a.refresh_from_db()
        self.assertEqual(self.report_a.review_status, Report.DISMISSED)
        self.assertEqual(self.report_a.reviewed_by, super_admin)

    def test_dismissing_report_when_reporter_owns_business_sends_only_one_message(self):
        super_admin, _ = self.create_admin(
            "owner_reporter_super_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.report_a.reporter = self.business_a.user
        self.report_a.save(update_fields=["reporter"])

        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/review/",
            {"outcome": Report.DISMISSED},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["reporter_notified"])
        self.assertTrue(response.data["owner_notified"])

        messages = Message.objects.filter(
            sender=super_admin,
            conversation__participants=self.business_a.user,
        )

        self.assertEqual(messages.count(), 1)
        self.assertIn(
            "Thank you for reporting",
            messages.get().text,
        )

    def test_report_cannot_be_reviewed_twice_or_send_duplicate_notifications(self):
        super_admin, _ = self.create_admin(
            "duplicate_review_super_admin",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        review_url = f"{self.reports_url}{self.report_a.id}/review/"

        first_response = self.client.post(
            review_url,
            {"outcome": Report.DISMISSED},
            format="json",
        )

        self.assertEqual(
            first_response.status_code,
            status.HTTP_200_OK,
            first_response.data,
        )

        self.report_a.refresh_from_db()
        original_reviewed_at = self.report_a.reviewed_at
        original_reviewed_by = self.report_a.reviewed_by
        original_message_count = Message.objects.count()

        second_response = self.client.post(
            review_url,
            {"outcome": Report.REVIEWED},
            format="json",
        )

        self.assertEqual(
            second_response.status_code,
            status.HTTP_400_BAD_REQUEST,
            second_response.data,
        )

        self.report_a.refresh_from_db()

        self.assertEqual(
            self.report_a.review_status,
            Report.DISMISSED,
        )
        self.assertEqual(
            self.report_a.reviewed_at,
            original_reviewed_at,
        )
        self.assertEqual(
            self.report_a.reviewed_by,
            original_reviewed_by,
        )
        self.assertEqual(
            Message.objects.count(),
            original_message_count,
        )

    def test_dismissing_business_report_without_product_notifies_reporter_and_owner(self):
        business_report = Report.objects.create(
            reporter=self.student,
            report_type=Report.BUSINESS,
            business=self.business_a,
            reason="Test business report.",
        )

        super_admin, _ = self.create_admin(
            "business_dismissal_super_admin",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.reports_url}{business_report.id}/review/",
            {"outcome": Report.DISMISSED},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["reporter_notified"])
        self.assertTrue(response.data["owner_notified"])

        reporter_message = Message.objects.get(
            sender=super_admin,
            conversation__participants=self.student,
        )
        owner_message = Message.objects.get(
            sender=super_admin,
            conversation__participants=self.business_a.user,
        )

        self.assertIn("Business A", reporter_message.text)
        self.assertIn("identity is not shared", owner_message.text)
        self.assertIsNone(business_report.product)


    def test_super_admin_can_see_reports_from_all_schools(self):
        super_admin, _ = self.create_admin(
            "global_super_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        response = self.client.get(self.reports_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        returned_ids = {
            report["id"]
            for report in response.data
        }

        self.assertIn(self.report_a.id, returned_ids)
        self.assertIn(self.report_b.id, returned_ids)


    def test_student_cannot_change_report_priority_or_submit_critical_priority(self):
        self.client.force_authenticate(user=self.student)

        priority_response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/set-priority/",
            {"priority": Report.PRIORITY_CRITICAL},
            format="json",
        )

        self.assertEqual(
            priority_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        another_student = User.objects.create_user(
            username="priority_input_student",
            password="password123",
        )
        self.client.force_authenticate(user=another_student)

        create_response = self.client.post(
            self.reports_url,
            {
                "report_type": Report.PRODUCT,
                "product": self.product_b.id,
                "reason": "Testing client-supplied priority.",
                "priority": Report.PRIORITY_CRITICAL,
            },
            format="json",
        )

        self.assertEqual(
            create_response.status_code,
            status.HTTP_201_CREATED,
        )
        self.assertEqual(
            create_response.data["priority"],
            Report.PRIORITY_NORMAL,
        )

        created_report = Report.objects.get(
            reporter=another_student,
            product=self.product_b,
        )
        self.assertEqual(
            created_report.priority,
            Report.PRIORITY_NORMAL,
        )
        self.assertIsNone(created_report.priority_changed_at)
        self.assertIsNone(created_report.priority_changed_by)

        self.report_a.refresh_from_db()
        self.assertEqual(self.report_a.priority, Report.PRIORITY_NORMAL)

    def test_school_admin_can_change_priority_and_audit_fields_are_recorded(self):
        school_admin, profile = self.create_admin(
            "priority_school_admin",
            AdminProfile.SCHOOL_ADMIN,
        )
        AdminSchoolAssignment.objects.create(
            admin_profile=profile,
            school=self.school_a,
        )

        self.client.force_authenticate(user=school_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/set-priority/",
            {"priority": Report.PRIORITY_CRITICAL},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            response.data["priority"],
            Report.PRIORITY_CRITICAL,
        )
        self.assertEqual(
            response.data["priority_changed_by"],
            str(school_admin),
        )
        self.assertIsNotNone(response.data["priority_changed_at"])

        self.report_a.refresh_from_db()
        self.assertEqual(
            self.report_a.priority,
            Report.PRIORITY_CRITICAL,
        )
        self.assertEqual(
            self.report_a.priority_changed_by,
            school_admin,
        )
        self.assertIsNotNone(self.report_a.priority_changed_at)
        self.assertEqual(
            self.report_a.review_status,
            Report.PENDING,
        )

    def test_school_admin_cannot_change_priority_for_another_school(self):
        school_admin, profile = self.create_admin(
            "priority_restricted_admin",
            AdminProfile.SCHOOL_ADMIN,
        )
        AdminSchoolAssignment.objects.create(
            admin_profile=profile,
            school=self.school_a,
        )

        self.client.force_authenticate(user=school_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_b.id}/set-priority/",
            {"priority": Report.PRIORITY_CRITICAL},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

        self.report_b.refresh_from_db()
        self.assertEqual(
            self.report_b.priority,
            Report.PRIORITY_NORMAL,
        )
        self.assertIsNone(self.report_b.priority_changed_at)
        self.assertIsNone(self.report_b.priority_changed_by)

    def test_super_admin_can_change_priority_across_schools(self):
        super_admin, _ = self.create_admin(
            "priority_global_super_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_b.id}/set-priority/",
            {"priority": Report.PRIORITY_CRITICAL},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            response.data["priority"],
            Report.PRIORITY_CRITICAL,
        )

        self.report_b.refresh_from_db()
        self.assertEqual(
            self.report_b.priority_changed_by,
            super_admin,
        )
        self.assertIsNotNone(self.report_b.priority_changed_at)

    def test_invalid_report_priority_is_rejected_without_changing_report(self):
        super_admin, _ = self.create_admin(
            "priority_validation_admin",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        for invalid_priority in ("urgent", "", None):
            with self.subTest(priority=invalid_priority):
                response = self.client.post(
                    f"{self.reports_url}{self.report_a.id}/set-priority/",
                    {"priority": invalid_priority},
                    format="json",
                )

                self.assertEqual(
                    response.status_code,
                    status.HTTP_400_BAD_REQUEST,
                )

        self.report_a.refresh_from_db()
        self.assertEqual(
            self.report_a.priority,
            Report.PRIORITY_NORMAL,
        )
        self.assertIsNone(self.report_a.priority_changed_at)
        self.assertIsNone(self.report_a.priority_changed_by)

    def test_setting_existing_priority_does_not_create_false_audit_entry(self):
        super_admin, _ = self.create_admin(
            "priority_noop_admin",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/set-priority/",
            {"priority": Report.PRIORITY_NORMAL},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.report_a.refresh_from_db()
        self.assertEqual(
            self.report_a.priority,
            Report.PRIORITY_NORMAL,
        )
        self.assertIsNone(self.report_a.priority_changed_at)
        self.assertIsNone(self.report_a.priority_changed_by)

    def test_business_report_notifies_only_super_admin_and_assigned_school_admins(self):
        super_admin, _ = self.create_admin(
            "report_alert_super_admin",
            AdminProfile.SUPER_ADMIN,
        )
        school_admin_a, profile_a = self.create_admin(
            "report_alert_school_a",
            AdminProfile.SCHOOL_ADMIN,
        )
        school_admin_b, profile_b = self.create_admin(
            "report_alert_school_b",
            AdminProfile.SCHOOL_ADMIN,
        )
        inactive_admin, inactive_profile = self.create_admin(
            "report_alert_inactive",
            AdminProfile.SCHOOL_ADMIN,
            is_active=False,
        )

        ordinary_staff = User.objects.create_user(
            username="report_alert_ordinary_staff",
            password="password123",
            is_staff=True,
        )

        AdminSchoolAssignment.objects.create(
            admin_profile=profile_a,
            school=self.school_a,
        )
        AdminSchoolAssignment.objects.create(
            admin_profile=profile_b,
            school=self.school_b,
        )
        AdminSchoolAssignment.objects.create(
            admin_profile=inactive_profile,
            school=self.school_a,
        )

        self.client.force_authenticate(user=self.student)

        response = self.client.post(
            self.reports_url,
            {
                "report_type": Report.BUSINESS,
                "business": self.business_a.id,
                "reason": "This business needs investigation.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

        report_notifications = Notification.objects.filter(
            notification_type=Notification.REPORT,
        )
        notified_user_ids = set(
            report_notifications.values_list("recipient_id", flat=True)
        )

        self.assertEqual(
            notified_user_ids,
            {super_admin.id, school_admin_a.id},
        )
        self.assertNotIn(school_admin_b.id, notified_user_ids)
        self.assertNotIn(inactive_admin.id, notified_user_ids)
        self.assertNotIn(ordinary_staff.id, notified_user_ids)
        self.assertEqual(report_notifications.count(), 2)

    def test_report_submission_sends_student_an_inbox_acknowledgement(self):
        super_admin, _ = self.create_admin(
            "report_ack_super_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=self.student)

        response = self.client.post(
            self.reports_url,
            {
                "report_type": Report.BUSINESS,
                "business": self.business_a.id,
                "reason": "Please investigate this business.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

        acknowledgement = Message.objects.get(
            sender=super_admin,
            conversation__participants=self.student,
        )

        self.assertIn("Thank you for reporting", acknowledgement.text)
        self.assertTrue(
            acknowledgement.conversation.participants.filter(
                id=super_admin.id,
            ).exists()
        )

        message_notification = Notification.objects.get(
            recipient=self.student,
            sender=super_admin,
            notification_type=Notification.MESSAGE,
            conversation=acknowledgement.conversation,
        )
        self.assertIsNotNone(message_notification)

class AdminAuthenticationAndPermissionsAPITest(APITestCase):

    def setUp(self):
        self.category_url = "/api/categories/"
        self.school_url = "/api/schools/"
        self.analytics_url = "/api/admin-analytics/"
        self.regular_login_url = "/api/auth/login/"
        self.admin_login_url = "/api/auth/admin-login/"
        self.session_url = "/api/auth/session/"

        self.school = School.objects.create(
            name="Admin Permissions Test University",
        )

        self.student = User.objects.create_user(
            username="permissions_student",
            password="password123",
        )

        self.school_admin = self.create_admin(
            "permissions_school_admin",
            AdminProfile.SCHOOL_ADMIN,
        )

        AdminSchoolAssignment.objects.create(
            admin_profile=self.school_admin.admin_profile,
            school=self.school,
        )

        self.super_admin = self.create_admin(
            "permissions_super_admin",
            AdminProfile.SUPER_ADMIN,
        )

    def create_admin(self, username, role, is_active=True):
        user = User.objects.create_user(
            username=username,
            password="password123",
            is_staff=True,
        )
        AdminProfile.objects.create(
            user=user,
            role=role,
            is_active=is_active,
        )
        return user

    def test_regular_login_accepts_normal_student(self):
        response = self.client.post(
            self.regular_login_url,
            {
                "username": self.student.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("token", response.data)
        self.assertFalse(response.data["is_admin"])

    def test_shared_login_accepts_active_super_admin_and_returns_role(self):
        response = self.client.post(
            self.regular_login_url,
            {
                "username": self.super_admin.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("token", response.data)
        self.assertTrue(response.data["is_admin"])
        self.assertEqual(response.data["role"], AdminProfile.SUPER_ADMIN)

    def test_shared_login_accepts_active_school_admin_and_returns_role(self):
        response = self.client.post(
            self.regular_login_url,
            {
                "username": self.school_admin.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_admin"])
        self.assertEqual(response.data["role"], AdminProfile.SCHOOL_ADMIN)

    def test_regular_login_rejects_inactive_admin_profile(self):
        inactive_admin = self.school_admin
        inactive_admin.admin_profile.is_active = False
        inactive_admin.admin_profile.save(update_fields=["is_active"])

        response = self.client.post(
            self.regular_login_url,
            {
                "username": inactive_admin.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("token", response.data)
        self.assertFalse(response.data["is_admin"])
        self.assertNotIn("role", response.data)

    def test_admin_login_accepts_active_super_admin_and_returns_role(self):
        response = self.client.post(
            self.admin_login_url,
            {
                "username": self.super_admin.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_admin"])
        self.assertEqual(
            response.data["role"],
            AdminProfile.SUPER_ADMIN,
        )

    def test_admin_login_accepts_active_school_admin(self):
        response = self.client.post(
            self.admin_login_url,
            {
                "username": self.school_admin.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data["role"],
            AdminProfile.SCHOOL_ADMIN,
        )

    def test_admin_login_rejects_normal_student(self):
        response = self.client.post(
            self.admin_login_url,
            {
                "username": self.student.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["is_admin"])
        self.assertIn("token", response.data)

    def test_admin_login_rejects_staff_without_admin_profile(self):
        staff_user = User.objects.create_user(
            username="permissions_plain_staff",
            password="password123",
            is_staff=True,
        )

        response = self.client.post(
            self.admin_login_url,
            {
                "username": staff_user.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["is_admin"])
        self.assertIn("token", response.data)

    def test_admin_login_rejects_inactive_admin_profile(self):
        inactive_admin = self.school_admin
        inactive_admin.admin_profile.is_active = False
        inactive_admin.admin_profile.save(update_fields=["is_active"])

        response = self.client.post(
            self.admin_login_url,
            {
                "username": inactive_admin.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("token", response.data)
        self.assertFalse(response.data["is_admin"])
        self.assertNotIn("role", response.data)

    def test_session_requires_authentication(self):
        response = self.client.get(self.session_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_session_identifies_normal_student(self):
        self.client.force_authenticate(user=self.student)

        response = self.client.get(self.session_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"is_admin": False})

    def test_session_identifies_super_admin_and_role(self):
        self.client.force_authenticate(user=self.super_admin)

        response = self.client.get(self.session_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_admin"])
        self.assertEqual(response.data["role"], AdminProfile.SUPER_ADMIN)

    def test_session_identifies_school_admin_and_role(self):
        self.client.force_authenticate(user=self.school_admin)

        response = self.client.get(self.session_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_admin"])
        self.assertEqual(response.data["role"], AdminProfile.SCHOOL_ADMIN)

    def test_session_rejects_inactive_admin_profile(self):
        inactive_admin = self.school_admin
        inactive_admin.admin_profile.is_active = False
        inactive_admin.admin_profile.save(update_fields=["is_active"])
        self.client.force_authenticate(user=inactive_admin)

        response = self.client.get(self.session_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"is_admin": False})

    def test_login_rejects_admin_profile_with_invalid_role(self):
        invalid_admin = self.create_admin(
            "permissions_invalid_login_role",
            AdminProfile.SCHOOL_ADMIN,
        )
        invalid_admin.admin_profile.role = "INVALID_ROLE"
        invalid_admin.admin_profile.save(update_fields=["role"])

        response = self.client.post(
            self.regular_login_url,
            {
                "username": invalid_admin.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("token", response.data)
        self.assertFalse(response.data["is_admin"])
        self.assertNotIn("role", response.data)

    def test_session_rejects_admin_profile_with_invalid_role(self):
        invalid_admin = self.create_admin(
            "permissions_invalid_session_role",
            AdminProfile.SCHOOL_ADMIN,
        )
        invalid_admin.admin_profile.role = "INVALID_ROLE"
        invalid_admin.admin_profile.save(update_fields=["role"])
        self.client.force_authenticate(user=invalid_admin)

        response = self.client.get(self.session_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"is_admin": False})

    def test_invalid_admin_role_cannot_access_super_admin_endpoint(self):
        invalid_admin = self.create_admin(
            "permissions_invalid_endpoint_role",
            AdminProfile.SCHOOL_ADMIN,
        )
        invalid_admin.admin_profile.role = "INVALID_ROLE"
        invalid_admin.admin_profile.save(update_fields=["role"])
        self.client.force_authenticate(user=invalid_admin)

        response = self.client.get(self.analytics_url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_existing_token_loses_admin_access_after_profile_deactivation(self):
        token = Token.objects.create(user=self.super_admin)
        authorization = f"Token {token.key}"

        initial_response = self.client.get(
            self.analytics_url,
            HTTP_AUTHORIZATION=authorization,
        )

        self.assertEqual(
            initial_response.status_code,
            status.HTTP_200_OK,
        )

        self.super_admin.admin_profile.is_active = False
        self.super_admin.admin_profile.save(update_fields=["is_active"])

        response = self.client.get(
            self.analytics_url,
            HTTP_AUTHORIZATION=authorization,
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )
    def test_existing_token_is_rejected_after_whole_user_account_suspension(self):
        token = Token.objects.create(user=self.school_admin)

        self.school_admin.admin_profile.is_active = False
        self.school_admin.admin_profile.save(update_fields=['is_active'])
        self.school_admin.is_active = False
        self.school_admin.save(update_fields=['is_active'])

        response = self.client.get(
            self.session_url,
            HTTP_AUTHORIZATION=f'Token {token.key}',
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_student_cannot_create_category(self):
        self.client.force_authenticate(user=self.student)

        response = self.client.post(
            self.category_url,
            {"name": "Student Created Category"},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_school_admin_cannot_create_category(self):
        self.client.force_authenticate(user=self.school_admin)

        response = self.client.post(
            self.category_url,
            {"name": "School Admin Created Category"},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_super_admin_can_create_category(self):
        self.client.force_authenticate(user=self.super_admin)

        response = self.client.post(
            self.category_url,
            {"name": "Super Admin Created Category"},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
        )
        self.assertTrue(
            Category.objects.filter(
                name="Super Admin Created Category",
            ).exists()
        )

    def test_school_admin_cannot_modify_school(self):
        self.client.force_authenticate(user=self.school_admin)

        response = self.client.patch(
            f"{self.school_url}{self.school.id}/",
            {"name": "Modified by School Admin"},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.school.refresh_from_db()
        self.assertEqual(
            self.school.name,
            "Admin Permissions Test University",
        )

    def test_super_admin_can_modify_school(self):
        self.client.force_authenticate(user=self.super_admin)

        response = self.client.patch(
            f"{self.school_url}{self.school.id}/",
            {"name": "Modified by Super Admin"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.school.refresh_from_db()
        self.assertEqual(
            self.school.name,
            "Modified by Super Admin",
        )

    def test_school_admin_cannot_access_global_analytics(self):
        self.client.force_authenticate(user=self.school_admin)

        response = self.client.get(self.analytics_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_staff_without_admin_profile_cannot_access_global_analytics(self):
        staff_user = User.objects.create_user(
            username="permissions_analytics_staff",
            password="password123",
            is_staff=True,
        )

        self.client.force_authenticate(user=staff_user)

        response = self.client.get(self.analytics_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_student_cannot_access_global_analytics(self):
        self.client.force_authenticate(user=self.student)

        response = self.client.get(self.analytics_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_super_admin_can_access_global_analytics(self):
        self.client.force_authenticate(user=self.super_admin)

        response = self.client.get(self.analytics_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("total_users", response.data)
        self.assertIn("total_business_profiles", response.data)
        self.assertIn("users_registered_daily", response.data)

class MarketplaceSchoolIsolationForStaffAPITest(APITestCase):

    def setUp(self):
        self.category = Category.objects.create(
            name="Marketplace Isolation Category",
        )

        self.school_a = School.objects.create(
            name="Marketplace Isolation University A",
        )
        self.school_b = School.objects.create(
            name="Marketplace Isolation University B",
        )

        self.staff_user = User.objects.create_user(
            username="marketplace_isolation_staff",
            password="password123",
            is_staff=True,
        )
        UserProfile.objects.create(
            user=self.staff_user,
            school=self.school_a,
        )

        self.superuser = User.objects.create_superuser(
            username="marketplace_isolation_superuser",
            email="marketplace_superuser@example.com",
            password="password123",
        )
        UserProfile.objects.create(
            user=self.superuser,
            school=self.school_a,
        )

        self.business_a = BusinessProfile.objects.create(
            user=User.objects.create_user(
                username="marketplace_isolation_owner_a",
                password="password123",
            ),
            name="Visible School A Business",
            category=self.category,
            school=self.school_a,
        )

        self.business_b = BusinessProfile.objects.create(
            user=User.objects.create_user(
                username="marketplace_isolation_owner_b",
                password="password123",
            ),
            name="Hidden School B Business",
            category=self.category,
            school=self.school_b,
        )

        self.product_a = Product.objects.create(
            name="Visible School A Product",
            price=1000,
            business=self.business_a,
            is_private=False,
        )

        self.product_b = Product.objects.create(
            name="Hidden School B Product",
            price=2000,
            business=self.business_b,
            is_private=False,
        )

        self.businesses_url = "/api/businessprofiles/"
        self.products_url = "/api/products/"

    def assert_marketplace_school_scope(self, user):
        self.client.force_authenticate(user=user)

        business_response = self.client.get(self.businesses_url)
        self.assertEqual(business_response.status_code, status.HTTP_200_OK)

        business_ids = {
            item["id"]
            for item in business_response.data["results"]
        }
        self.assertIn(self.business_a.id, business_ids)
        self.assertNotIn(self.business_b.id, business_ids)

        product_response = self.client.get(self.products_url)
        self.assertEqual(product_response.status_code, status.HTTP_200_OK)

        product_ids = {
            item["id"]
            for item in product_response.data["results"]
        }
        self.assertIn(self.product_a.id, product_ids)
        self.assertNotIn(self.product_b.id, product_ids)

        business_detail_response = self.client.get(
            f"{self.businesses_url}{self.business_b.id}/"
        )
        self.assertEqual(
            business_detail_response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

        product_detail_response = self.client.get(
            f"{self.products_url}{self.product_b.id}/"
        )
        self.assertEqual(
            product_detail_response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_staff_user_cannot_bypass_marketplace_school_isolation(self):
        self.assertTrue(self.staff_user.is_staff)
        self.assertFalse(self.staff_user.is_superuser)

        self.assert_marketplace_school_scope(self.staff_user)

    def test_django_superuser_cannot_bypass_marketplace_school_isolation(self):
        self.assertTrue(self.superuser.is_staff)
        self.assertTrue(self.superuser.is_superuser)

        self.assert_marketplace_school_scope(self.superuser)
from rest_framework.test import APITestCase
from rest_framework import status
from django.contrib.auth.models import User

from .models import AdminProfile, AdminSchoolAssignment, School


class AdminManagementAPITest(APITestCase):

    def setUp(self):
        self.url = "/api/admins/"

        self.school_a = School.objects.create(name="Admin Test School A")
        self.school_b = School.objects.create(name="Admin Test School B")

        self.super_user = User.objects.create_user(
            username="management_super",
            password="StrongTestPassword!987",
            is_staff=True,
        )
        self.super_profile = AdminProfile.objects.create(
            user=self.super_user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=True,
        )

        self.school_admin_user = User.objects.create_user(
            username="management_school_admin",
            password="StrongTestPassword!987",
            is_staff=True,
        )
        self.school_admin_profile = AdminProfile.objects.create(
            user=self.school_admin_user,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=True,
        )
        AdminSchoolAssignment.objects.create(
            admin_profile=self.school_admin_profile,
            school=self.school_a,
            assigned_by=self.super_user,
        )

        self.student = User.objects.create_user(
            username="management_student",
            password="StrongTestPassword!987",
        )

    def test_database_rejects_a_second_super_admin(self):
        second_user = User.objects.create_user(
            username="second_super_admin",
            password="StrongTestPassword!987",
            is_staff=True,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AdminProfile.objects.create(
                    user=second_user,
                    role=AdminProfile.SUPER_ADMIN,
                    is_active=True,
                )

        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN
            ).count(),
            1,
        )

    def test_inactive_super_admin_does_not_occupy_the_unique_slot(self):
        self.super_profile.is_active = False
        self.super_profile.save(update_fields=["is_active"])

        second_user = User.objects.create_user(
            username="replacement_super_admin",
            password="StrongTestPassword!987",
            is_staff=True,
        )

        replacement_profile = AdminProfile.objects.create(
            user=second_user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=True,
        )

        self.super_profile.refresh_from_db()

        self.assertFalse(self.super_profile.is_active)
        self.assertTrue(replacement_profile.is_active)
        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN,
                is_active=True,
            ).count(),
            1,
        )
        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN
            ).count(),
            2,
        )

    def test_database_allows_multiple_school_admins(self):
        second_user = User.objects.create_user(
            username="second_school_admin",
            password="StrongTestPassword!987",
            is_staff=True,
        )
        third_user = User.objects.create_user(
            username="third_school_admin",
            password="StrongTestPassword!987",
            is_staff=True,
        )

        second_profile = AdminProfile.objects.create(
            user=second_user,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=True,
        )
        third_profile = AdminProfile.objects.create(
            user=third_user,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=True,
        )

        self.assertNotEqual(second_profile.pk, third_profile.pk)
        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SCHOOL_ADMIN
            ).count(),
            3,
        )

    def authenticate_as(self, user):
        self.client.force_authenticate(user=user)

    def test_anonymous_user_cannot_list_admins(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_student_cannot_list_admins(self):
        self.authenticate_as(self.student)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_school_admin_cannot_list_admins(self):
        self.authenticate_as(self.school_admin_user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_super_admin_can_list_admins(self):
        self.authenticate_as(self.super_user)
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        admin_records = (
            response.data["results"]
            if isinstance(response.data, dict)
            else response.data
        )
        returned_ids = {item["id"] for item in admin_records}

        self.assertIn(self.super_profile.id, returned_ids)
        self.assertIn(self.school_admin_profile.id, returned_ids)

    def test_super_admin_can_create_school_admin(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            self.url,
            {
                "username": "new_school_admin",
                "email": "new_school_admin@example.com",
                "first_name": "New",
                "last_name": "Administrator",
                "password": "NewStrongPassword!987",
                "role": AdminProfile.SCHOOL_ADMIN,
                "is_active": True,
                "school_ids": [self.school_a.id, self.school_b.id],
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        new_user = User.objects.get(username="new_school_admin")
        new_profile = AdminProfile.objects.get(user=new_user)

        self.assertEqual(new_profile.role, AdminProfile.SCHOOL_ADMIN)
        self.assertTrue(new_user.is_staff)
        self.assertFalse(new_user.is_superuser)
        self.assertTrue(new_user.check_password("NewStrongPassword!987"))
        self.assertEqual(new_profile.created_by, self.super_user)
        self.assertSetEqual(
            set(new_profile.schools.values_list("id", flat=True)),
            {self.school_a.id, self.school_b.id},
        )

    def test_super_admin_cannot_create_another_super_admin(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            self.url,
            {
                "username": "second_super_admin",
                "password": "AnotherStrongPassword!987",
                "role": AdminProfile.SUPER_ADMIN,
                "is_active": True,
                "school_ids": [],
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(
            User.objects.filter(username="second_super_admin").exists()
        )
        self.assertEqual(
            AdminProfile.objects.filter(role=AdminProfile.SUPER_ADMIN).count(),
            1,
        )

    def test_school_admin_creation_requires_school_assignment(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            self.url,
            {
                "username": "school_admin_without_school",
                "password": "AnotherStrongPassword!987",
                "role": AdminProfile.SCHOOL_ADMIN,
                "school_ids": [],
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(
            User.objects.filter(username="school_admin_without_school").exists()
        )

    def test_super_admin_creation_rejects_school_assignments(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            self.url,
            {
                "username": "restricted_super_admin",
                "password": "AnotherStrongPassword!987",
                "role": AdminProfile.SUPER_ADMIN,
                "school_ids": [self.school_a.id],
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(
            User.objects.filter(username="restricted_super_admin").exists()
        )

    def test_creation_rejects_nonexistent_school(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            self.url,
            {
                "username": "invalid_school_admin",
                "password": "AnotherStrongPassword!987",
                "role": AdminProfile.SCHOOL_ADMIN,
                "school_ids": [999999],
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(
            User.objects.filter(username="invalid_school_admin").exists()
        )

    def test_school_admin_cannot_be_promoted_to_super_admin(self):
        self.authenticate_as(self.super_user)

        response = self.client.patch(
            f"{self.url}{self.school_admin_profile.id}/",
            {
                "role": AdminProfile.SUPER_ADMIN,
                "school_ids": [],
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.school_admin_profile.refresh_from_db()
        self.assertEqual(
            self.school_admin_profile.role,
            AdminProfile.SCHOOL_ADMIN,
        )
        self.assertEqual(
            self.school_admin_profile.schools.count(),
            1,
        )

    def test_super_admin_can_replace_school_assignments(self):
        self.authenticate_as(self.super_user)

        response = self.client.patch(
            f"{self.url}{self.school_admin_profile.id}/",
            {"school_ids": [self.school_b.id]},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertSetEqual(
            set(
                self.school_admin_profile.schools.values_list("id", flat=True)
            ),
            {self.school_b.id},
        )

    def test_deactivation_disables_admin_profile_only(self):
        self.authenticate_as(self.super_user)

        response = self.client.patch(
            f"{self.url}{self.school_admin_profile.id}/",
            {"is_active": False},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.school_admin_profile.refresh_from_db()
        self.school_admin_user.refresh_from_db()

        self.assertFalse(self.school_admin_profile.is_active)
        self.assertTrue(self.school_admin_user.is_active)

    def test_reactivation_restores_admin_profile_without_changing_user(self):
        self.school_admin_profile.is_active = False
        self.school_admin_profile.save()

        self.authenticate_as(self.super_user)

        response = self.client.patch(
            f"{self.url}{self.school_admin_profile.id}/",
            {"is_active": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.school_admin_profile.refresh_from_db()
        self.school_admin_user.refresh_from_db()

        self.assertTrue(self.school_admin_profile.is_active)
        self.assertTrue(self.school_admin_user.is_active)

    def test_admin_profile_cannot_be_reactivated_while_user_account_is_inactive(self):
        inactive_user = User.objects.create_user(
            username="inactive_super_admin",
            password="StrongTestPassword!987",
            is_staff=True,
            is_active=False,
        )
        inactive_profile = AdminProfile.objects.create(
            user=inactive_user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=False,
        )

        self.authenticate_as(self.super_user)

        response = self.client.patch(
            f"{self.url}{inactive_profile.id}/",
            {"is_active": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("is_active", response.data)

        inactive_profile.refresh_from_db()
        inactive_user.refresh_from_db()

        self.assertFalse(inactive_profile.is_active)
        self.assertFalse(inactive_user.is_active)

    def test_super_admin_cannot_deactivate_own_account(self):
        self.authenticate_as(self.super_user)

        response = self.client.patch(
            f"{self.url}{self.super_profile.id}/",
            {"is_active": False},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.super_profile.refresh_from_db()
        self.super_user.refresh_from_db()
        self.assertTrue(self.super_profile.is_active)
        self.assertTrue(self.super_user.is_active)

    def test_super_admin_cannot_demote_own_account(self):
        self.authenticate_as(self.super_user)

        response = self.client.patch(
            f"{self.url}{self.super_profile.id}/",
            {
                "role": AdminProfile.SCHOOL_ADMIN,
                "school_ids": [self.school_a.id],
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_super_admin_cannot_delete_own_account(self):
        self.authenticate_as(self.super_user)

        response = self.client.delete(
            f"{self.url}{self.super_profile.id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(User.objects.filter(pk=self.super_user.pk).exists())

    def test_last_active_super_admin_cannot_be_deactivated(self):
        self.school_admin_profile.delete()
        self.school_admin_user.delete()

        self.authenticate_as(self.super_user)

        response = self.client.patch(
            f"{self.url}{self.super_profile.id}/",
            {"is_active": False},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.super_profile.refresh_from_db()
        self.assertTrue(self.super_profile.is_active)

    def test_last_active_super_admin_cannot_be_demoted(self):
        self.school_admin_profile.delete()
        self.school_admin_user.delete()

        self.authenticate_as(self.super_user)

        response = self.client.patch(
            f"{self.url}{self.super_profile.id}/",
            {
                "role": AdminProfile.SCHOOL_ADMIN,
                "school_ids": [self.school_a.id],
            },
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.super_profile.refresh_from_db()
        self.super_user.refresh_from_db()
        self.assertEqual(self.super_profile.role, AdminProfile.SUPER_ADMIN)
        self.assertTrue(self.super_profile.is_active)
        self.assertTrue(self.super_user.is_active)

    def test_last_active_super_admin_cannot_be_deleted(self):
        self.school_admin_profile.delete()
        self.school_admin_user.delete()

        self.authenticate_as(self.super_user)

        response = self.client.delete(
            f"{self.url}{self.super_profile.id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(
            AdminProfile.objects.filter(pk=self.super_profile.pk).exists()
        )

    def test_super_admin_can_delete_another_admin(self):
        self.authenticate_as(self.super_user)

        response = self.client.delete(
            f"{self.url}{self.school_admin_profile.id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        self.school_admin_user.refresh_from_db()
        self.school_admin_profile.refresh_from_db()

        self.assertTrue(
            User.objects.filter(pk=self.school_admin_user.pk).exists()
        )
        self.assertTrue(
            AdminProfile.objects.filter(pk=self.school_admin_profile.pk).exists()
        )
        self.assertTrue(self.school_admin_user.is_active)
        self.assertFalse(self.school_admin_profile.is_active)

        self.assertTrue(
            AdminSchoolAssignment.objects.filter(
                admin_profile=self.school_admin_profile,
                school=self.school_a,
            ).exists()
        )
    def test_admin_api_cannot_grant_django_superuser_privileges(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            self.url,
            {
                "username": "must_not_be_django_superuser",
                "password": "AnotherStrongPassword!987",
                "role": AdminProfile.SCHOOL_ADMIN,
                "school_ids": [self.school_a.id],
                "is_superuser": True,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("is_superuser", response.data)

        self.assertFalse(
            User.objects.filter(
                username="must_not_be_django_superuser"
            ).exists()
        )

    def test_admin_api_cannot_escalate_existing_account_to_django_superuser(self):
        self.authenticate_as(self.super_user)

        # Simulate an existing managed admin with an unsafe Django privilege.
        self.school_admin_user.is_superuser = True
        self.school_admin_user.save(update_fields=["is_superuser"])

        response = self.client.patch(
            f"{self.url}{self.school_admin_profile.id}/",
            {"first_name": "Privilege Normalization Test"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.school_admin_user.refresh_from_db()
        self.assertTrue(self.school_admin_user.is_staff)
        self.assertFalse(self.school_admin_user.is_superuser)

    def test_admin_api_cannot_change_django_staff_privilege_on_create(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            self.url,
            {
                "username": "must_not_control_staff",
                "password": "AnotherStrongPassword!987",
                "role": AdminProfile.SCHOOL_ADMIN,
                "school_ids": [self.school_a.id],
                "is_staff": False,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("is_staff", response.data)
        self.assertFalse(
            User.objects.filter(username="must_not_control_staff").exists()
        )

    def test_admin_api_cannot_escalate_existing_account_to_django_staff(self):
        self.authenticate_as(self.super_user)

        self.school_admin_user.is_staff = False
        self.school_admin_user.save(update_fields=["is_staff"])

        response = self.client.patch(
            f"{self.url}{self.school_admin_profile.id}/",
            {"is_staff": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("is_staff", response.data)

        self.school_admin_user.refresh_from_db()
        self.assertFalse(self.school_admin_user.is_staff)

        response = self.client.patch(
            f"{self.url}{self.school_admin_profile.id}/",
            {"is_superuser": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("is_superuser", response.data)

        self.school_admin_user.refresh_from_db()
        self.assertFalse(self.school_admin_user.is_superuser)


    def create_inactive_super_admin(self, username):
        user = User.objects.create_user(
            username=username,
            password="StrongTestPassword!987",
            is_staff=True,
            is_active=False,
        )
        profile = AdminProfile.objects.create(
            user=user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=False,
        )
        return user, profile

    def test_super_admin_can_transfer_control_to_inactive_super_admin(self):
        target_user, target_profile = self.create_inactive_super_admin(
            "transfer_target_super"
        )
        target_user.is_active = True
        target_user.save(update_fields=["is_active"])

        self.authenticate_as(self.super_user)

        response = self.client.post(
            f"{self.url}{target_profile.id}/transfer-super-admin/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.super_profile.refresh_from_db()
        self.super_user.refresh_from_db()
        target_profile.refresh_from_db()
        target_user.refresh_from_db()

        self.assertFalse(self.super_profile.is_active)
        self.assertTrue(self.super_user.is_active)
        self.assertTrue(target_profile.is_active)
        self.assertTrue(target_user.is_active)
        self.assertTrue(target_user.is_staff)
        self.assertFalse(target_user.is_superuser)

        self.assertTrue(
            AdminProfile.objects.filter(
                pk=self.super_profile.pk,
                role=AdminProfile.SUPER_ADMIN,
            ).exists()
        )
        self.assertTrue(
            User.objects.filter(pk=self.super_user.pk).exists()
        )
        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN,
                is_active=True,
            ).count(),
            1,
        )

        self.assertEqual(
            response.data["previous_super_admin_profile_id"],
            self.super_profile.pk,
        )
        self.assertEqual(
            response.data["new_super_admin_profile_id"],
            target_profile.pk,
        )

    def test_super_admin_transfer_rejects_target_with_inactive_user_account(self):
        target_user, target_profile = self.create_inactive_super_admin(
            "inactive_user_transfer_target"
        )
        self.authenticate_as(self.super_user)

        response = self.client.post(
            f"{self.url}{target_profile.id}/transfer-super-admin/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.super_profile.refresh_from_db()
        self.super_user.refresh_from_db()
        target_profile.refresh_from_db()
        target_user.refresh_from_db()

        self.assertTrue(self.super_profile.is_active)
        self.assertTrue(self.super_user.is_active)
        self.assertFalse(target_profile.is_active)
        self.assertFalse(target_user.is_active)
        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN,
                is_active=True,
            ).count(),
            1,
        )

    def test_super_admin_transfer_rejects_school_admin_target(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            f"{self.url}{self.school_admin_profile.id}/transfer-super-admin/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.super_profile.refresh_from_db()
        self.super_user.refresh_from_db()
        self.assertTrue(self.super_profile.is_active)
        self.assertTrue(self.super_user.is_active)

    def test_non_super_admin_cannot_transfer_super_admin_control(self):
        target_user, target_profile = self.create_inactive_super_admin(
            "unauthorized_transfer_target"
        )

        self.authenticate_as(self.school_admin_user)

        response = self.client.post(
            f"{self.url}{target_profile.id}/transfer-super-admin/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        self.super_profile.refresh_from_db()
        target_profile.refresh_from_db()
        target_user.refresh_from_db()

        self.assertTrue(self.super_profile.is_active)
        self.assertFalse(target_profile.is_active)
        self.assertFalse(target_user.is_active)

    def test_super_admin_transfer_rejects_already_active_target(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            f"{self.url}{self.super_profile.id}/transfer-super-admin/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.super_profile.refresh_from_db()
        self.super_user.refresh_from_db()
        self.assertTrue(self.super_profile.is_active)
        self.assertTrue(self.super_user.is_active)

    def test_super_admin_transfer_rolls_back_if_target_activation_fails(self):
        target_user, target_profile = self.create_inactive_super_admin(
            "rollback_target_super"
        )
        target_user.is_active = True
        target_user.save(update_fields=["is_active"])

        self.authenticate_as(self.super_user)

        original_save = AdminProfile.save

        def fail_when_activating_target(instance, *args, **kwargs):
            if instance.pk == target_profile.pk and instance.is_active:
                raise RuntimeError("Simulated target profile activation failure")
            return original_save(instance, *args, **kwargs)

        with patch.object(AdminProfile, "save", new=fail_when_activating_target):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    f"{self.url}{target_profile.id}/transfer-super-admin/",
                    {},
                    format="json",
                )

        self.super_profile.refresh_from_db()
        self.super_user.refresh_from_db()
        target_profile.refresh_from_db()
        target_user.refresh_from_db()

        # The transaction must restore the original Super Admin.
        self.assertTrue(self.super_profile.is_active)
        self.assertTrue(self.super_user.is_active)

        # The target profile remains inactive; its User account is unchanged.
        self.assertFalse(target_profile.is_active)
        self.assertTrue(target_user.is_active)

        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN,
                is_active=True,
            ).count(),
            1,
        )



class AdminTransferConcurrencyPostgreSQLTest(TransactionTestCase):
    """
    Verify that simultaneous Super Admin transfers cannot both succeed.

    This test requires PostgreSQL because SQLite does not implement
    SELECT FOR UPDATE row locking.
    """

    def test_two_simultaneous_transfers_allow_only_one_winner(self):
        if connection.vendor != "postgresql":
            self.skipTest("This concurrency test requires PostgreSQL.")

        current_user = User.objects.create_user(
            username="concurrent_current_super",
            password="StrongTestPassword!987",
            is_staff=True,
            is_active=True,
        )
        current_profile = AdminProfile.objects.create(
            user=current_user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=True,
        )

        targets = []

        for username in (
            "concurrent_target_one",
            "concurrent_target_two",
        ):
            target_user = User.objects.create_user(
                username=username,
                password="StrongTestPassword!987",
                is_staff=True,
                is_active=True,
            )
            target_profile = AdminProfile.objects.create(
                user=target_user,
                role=AdminProfile.SUPER_ADMIN,
                is_active=False,
            )
            targets.append((target_user, target_profile))

        token = Token.objects.create(user=current_user)
        barrier = Barrier(2)

        def attempt_transfer(target_profile_id):
            close_old_connections()

            try:
                connection.ensure_connection()

                # Bound lock waits so a locking defect cannot hang indefinitely.
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout TO '10s'")

                client = APIClient()
                client.credentials(
                    HTTP_AUTHORIZATION=f"Token {token.key}"
                )

                # Release both requests at approximately the same time.
                barrier.wait(timeout=10)

                response = client.post(
                    f"/api/admins/{target_profile_id}/transfer-super-admin/",
                    {},
                    format="json",
                )

                return response.status_code

            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(
                    attempt_transfer,
                    target_profile.pk,
                )
                for _, target_profile in targets
            ]

            results = [
                future.result(timeout=25)
                for future in futures
            ]

        self.assertEqual(
            results.count(status.HTTP_200_OK),
            1,
            msg=f"Expected exactly one successful transfer; got {results}",
        )

        losing_statuses = {
            status.HTTP_400_BAD_REQUEST,
            status.HTTP_403_FORBIDDEN,
        }
        self.assertEqual(
            sum(result in losing_statuses for result in results),
            1,
            msg=f"Unexpected competing-request responses: {results}",
        )

        current_profile.refresh_from_db()
        current_user.refresh_from_db()

        active_profiles = AdminProfile.objects.filter(
            role=AdminProfile.SUPER_ADMIN,
            is_active=True,
        )

        self.assertEqual(active_profiles.count(), 1)
        self.assertFalse(current_profile.is_active)

        active_target_ids = set(
            active_profiles.values_list("id", flat=True)
        )
        expected_target_ids = {
            target_profile.pk
            for _, target_profile in targets
        }

        self.assertEqual(
            len(active_target_ids.intersection(expected_target_ids)),
            1,
        )

        # A role transfer must not deactivate the original User account.
        self.assertTrue(current_user.is_active)

class BusinessModerationAPITest(APITestCase):

    def setUp(self):
        self.category = Category.objects.create(
            name="Moderation Test Category",
        )

        self.school_a = School.objects.create(
            name="Moderation University A",
        )
        self.school_b = School.objects.create(
            name="Moderation University B",
        )

        self.student = User.objects.create_user(
            username="moderation_reporter",
            password="password123",
        )

        self.owner_a = User.objects.create_user(
            username="moderation_owner_a",
            password="password123",
        )
        self.owner_b = User.objects.create_user(
            username="moderation_owner_b",
            password="password123",
        )

        self.business_a = BusinessProfile.objects.create(
            user=self.owner_a,
            name="Moderation Business A",
            category=self.category,
            school=self.school_a,
        )
        self.business_b = BusinessProfile.objects.create(
            user=self.owner_b,
            name="Moderation Business B",
            category=self.category,
            school=self.school_b,
        )

        self.product_a = Product.objects.create(
            name="Moderation Product A",
            price=1500,
            business=self.business_a,
        )

        self.report_a = Report.objects.create(
            reporter=self.student,
            report_type=Report.PRODUCT,
            product=self.product_a,
            reason="This product needs investigation.",
        )

        self.moderation_url = "/api/business-moderation/"
        self.reports_url = "/api/reports/"

    def create_admin(self, username, role, school=None):
        user = User.objects.create_user(
            username=username,
            password="password123",
            is_staff=True,
        )

        profile = AdminProfile.objects.create(
            user=user,
            role=role,
            is_active=True,
        )

        if school is not None:
            AdminSchoolAssignment.objects.create(
                admin_profile=profile,
                school=school,
            )

        return user, profile

    def test_staff_without_admin_profile_cannot_access_business_moderation(self):
        ordinary_staff = User.objects.create_user(
            username="moderation_ordinary_staff",
            password="password123",
            is_staff=True,
        )

        self.client.force_authenticate(user=ordinary_staff)

        response = self.client.get(self.moderation_url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_student_cannot_access_business_moderation(self):
        self.client.force_authenticate(user=self.student)

        response = self.client.get(self.moderation_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_school_admin_only_sees_assigned_school_businesses(self):
        school_admin, _ = self.create_admin(
            "moderation_school_admin",
            AdminProfile.SCHOOL_ADMIN,
            school=self.school_a,
        )

        self.client.force_authenticate(user=school_admin)

        response = self.client.get(self.moderation_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        returned_ids = {item["id"] for item in response.data}

        self.assertIn(self.business_a.id, returned_ids)
        self.assertNotIn(self.business_b.id, returned_ids)

    def test_school_admin_cannot_retrieve_or_suspend_another_school_business(self):
        school_admin, _ = self.create_admin(
            "moderation_scope_admin",
            AdminProfile.SCHOOL_ADMIN,
            school=self.school_a,
        )

        self.client.force_authenticate(user=school_admin)

        detail_response = self.client.get(
            f"{self.moderation_url}{self.business_b.id}/"
        )

        suspend_response = self.client.post(
            f"{self.moderation_url}{self.business_b.id}/suspend/",
            {"reason": "Attempted cross-school suspension."},
            format="json",
        )

        self.assertEqual(
            detail_response.status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            suspend_response.status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertFalse(self.business_b.is_suspended)
        self.assertFalse(
            BusinessSuspension.objects.filter(
                business=self.business_b,
            ).exists()
        )

    def test_super_admin_can_see_businesses_from_all_schools(self):
        super_admin, _ = self.create_admin(
            "moderation_global_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        response = self.client.get(self.moderation_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        returned_ids = {item["id"] for item in response.data}

        self.assertIn(self.business_a.id, returned_ids)
        self.assertIn(self.business_b.id, returned_ids)

    def test_suspension_requires_a_nonempty_reason(self):
        super_admin, _ = self.create_admin(
            "moderation_reason_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        for reason in ("", "   ", None):
            response = self.client.post(
                f"{self.moderation_url}{self.business_a.id}/suspend/",
                {"reason": reason},
                format="json",
            )

            self.assertEqual(
                response.status_code,
                status.HTTP_400_BAD_REQUEST,
                response.data,
            )

        self.business_a.refresh_from_db()
        self.assertFalse(self.business_a.is_suspended)
        self.assertFalse(
            BusinessSuspension.objects.filter(
                business=self.business_a,
            ).exists()
        )

    def test_suspension_creates_audit_and_actions_pending_reports(self):
        super_admin, _ = self.create_admin(
            "moderation_suspend_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/suspend/",
            {"reason": "Confirmed policy violation."},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )

        self.business_a.refresh_from_db()
        self.report_a.refresh_from_db()

        self.assertTrue(self.business_a.is_suspended)
        self.assertEqual(
            self.report_a.review_status,
            Report.ACTION_TAKEN,
        )
        self.assertEqual(self.report_a.reviewed_by, super_admin)

        audit = BusinessSuspension.objects.get(
            business=self.business_a,
            unsuspended_at__isnull=True,
        )

        self.assertEqual(audit.suspended_by, super_admin)
        self.assertEqual(audit.reason, "Confirmed policy violation.")
        self.assertEqual(
            response.data["pending_reports_actioned"],
            1,
        )
        self.assertTrue(response.data["owner_message_sent"])

        self.assertTrue(
            Message.objects.filter(
                sender=super_admin,
                conversation__participants=self.owner_a,
            ).exists()
        )

    @patch("users.views.create_notification", side_effect=RuntimeError("Notification failure"))
    def test_suspension_commits_when_inbox_notification_fails(self, mock_notification):
        super_admin, _ = self.create_admin(
            "moderation_suspend_inbox_failure",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/suspend/",
            {"reason": "Confirmed policy violation."},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )

        self.business_a.refresh_from_db()
        self.report_a.refresh_from_db()

        self.assertTrue(self.business_a.is_suspended)
        self.assertEqual(self.report_a.review_status, Report.ACTION_TAKEN)
        self.assertEqual(response.data["pending_reports_actioned"], 1)
        self.assertFalse(response.data["owner_message_sent"])
        self.assertEqual(response.data["reporters_notified"], 0)

        self.assertEqual(Message.objects.count(), 0)
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(Conversation.objects.count(), 0)
        self.assertEqual(ConversationPair.objects.count(), 0)
        self.assertGreaterEqual(mock_notification.call_count, 1)

        self.assertTrue(
            BusinessSuspension.objects.filter(
                business=self.business_a,
                suspended_by=super_admin,
                unsuspended_at__isnull=True,
            ).exists()
        )

    def test_unsuspension_commits_when_inbox_notification_fails(self):
        super_admin, _ = self.create_admin(
            "moderation_unsuspend_inbox_failure",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        suspend_response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/suspend/",
            {"reason": "Initial suspension."},
            format="json",
        )
        self.assertEqual(
            suspend_response.status_code,
            status.HTTP_200_OK,
            suspend_response.data,
        )

        message_count_before = Message.objects.count()
        notification_count_before = Notification.objects.count()

        with patch(
            "users.views.create_notification",
            side_effect=RuntimeError("Notification failure"),
        ) as mock_notification:
            unsuspend_response = self.client.post(
                f"{self.moderation_url}{self.business_a.id}/unsuspend/",
                {"unsuspension_reason": "Investigation cleared the business."},
                format="json",
            )

        self.assertEqual(
            unsuspend_response.status_code,
            status.HTTP_200_OK,
            unsuspend_response.data,
        )

        self.business_a.refresh_from_db()
        audit = BusinessSuspension.objects.get(business=self.business_a)

        self.assertFalse(self.business_a.is_suspended)
        self.assertIsNotNone(audit.unsuspended_at)
        self.assertEqual(
            audit.unsuspension_reason,
            "Investigation cleared the business.",
        )
        self.assertFalse(unsuspend_response.data["owner_message_sent"])

        self.assertEqual(Message.objects.count(), message_count_before)
        self.assertEqual(
            Notification.objects.count(),
            notification_count_before,
        )
        self.assertGreaterEqual(mock_notification.call_count, 1)

    def test_direct_suspension_works_without_any_report(self):
        super_admin, _ = self.create_admin(
            "moderation_no_report_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.moderation_url}{self.business_b.id}/suspend/",
            {"reason": "Independent moderation investigation."},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )

        self.business_b.refresh_from_db()

        self.assertTrue(self.business_b.is_suspended)
        self.assertEqual(
            response.data["pending_reports_actioned"],
            0,
        )
        self.assertTrue(
            BusinessSuspension.objects.filter(
                business=self.business_b,
                suspended_by=super_admin,
                unsuspended_at__isnull=True,
            ).exists()
        )

    def test_repeated_suspension_does_not_create_duplicate_audit_records(self):
        super_admin, _ = self.create_admin(
            "moderation_repeat_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        url = f"{self.moderation_url}{self.business_a.id}/suspend/"

        first_response = self.client.post(
            url,
            {"reason": "First suspension decision."},
            format="json",
        )
        second_response = self.client.post(
            url,
            {"reason": "Repeated suspension request."},
            format="json",
        )

        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        self.assertEqual(second_response.status_code, status.HTTP_200_OK)
        self.assertTrue(second_response.data["already_suspended"])

        self.assertEqual(
            BusinessSuspension.objects.filter(
                business=self.business_a,
            ).count(),
            1,
        )

    def test_unsuspension_closes_audit_and_records_reason_and_admin(self):
        super_admin, _ = self.create_admin(
            "moderation_unsuspend_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        suspend_response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/suspend/",
            {"reason": "Initial suspension."},
            format="json",
        )
        self.assertEqual(suspend_response.status_code, status.HTTP_200_OK)

        unsuspend_response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/unsuspend/",
            {"unsuspension_reason": "Investigation cleared the business."},
            format="json",
        )

        self.assertEqual(
            unsuspend_response.status_code,
            status.HTTP_200_OK,
            unsuspend_response.data,
        )

        self.business_a.refresh_from_db()
        audit = BusinessSuspension.objects.get(
            business=self.business_a,
        )

        self.assertFalse(self.business_a.is_suspended)
        self.assertEqual(audit.unsuspended_by, super_admin)
        self.assertIsNotNone(audit.unsuspended_at)
        self.assertEqual(
            audit.unsuspension_reason,
            "Investigation cleared the business.",
        )
        self.assertTrue(unsuspend_response.data["owner_message_sent"])

    def test_resuspension_creates_a_new_audit_record(self):
        super_admin, _ = self.create_admin(
            "moderation_cycle_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        suspend_url = f"{self.moderation_url}{self.business_a.id}/suspend/"
        unsuspend_url = f"{self.moderation_url}{self.business_a.id}/unsuspend/"

        first_suspend = self.client.post(
            suspend_url,
            {"reason": "First suspension."},
            format="json",
        )
        self.assertEqual(first_suspend.status_code, status.HTTP_200_OK)

        unsuspend = self.client.post(
            unsuspend_url,
            {"unsuspension_reason": "First review completed."},
            format="json",
        )
        self.assertEqual(unsuspend.status_code, status.HTTP_200_OK)

        second_suspend = self.client.post(
            suspend_url,
            {"reason": "New violation confirmed."},
            format="json",
        )
        self.assertEqual(
            second_suspend.status_code,
            status.HTTP_200_OK,
            second_suspend.data,
        )

        records = BusinessSuspension.objects.filter(
            business=self.business_a,
        ).order_by("id")

        self.assertEqual(records.count(), 2)
        self.assertIsNotNone(records[0].unsuspended_at)
        self.assertIsNone(records[1].unsuspended_at)
        self.assertEqual(
            records[1].reason,
            "New violation confirmed.",
        )

    def test_unsuspend_reconciles_open_audit_when_business_is_already_unsuspended(self):
        super_admin, _ = self.create_admin(
            "moderation_reconcile_admin",
            AdminProfile.SUPER_ADMIN,
        )

        audit = BusinessSuspension.objects.create(
            business=self.business_a,
            business_name=self.business_a.name,
            school=self.business_a.school,
            school_name=self.school_a.name,
            suspended_by=super_admin,
            reason="Existing suspension audit requiring reconciliation.",
        )

        self.assertFalse(self.business_a.is_suspended)
        self.assertIsNone(audit.unsuspended_at)

        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/unsuspend/",
            {"unsuspension_reason": "Reconciled existing audit record."},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )
        self.assertTrue(response.data["audit_reconciled"])
        self.assertEqual(response.data["suspension_id"], audit.id)

        self.business_a.refresh_from_db()
        audit.refresh_from_db()

        self.assertFalse(self.business_a.is_suspended)
        self.assertIsNotNone(audit.unsuspended_at)
        self.assertEqual(audit.unsuspended_by, super_admin)
        self.assertEqual(
            audit.unsuspension_reason,
            "Reconciled existing audit record.",
        )

    def test_moderation_suspend_rejects_suspended_business_without_active_audit(self):
        super_admin, _ = self.create_admin(
            "moderation_missing_suspend_audit",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])

        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/suspend/",
            {"reason": "Repeated suspension attempt."},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("reconcile", str(response.data).lower())
        self.assertEqual(
            BusinessSuspension.objects.filter(business=self.business_a).count(),
            0,
        )

    def test_legacy_report_suspend_rejects_suspended_business_without_active_audit(self):
        super_admin, _ = self.create_admin(
            "moderation_legacy_missing_audit",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/suspend-business/",
            {"reason": "Legacy repeated suspension attempt."},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("reconcile", str(response.data).lower())

        self.business_a.refresh_from_db()
        self.report_a.refresh_from_db()

        self.assertTrue(self.business_a.is_suspended)
        self.assertEqual(self.report_a.review_status, Report.PENDING)
        self.assertEqual(
            BusinessSuspension.objects.filter(business=self.business_a).count(),
            0,
        )

    def test_moderation_suspend_rejects_stale_active_audit(self):
        super_admin, _ = self.create_admin(
            "moderation_stale_active_audit",
            AdminProfile.SUPER_ADMIN,
        )
        BusinessSuspension.objects.create(
            business=self.business_a,
            business_name=self.business_a.name,
            school=self.school_a,
            school_name=self.school_a.name,
            suspended_by=super_admin,
            reason="Existing audit with inconsistent business state.",
        )
        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/suspend/",
            {"reason": "Attempt to create another suspension."},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            BusinessSuspension.objects.filter(business=self.business_a).count(),
            1,
        )
        self.business_a.refresh_from_db()
        self.assertFalse(self.business_a.is_suspended)

    def test_school_admin_cannot_reconcile_suspension_history(self):
        school_admin, _ = self.create_admin(
            "moderation_reconcile_school_admin",
            AdminProfile.SCHOOL_ADMIN,
            school=self.school_a,
        )
        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])
        self.client.force_authenticate(user=school_admin)

        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/reconcile-suspension/",
            {"reconciliation_note": "Attempted school-level reconciliation."},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            BusinessSuspension.objects.filter(business=self.business_a).count(),
            0,
        )

    def test_super_admin_reconciliation_creates_explicit_reconstructed_audit(self):
        super_admin, _ = self.create_admin(
            "moderation_reconcile_super_admin",
            AdminProfile.SUPER_ADMIN,
        )
        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])
        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/reconcile-suspension/",
            {
                "reconciliation_note": (
                    "Business was already marked suspended. "
                    "Original suspension actor and date could not be verified."
                )
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )
        self.assertTrue(response.data["audit_reconciled"])
        self.assertEqual(
            BusinessSuspension.objects.filter(business=self.business_a).count(),
            1,
        )

        audit = BusinessSuspension.objects.get(business=self.business_a)
        self.assertTrue(audit.is_reconciled)
        self.assertIsNone(audit.suspended_by)
        self.assertIsNone(audit.suspended_at)
        self.assertEqual(audit.reason, "")
        self.assertEqual(audit.reconciled_by, super_admin)
        self.assertIsNotNone(audit.reconciled_at)
        self.assertEqual(
            audit.reconciliation_note,
            (
                "Business was already marked suspended. "
                "Original suspension actor and date could not be verified."
            ),
        )

        self.business_a.refresh_from_db()
        self.assertTrue(self.business_a.is_suspended)

        # Verify that the list endpoint exposes reconstructed audit metadata.
        list_response = self.client.get(self.moderation_url)
        self.assertEqual(list_response.status_code, status.HTTP_200_OK)

        listed_business = next(
            item for item in list_response.data
            if item["id"] == self.business_a.id
        )
        active_audit = listed_business["active_suspension"]

        self.assertTrue(active_audit["is_reconciled"])
        self.assertIsNone(active_audit["suspended_at"])
        self.assertIsNone(active_audit["suspended_by"])
        self.assertEqual(active_audit["reconciled_by"], super_admin.username)
        self.assertIsNotNone(active_audit["reconciled_at"])
        self.assertEqual(
            active_audit["reconciliation_note"],
            audit.reconciliation_note,
        )

        # Verify that the detail endpoint exposes the full audit history.
        detail_response = self.client.get(
            f"{self.moderation_url}{self.business_a.id}/"
        )
        self.assertEqual(
            detail_response.status_code,
            status.HTTP_200_OK,
            detail_response.data,
        )

        history = detail_response.data["suspension_history"]
        self.assertEqual(len(history), 1)
        self.assertTrue(history[0]["is_reconciled"])
        self.assertIsNone(history[0]["suspended_at"])
        self.assertIsNone(history[0]["suspended_by"])
        self.assertEqual(history[0]["reconciled_by"], super_admin.username)
        self.assertEqual(
            history[0]["reconciliation_note"],
            audit.reconciliation_note,
        )

    def test_super_admin_reconciles_legacy_suspension_in_place(self):
        super_admin, _ = self.create_admin(
            "moderation_reconcile_legacy_super_admin",
            AdminProfile.SUPER_ADMIN,
        )
        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])

        legacy_reason = (
            "Legacy suspension imported during moderation audit rollout; "
            "the original reason and administrator were not recorded."
        )
        legacy_audit = BusinessSuspension.objects.create(
            business=self.business_a,
            business_name=self.business_a.name,
            school=self.school_a,
            school_name=self.school_a.name,
            suspended_by=None,
            suspended_at=None,
            reason=legacy_reason,
            is_legacy_import=True,
        )
        original_audit_id = legacy_audit.id

        self.client.force_authenticate(user=super_admin)

        note = (
            "Reviewed imported legacy suspension. Original actor and "
            "date remain unknown and have not been inferred."
        )
        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/reconcile-suspension/",
            {"reconciliation_note": note},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )
        self.assertTrue(response.data["audit_reconciled"])
        self.assertEqual(response.data["suspension_id"], original_audit_id)
        self.assertEqual(
            BusinessSuspension.objects.filter(
                business=self.business_a
            ).count(),
            1,
        )

        legacy_audit.refresh_from_db()
        self.assertEqual(legacy_audit.id, original_audit_id)
        self.assertTrue(legacy_audit.is_legacy_import)
        self.assertTrue(legacy_audit.is_reconciled)
        self.assertEqual(legacy_audit.reason, legacy_reason)
        self.assertIsNone(legacy_audit.suspended_at)
        self.assertIsNone(legacy_audit.suspended_by)
        self.assertEqual(legacy_audit.reconciled_by, super_admin)
        self.assertIsNotNone(legacy_audit.reconciled_at)
        self.assertEqual(legacy_audit.reconciliation_note, note)

        list_response = self.client.get(self.moderation_url)
        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        listed_business = next(
            item for item in list_response.data
            if item["id"] == self.business_a.id
        )
        active_audit = listed_business["active_suspension"]
        self.assertTrue(active_audit["is_legacy_import"])
        self.assertTrue(active_audit["is_reconciled"])
        self.assertEqual(active_audit["reason"], legacy_reason)

        detail_response = self.client.get(
            f"{self.moderation_url}{self.business_a.id}/"
        )
        self.assertEqual(
            detail_response.status_code,
            status.HTTP_200_OK,
            detail_response.data,
        )
        history = detail_response.data["suspension_history"]
        self.assertEqual(len(history), 1)
        self.assertTrue(history[0]["is_legacy_import"])
        self.assertTrue(history[0]["is_reconciled"])
        self.assertEqual(history[0]["reason"], legacy_reason)

        # A second reconciliation must not overwrite the original review.
        repeated_response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/reconcile-suspension/",
            {"reconciliation_note": "Attempt to overwrite the first review."},
            format="json",
        )
        self.assertEqual(
            repeated_response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        legacy_audit.refresh_from_db()
        self.assertEqual(legacy_audit.reconciliation_note, note)
        self.assertEqual(legacy_audit.reconciled_by, super_admin)
        self.assertEqual(
            BusinessSuspension.objects.filter(
                business=self.business_a
            ).count(),
            1,
        )

    def test_super_admin_reconciliation_rejects_business_that_is_not_suspended(self):
        super_admin, _ = self.create_admin(
            "moderation_reconcile_unsuspended",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/reconcile-suspension/",
            {"reconciliation_note": "This business is not suspended."},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            BusinessSuspension.objects.filter(business=self.business_a).count(),
            0,
        )

    def test_super_admin_reconciliation_rejects_existing_active_audit(self):
        super_admin, _ = self.create_admin(
            "moderation_reconcile_existing_audit",
            AdminProfile.SUPER_ADMIN,
        )
        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])
        BusinessSuspension.objects.create(
            business=self.business_a,
            business_name=self.business_a.name,
            school=self.school_a,
            school_name=self.school_a.name,
            suspended_by=super_admin,
            reason="Existing active suspension audit.",
        )
        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.moderation_url}{self.business_a.id}/reconcile-suspension/",
            {"reconciliation_note": "Attempted duplicate reconciliation."},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            BusinessSuspension.objects.filter(business=self.business_a).count(),
            1,
        )

    def test_legacy_report_suspend_and_unsuspend_actions_use_audit_history(self):
        super_admin, _ = self.create_admin(
            "moderation_legacy_admin",
            AdminProfile.SUPER_ADMIN,
        )

        self.client.force_authenticate(user=super_admin)

        suspend_response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/suspend-business/",
            {"reason": "Legacy route suspension test."},
            format="json",
        )

        self.assertEqual(
            suspend_response.status_code,
            status.HTTP_200_OK,
            suspend_response.data,
        )

        self.business_a.refresh_from_db()
        self.report_a.refresh_from_db()

        self.assertTrue(self.business_a.is_suspended)
        self.assertEqual(
            self.report_a.review_status,
            Report.ACTION_TAKEN,
        )

        audit = BusinessSuspension.objects.get(
            business=self.business_a,
            unsuspended_at__isnull=True,
        )
        self.assertEqual(audit.suspended_by, super_admin)

        unsuspend_response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/unsuspend-business/",
            {"unsuspension_reason": "Legacy route unsuspension test."},
            format="json",
        )

        self.assertEqual(
            unsuspend_response.status_code,
            status.HTTP_200_OK,
            unsuspend_response.data,
        )

        self.business_a.refresh_from_db()
        audit.refresh_from_db()

        self.assertFalse(self.business_a.is_suspended)
        self.assertEqual(audit.unsuspended_by, super_admin)
        self.assertEqual(
            audit.unsuspension_reason,
            "Legacy route unsuspension test.",
        )

    def test_legacy_unsuspend_reconciles_open_audit_when_business_is_already_unsuspended(self):
        super_admin, _ = self.create_admin(
            "moderation_legacy_reconcile_admin",
            AdminProfile.SUPER_ADMIN,
        )

        audit = BusinessSuspension.objects.create(
            business=self.business_a,
            business_name=self.business_a.name,
            school=self.business_a.school,
            school_name=self.school_a.name,
            suspended_by=super_admin,
            reason="Legacy audit requiring reconciliation.",
        )

        self.assertFalse(self.business_a.is_suspended)
        self.assertIsNone(audit.unsuspended_at)

        self.client.force_authenticate(user=super_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/unsuspend-business/",
            {"unsuspension_reason": "Legacy audit state correction."},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )
        self.assertTrue(response.data["audit_reconciled"])
        self.assertFalse(response.data["message_sent"])
        self.assertEqual(response.data["suspension_id"], audit.id)

        self.business_a.refresh_from_db()
        audit.refresh_from_db()

        self.assertFalse(self.business_a.is_suspended)
        self.assertIsNotNone(audit.unsuspended_at)
        self.assertEqual(audit.unsuspended_by, super_admin)
        self.assertEqual(
            audit.unsuspension_reason,
            "Legacy audit state correction.",
        )

    def test_legacy_unsuspend_rejects_missing_active_audit_record(self):
        super_admin, _ = self.create_admin(
            "moderation_missing_audit_admin",
            AdminProfile.SUPER_ADMIN,
        )
        self.client.force_authenticate(user=super_admin)

        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])

        self.assertFalse(
            BusinessSuspension.objects.filter(
                business=self.business_a,
                unsuspended_at__isnull=True,
            ).exists()
        )

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/unsuspend-business/",
            {"unsuspension_reason": "Attempted recovery without audit."},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            400,
            response.data,
        )

        self.business_a.refresh_from_db()
        self.assertTrue(self.business_a.is_suspended)

        self.assertFalse(
            BusinessSuspension.objects.filter(
                business=self.business_a,
                unsuspended_at__isnull=True,
            ).exists()
        )

    def test_legacy_suspend_action_rejects_school_admin_outside_scope(self):
        school_admin, _ = self.create_admin(
            "moderation_legacy_scope_admin",
            AdminProfile.SCHOOL_ADMIN,
            school=self.school_b,
        )

        self.client.force_authenticate(user=school_admin)

        response = self.client.post(
            f"{self.reports_url}{self.report_a.id}/suspend-business/",
            {"reason": "This must not cross school boundaries."},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

        self.business_a.refresh_from_db()
        self.assertFalse(self.business_a.is_suspended)
        self.assertFalse(
            BusinessSuspension.objects.filter(
                business=self.business_a,
            ).exists()
        )

class ListingImageFileCleanupTest(APITestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="image_owner",
            password="password123",
        )
        self.school = School.objects.create(
            name="Image Test University",
        )
        UserProfile.objects.create(
            user=self.user,
            school=self.school,
        )
        self.category = Category.objects.create(
            name="Image Test Category",
        )
        self.business = BusinessProfile.objects.create(
            user=self.user,
            name="Image Test Business",
            category=self.category,
            school=self.school,
        )
        self.product = Product.objects.create(
            name="Image Test Product",
            business=self.business,
        )
    def create_test_image(self):
        image_buffer = BytesIO()
        Image.new("RGB", (1, 1), color="blue").save(
            image_buffer,
            format="PNG",
        )

        return ListingImage.objects.create(
            product=self.product,
            image=SimpleUploadedFile(
                "test-image.png",
                image_buffer.getvalue(),
                content_type="image/png",
            ),
        )
    def create_uploaded_image(self):
        image_buffer = BytesIO()
        Image.new("RGB", (1, 1), color="green").save(
            image_buffer,
            format="PNG",
        )

        return SimpleUploadedFile(
            "uploaded-test.png",
            image_buffer.getvalue(),
            content_type="image/png",
        )

    def create_oversized_test_image(self):
        image_buffer = BytesIO()

        Image.new("RGB", (1000, 1000), color="blue").save(
            image_buffer,
            format="BMP",
        )

        image_data = image_buffer.getvalue()

        if len(image_data) <= 2 * 1024 * 1024:
            raise AssertionError(
                "Test image must exceed the 2MB upload limit."
            )

        return SimpleUploadedFile(
            "oversized-test.bmp",
            image_data,
            content_type="image/bmp",
        )


    def test_failed_image_creation_removes_uploaded_physical_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = ListingImage(
                    product=self.product,
                    image=self.create_uploaded_image(),
                )
                storage = image.image.storage

                with self.assertRaises(RuntimeError):
                    with transaction.atomic():
                        with patch.object(
                            ListingImage,
                            "_save_table",
                            side_effect=RuntimeError(
                                "Simulated database insert failure"
                            ),
                        ):
                            image.save()
                self.assertFalse(
                    ListingImage.objects.filter(
                        product=self.product
                    ).exists()
                )
                self.assertFalse(
                    storage.exists(image.image.name),
                    "A failed database insert must not leave its uploaded file behind.",
                )

    def test_failed_image_replacement_removes_new_file_and_preserves_old_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                old_image_name = image.image.name
                storage = image.image.storage

                image.image = self.create_uploaded_image()

                with self.assertRaises(RuntimeError):
                    with transaction.atomic():
                        with patch.object(
                            ListingImage,
                            "_save_table",
                            side_effect=RuntimeError(
                                "Simulated database update failure"
                            ),
                        ):
                            image.save()
                self.assertTrue(
                    storage.exists(old_image_name),
                    "A failed replacement must preserve the original file.",
                )
                self.assertFalse(
                    storage.exists(image.image.name),
                    "A failed replacement must remove the newly uploaded file.",
                )

                image.refresh_from_db()
                self.assertEqual(image.image.name, old_image_name)


    def test_api_creation_failure_after_file_save_rolls_back_and_cleans_file(self):
        from .serializers import ListingImageSerializer

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self.client.force_authenticate(user=self.user)
                saved_names = []
                original_save = ListingImageSerializer.save

                def save_then_fail(serializer, *args, **kwargs):
                    result = original_save(serializer, *args, **kwargs)
                    saved_names.append(serializer.instance.image.name)
                    raise RuntimeError(
                        "Simulated failure after serializer save"
                    )

                with patch.object(
                    ListingImageSerializer,
                    "save",
                    new=save_then_fail,
                ):
                    with self.assertRaises(RuntimeError):
                        self.client.post(
                            "/api/listing-images/",
                            {
                                "product": self.product.pk,
                                "image": self.create_uploaded_image(),
                            },
                            format="multipart",
                        )

                self.assertEqual(len(saved_names), 1)

                storage = ListingImage._meta.get_field("image").storage

                self.assertFalse(
                    ListingImage.objects.filter(product=self.product).exists(),
                    "A failed API operation must roll back its database row.",
                )
                self.assertFalse(
                    storage.exists(saved_names[0]),
                    "A failed API operation must remove its unreferenced uploaded file.",
                )

    def test_api_replacement_failure_preserves_old_file_and_cleans_new_file(self):
        from .serializers import ListingImageSerializer

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                old_image_name = image.image.name
                storage = image.image.storage

                self.client.force_authenticate(user=self.user)
                saved_names = []
                original_save = ListingImageSerializer.save

                def save_then_fail(serializer, *args, **kwargs):
                    result = original_save(serializer, *args, **kwargs)
                    saved_names.append(serializer.instance.image.name)
                    raise RuntimeError(
                        "Simulated failure after replacement save"
                    )

                with patch.object(
                    ListingImageSerializer,
                    "save",
                    new=save_then_fail,
                ):
                    with self.assertRaises(RuntimeError):
                        self.client.patch(
                            f"/api/listing-images/{image.pk}/",
                            {"image": self.create_uploaded_image()},
                            format="multipart",
                        )

                self.assertEqual(len(saved_names), 1)
                new_image_name = saved_names[0]
                self.assertNotEqual(new_image_name, old_image_name)

                image.refresh_from_db()
                self.assertEqual(
                    image.image.name,
                    old_image_name,
                    "A failed API replacement must preserve the original database reference.",
                )
                self.assertTrue(
                    storage.exists(old_image_name),
                    "A failed API replacement must preserve the original physical file.",
                )
                self.assertFalse(
                    storage.exists(new_image_name),
                    "A failed API replacement must delete the new unreferenced file.",
                )


    def test_owner_can_upload_image_to_own_product(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self.client.force_authenticate(user=self.user)

                response = self.client.post(
                    "/api/listing-images/",
                    {
                        "product": self.product.pk,
                        "image": self.create_uploaded_image(),
                    },
                    format="multipart",
                )

                self.assertEqual(response.status_code, 201)
                self.assertEqual(ListingImage.objects.count(), 1)
                self.assertEqual(
                    ListingImage.objects.first().product_id,
                    self.product.pk,
                )

    def test_user_cannot_upload_image_to_another_users_product(self):
        other_user = User.objects.create_user(
            username="other_image_owner",
            password="password123",
        )

        other_business = BusinessProfile.objects.create(
            user=other_user,
            name="Other Image Business",
            category=self.category,
            school=self.school,
        )

        other_product = Product.objects.create(
            name="Other Image Product",
            business=other_business,
        )

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self.client.force_authenticate(user=self.user)

                response = self.client.post(
                    "/api/listing-images/",
                    {
                        "product": other_product.pk,
                        "image": self.create_uploaded_image(),
                    },
                    format="multipart",
                )

                self.assertEqual(response.status_code, 403)
                self.assertEqual(ListingImage.objects.count(), 0)

    def test_unauthenticated_user_cannot_access_listing_images(self):
        response = self.client.get("/api/listing-images/")

        self.assertEqual(response.status_code, 401)

    def test_user_cannot_retrieve_another_users_image(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()

                other_user = User.objects.create_user(
                    username="image_viewer",
                    password="password123",
                )

                self.client.force_authenticate(user=other_user)

                response = self.client.get(
                    f"/api/listing-images/{image.pk}/"
                )

                self.assertEqual(response.status_code, 404)

    def test_user_cannot_delete_another_users_image(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                image_id = image.pk
                image_name = image.image.name
                storage = image.image.storage

                other_user = User.objects.create_user(
                    username="image_deleter",
                    password="password123",
                )

                self.client.force_authenticate(user=other_user)

                response = self.client.delete(
                    f"/api/listing-images/{image_id}/"
                )

                self.assertEqual(response.status_code, 404)
                self.assertTrue(
                    ListingImage.objects.filter(pk=image_id).exists()
                )
                self.assertTrue(storage.exists(image_name))

    def test_owner_can_delete_own_image_through_api(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                image_id = image.pk
                image_name = image.image.name
                storage = image.image.storage

                self.client.force_authenticate(user=self.user)

                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.delete(
                        f"/api/listing-images/{image_id}/"
                    )

                self.assertEqual(response.status_code, 204)
                self.assertFalse(
                    ListingImage.objects.filter(pk=image_id).exists()
                )
                self.assertFalse(storage.exists(image_name))
    def test_product_cannot_have_more_than_five_images(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self.client.force_authenticate(user=self.user)

                for _ in range(5):
                    response = self.client.post(
                        "/api/listing-images/",
                        {
                            "product": self.product.pk,
                            "image": self.create_uploaded_image(),
                        },
                        format="multipart",
                    )

                    self.assertEqual(response.status_code, 201)

                self.assertEqual(
                    ListingImage.objects.filter(
                        product=self.product
                    ).count(),
                    5,
                )

                response = self.client.post(
                    "/api/listing-images/",
                    {
                        "product": self.product.pk,
                        "image": self.create_uploaded_image(),
                    },
                    format="multipart",
                )

                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    ListingImage.objects.filter(
                        product=self.product
                    ).count(),
                    5,
                )

    def test_image_larger_than_two_mb_is_rejected(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self.client.force_authenticate(user=self.user)

                oversized_image = self.create_oversized_test_image()

                self.assertGreater(
                    oversized_image.size,
                    2 * 1024 * 1024,
                )

                response = self.client.post(
                    "/api/listing-images/",
                    {
                        "product": self.product.pk,
                        "image": oversized_image,
                    },
                    format="multipart",
                )

                self.assertEqual(response.status_code, 400)
                self.assertEqual(ListingImage.objects.count(), 0)
    def test_replacing_image_removes_old_physical_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()

                image_id = image.pk
                old_image_name = image.image.name
                storage = image.image.storage

                self.assertTrue(storage.exists(old_image_name))

                self.client.force_authenticate(user=self.user)

                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.patch(
                        f"/api/listing-images/{image_id}/",
                        {
                            "image": self.create_uploaded_image(),
                        },
                        format="multipart",
                    )

                self.assertEqual(response.status_code, 200)

                image.refresh_from_db()
                new_image_name = image.image.name

                self.assertNotEqual(
                    old_image_name,
                    new_image_name,
                )
                self.assertTrue(storage.exists(new_image_name))
                self.assertFalse(storage.exists(old_image_name))

    def test_deleting_image_removes_physical_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                image_id = image.pk
                image_name = image.image.name
                storage = image.image.storage

                self.assertTrue(storage.exists(image_name))

                with self.captureOnCommitCallbacks(execute=True):
                    image.delete()

                self.assertFalse(
                    ListingImage.objects.filter(pk=image_id).exists()
                )
                self.assertFalse(storage.exists(image_name))
    def test_deleting_product_removes_image_files(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                image_id = image.pk
                image_name = image.image.name
                storage = image.image.storage

                self.assertTrue(storage.exists(image_name))

                with self.captureOnCommitCallbacks(execute=True):
                    self.product.delete()

                self.assertFalse(
                    ListingImage.objects.filter(pk=image_id).exists()
                )
                self.assertFalse(storage.exists(image_name))

    def test_deleting_shared_image_preserves_file_until_last_reference(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                image_name = image.image.name
                storage = image.image.storage

                other_product = Product.objects.create(
                    name="Second Image Test Product",
                    business=self.business,
                )
                shared_image = ListingImage.objects.create(
                    product=other_product,
                    image=image_name,
                )

                self.assertTrue(storage.exists(image_name))

                with self.captureOnCommitCallbacks(execute=True):
                    image.delete()

                self.assertTrue(
                    storage.exists(image_name),
                    "The physical file must remain while another record references it.",
                )
                self.assertTrue(
                    ListingImage.objects.filter(pk=shared_image.pk).exists()
                )

                with self.captureOnCommitCallbacks(execute=True):
                    shared_image.delete()

                self.assertFalse(storage.exists(image_name))

    def test_replacing_shared_image_preserves_old_file_until_last_reference(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                old_image_name = image.image.name
                storage = image.image.storage

                other_product = Product.objects.create(
                    name="Second Image Test Product",
                    business=self.business,
                )
                shared_image = ListingImage.objects.create(
                    product=other_product,
                    image=old_image_name,
                )

                self.assertTrue(storage.exists(old_image_name))

                image.image = self.create_uploaded_image()

                with self.captureOnCommitCallbacks(execute=True):
                    image.save()

                image.refresh_from_db()
                new_image_name = image.image.name

                self.assertNotEqual(old_image_name, new_image_name)
                self.assertTrue(storage.exists(new_image_name))
                self.assertTrue(
                    storage.exists(old_image_name),
                    "Replacing one record must not delete a file still used by another.",
                )

                with self.captureOnCommitCallbacks(execute=True):
                    shared_image.delete()

                self.assertFalse(storage.exists(old_image_name))
                self.assertTrue(storage.exists(new_image_name))

    def test_rolled_back_deletion_keeps_physical_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                image_id = image.pk
                image_name = image.image.name
                storage = image.image.storage

                self.assertTrue(storage.exists(image_name))

                with self.assertRaises(RuntimeError):
                    with transaction.atomic():
                        image.delete()
                        raise RuntimeError("Force transaction rollback")

                self.assertTrue(
                    ListingImage.objects.filter(pk=image_id).exists()
                )
                self.assertTrue(storage.exists(image_name))
    def test_replacing_back_to_original_image_preserves_referenced_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()
                image_id = image.pk
                original_image_name = image.image.name
                storage = image.image.storage

                self.assertTrue(storage.exists(original_image_name))

                with self.captureOnCommitCallbacks(execute=True):
                    with transaction.atomic():
                        image.image = self.create_uploaded_image()
                        image.save()

                        replacement_image_name = image.image.name
                        self.assertNotEqual(
                            replacement_image_name,
                            original_image_name,
                        )
                        self.assertTrue(storage.exists(replacement_image_name))

                        image.image = original_image_name
                        image.save()

                image.refresh_from_db()

                self.assertEqual(image.image.name, original_image_name)
                self.assertTrue(
                    ListingImage.objects.filter(
                        pk=image_id,
                        image=original_image_name,
                    ).exists()
                )
                self.assertTrue(
                    storage.exists(original_image_name),
                    "The original image must not be deleted while referenced.",
                )
    def test_rolled_back_replacement_keeps_old_physical_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image = self.create_test_image()

                image_id = image.pk
                old_image_name = image.image.name
                storage = image.image.storage

                self.assertTrue(storage.exists(old_image_name))

                with self.assertRaises(RuntimeError):
                    with transaction.atomic():
                        image.image = self.create_uploaded_image()
                        image.save()

                        raise RuntimeError("Force replacement rollback")

                image.refresh_from_db()

                self.assertEqual(
                    image.image.name,
                    old_image_name,
                )
                self.assertTrue(storage.exists(old_image_name))



class MessageRelationshipSecurityTest(APITestCase):
    def setUp(self):
        self.sender = User.objects.create_user(
            username="relationship_sender",
            password="password123",
        )
        self.recipient = User.objects.create_user(
            username="relationship_recipient",
            password="password123",
        )
        self.other_user = User.objects.create_user(
            username="relationship_other",
            password="password123",
        )

        self.school = School.objects.create(
            name="Relationship Security University",
        )
        self.category = Category.objects.create(
            name="Relationship Security Category",
        )

        self.sender_business = BusinessProfile.objects.create(
            user=self.sender,
            name="Sender Business",
            category=self.category,
            school=self.school,
        )
        self.other_business = BusinessProfile.objects.create(
            user=self.other_user,
            name="Other Business",
            category=self.category,
            school=self.school,
        )

        self.product = Product.objects.create(
            business=self.sender_business,
            name="Original Product",
        )
        self.other_product = Product.objects.create(
            business=self.other_business,
            name="Other Product",
        )

        self.conversation = Conversation.objects.create()
        self.conversation.participants.add(
            self.sender,
            self.recipient,
        )

        self.other_conversation = Conversation.objects.create()
        self.other_conversation.participants.add(
            self.sender,
            self.other_user,
        )

        self.original_reply = Message.objects.create(
            conversation=self.conversation,
            sender=self.recipient,
            text="Original conversation reply",
        )

        self.other_reply = Message.objects.create(
            conversation=self.other_conversation,
            sender=self.other_user,
            text="Other conversation reply",
        )

        self.message = Message.objects.create(
            conversation=self.conversation,
            sender=self.sender,
            product=self.product,
            reply_to=self.original_reply,
            text="Original message",
        )

        self.client.force_authenticate(user=self.sender)

    def message_url(self):
        return f"/api/messages/{self.message.pk}/"

    def test_sender_cannot_change_message_conversation(self):
        response = self.client.patch(
            self.message_url(),
            {"conversation": self.other_conversation.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

        self.message.refresh_from_db()
        self.assertEqual(
            self.message.conversation_id,
            self.conversation.pk,
        )

    def test_sender_cannot_change_message_product(self):
        response = self.client.patch(
            self.message_url(),
            {"product": self.other_product.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

        self.message.refresh_from_db()
        self.assertEqual(
            self.message.product_id,
            self.product.pk,
        )

    def test_sender_cannot_change_message_reply_target(self):
        response = self.client.patch(
            self.message_url(),
            {"reply_to": self.other_reply.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 400)

        self.message.refresh_from_db()
        self.assertEqual(
            self.message.reply_to_id,
            self.original_reply.pk,
        )

    def test_another_participant_cannot_edit_sender_message(self):
        self.client.force_authenticate(user=self.recipient)

        response = self.client.patch(
            self.message_url(),
            {"text": "Unauthorized edit"},
            format="json",
        )

        self.assertEqual(response.status_code, 403)

        self.message.refresh_from_db()
        self.assertEqual(self.message.text, "Original message")

    def test_sender_can_edit_message_text(self):
        response = self.client.patch(
            self.message_url(),
            {"text": "Legitimate text edit"},
            format="json",
        )

        self.assertEqual(response.status_code, 200)

        self.message.refresh_from_db()
        self.assertEqual(self.message.text, "Legitimate text edit")

    def test_message_creation_accepts_valid_relationships(self):
        response = self.client.post(
            "/api/messages/",
            {
                "conversation": self.conversation.pk,
                "product": self.product.pk,
                "reply_to": self.original_reply.pk,
                "text": "A valid new message",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            201,
            response.data,
        )

        created_message = Message.objects.get(pk=response.data["id"])

        self.assertEqual(
            created_message.conversation_id,
            self.conversation.pk,
        )
        self.assertEqual(
            created_message.product_id,
            self.product.pk,
        )
        self.assertEqual(
            created_message.reply_to_id,
            self.original_reply.pk,
        )
        self.assertEqual(created_message.sender_id, self.sender.pk)


    def make_message_jpeg(self):
        buffer = BytesIO()
        Image.new("RGB", (10, 10), color="blue").save(
            buffer,
            format="JPEG",
        )
        return buffer.getvalue()

    def make_message_upload(self, filename="message.jpg"):
        return SimpleUploadedFile(
            filename,
            self.make_message_jpeg(),
            content_type="image/jpeg",
        )

    def create_attached_message(self, text="Message with attachment"):
        return Message.objects.create(
            conversation=self.conversation,
            sender=self.sender,
            text=text,
            attachment=self.make_message_upload(),
            attachment_type="photo",
        )

    def test_message_attachment_replacement_removes_old_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                message = self.create_attached_message()
                old_name = message.attachment.name
                storage = message.attachment.storage

                self.assertTrue(storage.exists(old_name))

                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.patch(
                        f"/api/messages/{message.pk}/",
                        {
                            "attachment_upload": self.make_message_upload(
                                "replacement.jpg"
                            ),
                        },
                        format="multipart",
                    )

                self.assertEqual(response.status_code, 200, response.data)

                message.refresh_from_db()
                new_name = message.attachment.name

                self.assertNotEqual(old_name, new_name)
                self.assertFalse(storage.exists(old_name))
                self.assertTrue(storage.exists(new_name))
                self.assertEqual(message.attachment_type, "photo")

    def test_failed_message_attachment_replacement_preserves_old_file(self):
        from users.serializers import MessageSerializer

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                message = self.create_attached_message()
                old_name = message.attachment.name
                storage = message.attachment.storage

                original_save = MessageSerializer.save

                def save_then_fail(serializer, *args, **kwargs):
                    original_save(serializer, *args, **kwargs)
                    raise RuntimeError("Simulated update failure")

                with patch.object(
                    MessageSerializer,
                    "save",
                    new=save_then_fail,
                ):
                    with self.assertRaises(RuntimeError):
                        self.client.patch(
                            f"/api/messages/{message.pk}/",
                            {
                                "attachment_upload": self.make_message_upload(
                                    "failed-replacement.jpg"
                                ),
                            },
                            format="multipart",
                        )

                message.refresh_from_db()

                self.assertEqual(message.attachment.name, old_name)
                self.assertTrue(storage.exists(old_name))

                stored_files = storage.listdir("message_attachments")[1]
                self.assertEqual(
                    stored_files,
                    [old_name.rsplit("/", 1)[-1]],
                    "The failed replacement must not leave an orphaned file.",
                )

    def test_clearing_message_attachment_removes_old_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                message = self.create_attached_message(
                    text="Keep this message text"
                )
                old_name = message.attachment.name
                storage = message.attachment.storage

                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.patch(
                        f"/api/messages/{message.pk}/",
                        {"attachment_upload": None},
                        format="json",
                    )

                self.assertEqual(response.status_code, 200, response.data)

                message.refresh_from_db()

                self.assertFalse(message.attachment)
                self.assertEqual(message.text, "Keep this message text")
                self.assertEqual(message.attachment_type, "")
                self.assertFalse(storage.exists(old_name))

    def test_deleting_message_removes_attachment_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                message = self.create_attached_message()
                message_id = message.pk
                attachment_name = message.attachment.name
                storage = message.attachment.storage

                self.assertTrue(storage.exists(attachment_name))

                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.delete(
                        f"/api/messages/{message_id}/"
                    )

                self.assertEqual(response.status_code, 204)
                self.assertFalse(
                    Message.objects.filter(pk=message_id).exists()
                )
                self.assertFalse(storage.exists(attachment_name))

    def test_shared_message_attachment_remains_until_last_reference(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                message = self.create_attached_message()
                attachment_name = message.attachment.name
                storage = message.attachment.storage

                shared_message = Message.objects.create(
                    conversation=self.conversation,
                    sender=self.sender,
                    text="Second reference to the same file",
                    attachment=attachment_name,
                    attachment_type="photo",
                )

                self.assertTrue(storage.exists(attachment_name))

                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.delete(
                        f"/api/messages/{message.pk}/"
                    )

                self.assertEqual(response.status_code, 204)
                self.assertTrue(
                    storage.exists(attachment_name),
                    "A shared attachment must remain while referenced.",
                )

                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.delete(
                        f"/api/messages/{shared_message.pk}/"
                    )

                self.assertEqual(response.status_code, 204)
                self.assertFalse(storage.exists(attachment_name))

    def test_notification_failure_rolls_back_message_and_attachment(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                initial_message_count = Message.objects.count()
                initial_notification_count = Notification.objects.count()

                with patch(
                    "users.views.create_notification",
                    side_effect=RuntimeError("Simulated notification failure"),
                ):
                    with self.assertRaises(RuntimeError):
                        self.client.post(
                            "/api/messages/",
                            {
                                "conversation": self.conversation.pk,
                                "text": "Message should roll back",
                                "attachment_upload": self.make_message_upload(
                                    "notification-failure.jpg"
                                ),
                            },
                            format="multipart",
                        )

                self.assertEqual(
                    Message.objects.count(),
                    initial_message_count,
                )
                self.assertEqual(
                    Notification.objects.count(),
                    initial_notification_count,
                )

                storage = Message._meta.get_field("attachment").storage
                stored_files = storage.listdir("message_attachments")[1]

                self.assertEqual(
                    stored_files,
                    [],
                    "Failed creation must not leave an uploaded attachment.",
                )

class MessageAttachmentValidationTest(APITestCase):

    @classmethod
    def setUpTestData(cls):
        cls.mp4_content = cls.make_video("mp4", "libx264")
        cls.mov_content = cls.make_video("mov", "libx264")
        cls.webm_content = cls.make_video("webm", "libvpx")

    @classmethod
    def make_video(cls, container_format, codec):
        buffer = BytesIO()

        with av.open(buffer, mode="w", format=container_format) as output:
            stream = output.add_stream(codec, rate=2)
            stream.width = 32
            stream.height = 32
            stream.pix_fmt = "yuv420p"

            for _ in range(3):
                frame = av.VideoFrame(32, 32, "yuv420p")
                for packet in stream.encode(frame):
                    output.mux(packet)

            for packet in stream.encode(None):
                output.mux(packet)

        return buffer.getvalue()

    def setUp(self):
        self.sender = User.objects.create_user(
            username="message_validation_sender",
            password="password123",
        )
        self.conversation = Conversation.objects.create()
        self.conversation.participants.add(self.sender)

    def validate_upload(self, filename, content, attachment_type):
        uploaded_file = SimpleUploadedFile(
            filename,
            content,
            content_type="application/octet-stream",
        )

        serializer = MessageSerializer(
            data={
                "conversation": self.conversation.pk,
                "text": "",
                "attachment_upload": uploaded_file,
                "attachment_type": attachment_type,
            }
        )

        return serializer

    def make_jpeg(self):
        buffer = BytesIO()
        Image.new("RGB", (10, 10), color="red").save(
            buffer,
            format="JPEG",
        )
        return buffer.getvalue()

    def test_valid_jpeg_photo_is_accepted(self):
        serializer = self.validate_upload(
            "photo.jpg",
            self.make_jpeg(),
            "photo",
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["attachment_type"], "photo")

    def test_corrupted_photo_is_rejected(self):
        serializer = self.validate_upload(
            "photo.jpg",
            b"this is not an image",
            "photo",
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("attachment", serializer.errors)

    def test_photo_extension_must_match_actual_format(self):
        serializer = self.validate_upload(
            "photo.png",
            self.make_jpeg(),
            "photo",
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("attachment", serializer.errors)

    def test_valid_mp4_video_is_accepted(self):
        serializer = self.validate_upload(
            "video.mp4",
            self.mp4_content,
            "video",
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["attachment_type"], "video")

    def test_valid_mov_video_is_accepted(self):
        serializer = self.validate_upload(
            "video.mov",
            self.mov_content,
            "video",
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_valid_webm_video_is_accepted(self):
        serializer = self.validate_upload(
            "video.webm",
            self.webm_content,
            "video",
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_matroska_document_disguised_as_webm_is_rejected(self):
        matroska_content = (
            b"\x1a\x45\xdf\xa3"
            b"\x87"
            b"\x42\x82\x88matroska"
        )
        serializer = self.validate_upload(
            "video.webm",
            matroska_content,
            "video",
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("attachment", serializer.errors)

    def test_corrupted_mp4_is_rejected(self):
        serializer = self.validate_upload(
            "video.mp4",
            b"this is not a video",
            "video",
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("attachment", serializer.errors)

    def test_mp4_without_decodable_frames_is_rejected(self):
        serializer = self.validate_upload(
            "video.mp4",
            self.mp4_content[:-100],
            "video",
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("attachment", serializer.errors)

    def test_jpeg_disguised_as_mp4_is_rejected(self):
        serializer = self.validate_upload(
            "video.mp4",
            self.make_jpeg(),
            "video",
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("attachment", serializer.errors)

    def test_unsupported_attachment_extension_is_rejected(self):
        serializer = self.validate_upload(
            "document.pdf",
            b"%PDF-1.7",
            "photo",
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("attachment", serializer.errors)

    def test_attachment_type_mismatch_is_rejected(self):
        serializer = self.validate_upload(
            "photo.jpg",
            self.make_jpeg(),
            "video",
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("attachment_type", serializer.errors)

    def test_attachments_over_50_mb_are_rejected(self):
        oversized_content = b"x" * (50 * 1024 * 1024 + 1)

        serializer = self.validate_upload(
            "large.jpg",
            oversized_content,
            "photo",
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("attachment", serializer.errors)

    def test_text_only_message_is_accepted(self):
        serializer = MessageSerializer(
            data={
                "conversation": self.conversation.pk,
                "text": "Hello there",
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_empty_message_without_attachment_is_rejected(self):
        serializer = MessageSerializer(
            data={
                "conversation": self.conversation.pk,
                "text": "",
            }
        )

        self.assertFalse(serializer.is_valid())

class PrivateMessageAttachmentMediaAccessTest(APITestCase):

    def setUp(self):
        self.owner = User.objects.create_user(
            username="private_attachment_owner",
            password="password123",
        )
        self.participant = User.objects.create_user(
            username="private_attachment_participant",
            password="password123",
        )
        self.outsider = User.objects.create_user(
            username="private_attachment_outsider",
            password="password123",
        )

        self.conversation = Conversation.objects.create()
        self.conversation.participants.add(
            self.owner,
            self.participant,
        )

    def create_message_with_attachment(self, media_root):
        from pathlib import Path

        attachment_path = (
            Path(media_root)
            / "message_attachments"
            / "private-test.txt"
        )
        attachment_path.parent.mkdir(parents=True, exist_ok=True)
        attachment_path.write_bytes(b"private message attachment")

        return Message.objects.create(
            conversation=self.conversation,
            sender=self.owner,
            text="Attachment test",
            attachment="message_attachments/private-test.txt",
        )

    def test_public_media_route_cannot_serve_message_attachments(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                message = self.create_message_with_attachment(media_root)
                public_url = f"/media/{message.attachment.name}"

                # Anonymous requests must not bypass the private API route.
                anonymous_response = self.client.get(public_url)
                self.assertEqual(
                    anonymous_response.status_code,
                    status.HTTP_404_NOT_FOUND,
                )

                # Authentication must not make the public route accessible.
                self.client.force_authenticate(user=self.owner)
                authenticated_response = self.client.get(public_url)
                self.assertEqual(
                    authenticated_response.status_code,
                    status.HTTP_404_NOT_FOUND,
                )

    def test_anonymous_user_cannot_download_message_attachment(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                message = self.create_message_with_attachment(media_root)

                response = self.client.get(
                    f"/api/messages/{message.pk}/attachment/"
                )

                self.assertIn(
                    response.status_code,
                    [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN],
                )

    def test_conversation_participant_can_download_message_attachment(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                message = self.create_message_with_attachment(media_root)
                self.client.force_authenticate(user=self.participant)

                response = self.client.get(
                    f"/api/messages/{message.pk}/attachment/"
                )

                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(
                    b"".join(response.streaming_content),
                    b"private message attachment",
                )

    def test_nonparticipant_cannot_download_message_attachment(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                message = self.create_message_with_attachment(media_root)
                self.client.force_authenticate(user=self.outsider)

                response = self.client.get(
                    f"/api/messages/{message.pk}/attachment/"
                )

                self.assertEqual(
                    response.status_code,
                    status.HTTP_404_NOT_FOUND,
                )

    def test_public_listing_images_remain_accessible(self):
        from pathlib import Path

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                image_path = (
                    Path(media_root)
                    / "listing_images"
                    / "public-test.png"
                )
                image_path.parent.mkdir(parents=True, exist_ok=True)
                image_path.write_bytes(b"public listing image")

                response = self.client.get(
                    "/media/listing_images/public-test.png"
                )

                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(
                    b"".join(response.streaming_content),
                    b"public listing image",
                )



class PasswordRecoveryAccessAPITest(APITestCase):

    def setUp(self):
        self.request_url = "/api/auth/password-reset/"
        self.confirm_url = "/api/auth/password-reset/confirm/"

        self.student = User.objects.create_user(
            username="recovery_student",
            email="recovery_student@example.com",
            password="OldStudentPassword123!",
        )

        self.admin = User.objects.create_user(
            username="recovery_admin",
            email="recovery_admin@example.com",
            password="OldAdminPassword123!",
            is_staff=True,
        )

        self.admin_profile = AdminProfile.objects.create(
            user=self.admin,
            role=AdminProfile.SUPER_ADMIN,
            is_active=True,
        )

        self.inactive_admin = User.objects.create_user(
            username="inactive_recovery_admin",
            email="inactive_admin@example.com",
            password="OldAdminPassword123!",
            is_staff=True,
        )

        AdminProfile.objects.create(
            user=self.inactive_admin,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=False,
        )

        self.inactive_student = User.objects.create_user(
            username="inactive_recovery_student",
            email="inactive_student@example.com",
            password="OldStudentPassword123!",
            is_active=False,
        )

    def request_code(self, email):
        return self.client.post(
            self.request_url,
            {"email": email},
            format="json",
        )

    def confirm_code(self, email, code="123456"):
        return self.client.post(
            self.confirm_url,
            {
                "email": email,
                "code": code,
                "new_password": "NewSecurePassword!2026",
            },
            format="json",
        )

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=True)
    def test_active_student_can_request_and_complete_password_recovery(self):
        with (
            patch("users.views._create_email_code", return_value="123456"),
            patch("users.views._send_short_email", return_value=True),
        ):
            request_response = self.request_code(self.student.email)

        self.assertEqual(request_response.status_code, status.HTTP_200_OK)

        self.assertTrue(
            AccountRecoveryCode.objects.filter(user=self.student).exists()
        )

        response = self.confirm_code(self.student.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.student.refresh_from_db()
        self.assertTrue(
            self.student.check_password("NewSecurePassword!2026")
        )

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=True)
    def test_active_super_admin_can_request_and_complete_password_recovery(self):
        token = Token.objects.create(user=self.admin)

        with (
            patch("users.views._create_email_code", return_value="123456"),
            patch("users.views._send_short_email", return_value=True),
        ):
            request_response = self.request_code(self.admin.email)

        self.assertEqual(request_response.status_code, status.HTTP_200_OK)

        self.assertTrue(
            AccountRecoveryCode.objects.filter(user=self.admin).exists()
        )

        response = self.confirm_code(self.admin.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.admin.refresh_from_db()
        self.assertTrue(
            self.admin.check_password("NewSecurePassword!2026")
        )

        self.assertFalse(
            Token.objects.filter(pk=token.pk).exists()
        )

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=True)
    def test_inactive_student_cannot_request_password_recovery(self):
        response = self.request_code(self.inactive_student.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.assertFalse(
            AccountRecoveryCode.objects.filter(
                user=self.inactive_student
            ).exists()
        )

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=True)
    def test_inactive_admin_profile_can_request_password_recovery(self):
        with (
            patch("users.views._create_email_code", return_value="123456"),
            patch("users.views._send_short_email", return_value=True),
        ):
            response = self.request_code(self.inactive_admin.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.assertTrue(
            AccountRecoveryCode.objects.filter(
                user=self.inactive_admin
            ).exists()
        )

    def test_inactive_admin_profile_can_confirm_existing_recovery_code(self):
        from django.contrib.auth.hashers import make_password
        from django.utils import timezone
        from datetime import timedelta

        AccountRecoveryCode.objects.create(
            user=self.admin,
            code_hash=make_password("123456"),
            expires_at=timezone.now() + timedelta(minutes=10),
            last_sent_at=timezone.now(),
        )

        self.admin_profile.is_active = False
        self.admin_profile.save(update_fields=["is_active"])

        response = self.confirm_code(self.admin.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.admin.refresh_from_db()
        self.assertTrue(
            self.admin.check_password("NewSecurePassword!2026")
        )

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=True)
    def test_staff_without_admin_profile_cannot_request_recovery(self):
        staff_user = User.objects.create_user(
            username="recovery_staff_without_profile",
            email="recovery_staff@example.com",
            password="OldStaffPassword123!",
            is_staff=True,
        )

        response = self.request_code(staff_user.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(
            AccountRecoveryCode.objects.filter(user=staff_user).exists()
        )

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=True)
    def test_superuser_without_admin_profile_cannot_request_recovery(self):
        superuser = User.objects.create_superuser(
            username="recovery_superuser_without_profile",
            email="recovery_superuser@example.com",
            password="OldSuperuserPassword123!",
        )

        response = self.request_code(superuser.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(
            AccountRecoveryCode.objects.filter(user=superuser).exists()
        )

    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=True)
    def test_admin_with_invalid_role_can_request_recovery_as_ordinary_user(self):
        invalid_admin = User.objects.create_user(
            username="recovery_invalid_role",
            email="recovery_invalid_role@example.com",
            password="OldInvalidAdminPassword123!",
            is_staff=True,
        )

        AdminProfile.objects.create(
            user=invalid_admin,
            role="invalid_role",
            is_active=True,
        )

        with (
            patch("users.views._create_email_code", return_value="123456"),
            patch("users.views._send_short_email", return_value=True),
        ):
            response = self.request_code(invalid_admin.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            AccountRecoveryCode.objects.filter(user=invalid_admin).exists()
        )
    @override_settings(EMAIL_NOTIFICATIONS_ENABLED=True)
    def test_active_school_admin_can_request_and_complete_password_recovery(self):
        school_admin = User.objects.create_user(
            username="recovery_school_admin",
            email="recovery_school_admin@example.com",
            password="OldSchoolAdminPassword123!",
            is_staff=True,
        )

        AdminProfile.objects.create(
            user=school_admin,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=True,
        )

        with (
            patch("users.views._create_email_code", return_value="123456"),
            patch("users.views._send_short_email", return_value=True),
        ):
            request_response = self.request_code(school_admin.email)

        self.assertEqual(request_response.status_code, status.HTTP_200_OK)

        response = self.confirm_code(school_admin.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        school_admin.refresh_from_db()
        self.assertTrue(
            school_admin.check_password("NewSecurePassword!2026")
        )

    def test_expired_recovery_code_is_rejected_and_deleted(self):
        from django.contrib.auth.hashers import make_password
        from django.utils import timezone
        from datetime import timedelta

        recovery = AccountRecoveryCode.objects.create(
            user=self.student,
            code_hash=make_password("123456"),
            expires_at=timezone.now() - timedelta(seconds=1),
            last_sent_at=timezone.now() - timedelta(minutes=11),
        )

        response = self.confirm_code(self.student.email)

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertFalse(
            AccountRecoveryCode.objects.filter(pk=recovery.pk).exists()
        )

        self.student.refresh_from_db()
        self.assertTrue(
            self.student.check_password("OldStudentPassword123!")
        )

    def test_recovery_code_with_five_failed_attempts_is_rejected_and_deleted(self):
        from django.contrib.auth.hashers import make_password
        from django.utils import timezone
        from datetime import timedelta

        recovery = AccountRecoveryCode.objects.create(
            user=self.student,
            code_hash=make_password("123456"),
            expires_at=timezone.now() + timedelta(minutes=10),
            last_sent_at=timezone.now(),
            attempts=5,
        )

        response = self.confirm_code(self.student.email)

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertFalse(
            AccountRecoveryCode.objects.filter(pk=recovery.pk).exists()
        )

        self.student.refresh_from_db()
        self.assertTrue(
            self.student.check_password("OldStudentPassword123!")
        )
    def test_unknown_email_receives_generic_recovery_response(self):
        response = self.request_code("unknown@example.com")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data["detail"],
            "If an account uses that email, a password reset code "
            "will be sent shortly.",
        )




class NotificationAccessAPITest(APITestCase):

    def setUp(self):
        self.first_user = User.objects.create_user(
            username="notification_first",
            password="password123",
        )

        self.second_user = User.objects.create_user(
            username="notification_second",
            password="password123",
        )

        self.sender = User.objects.create_user(
            username="notification_sender",
            password="password123",
        )

        self.first_notification = Notification.objects.create(
            recipient=self.first_user,
            sender=self.sender,
            notification_type="message",
            message="First user's notification",
        )

        self.second_notification = Notification.objects.create(
            recipient=self.second_user,
            sender=self.sender,
            notification_type="message",
            message="Second user's notification",
        )

        self.notifications_url = "/api/notifications/"

    def test_user_can_only_list_their_own_notifications(self):
        self.client.force_authenticate(user=self.first_user)

        response = self.client.get(self.notifications_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        returned_ids = [
            item["id"] for item in response.data["results"]
        ]

        self.assertIn(self.first_notification.id, returned_ids)
        self.assertNotIn(self.second_notification.id, returned_ids)

    def test_user_can_mark_their_own_notification_as_read(self):
        self.client.force_authenticate(user=self.first_user)

        response = self.client.patch(
            f"{self.notifications_url}{self.first_notification.id}/",
            {"is_read": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.first_notification.refresh_from_db()
        self.assertTrue(self.first_notification.is_read)

    def test_user_cannot_access_another_users_notification(self):
        self.client.force_authenticate(user=self.first_user)

        response = self.client.get(
            f"{self.notifications_url}{self.second_notification.id}/"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_user_cannot_modify_another_users_notification(self):
        self.client.force_authenticate(user=self.first_user)

        response = self.client.patch(
            f"{self.notifications_url}{self.second_notification.id}/",
            {"is_read": True},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

        self.second_notification.refresh_from_db()
        self.assertFalse(self.second_notification.is_read)

    def test_notification_creation_is_disabled(self):
        self.client.force_authenticate(user=self.first_user)

        response = self.client.post(
            self.notifications_url,
            {
                "recipient": self.first_user.id,
                "sender": self.sender.id,
                "notification_type": "message",
                "message": "Unexpected notification",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def test_notification_full_update_is_disabled(self):
        self.client.force_authenticate(user=self.first_user)

        response = self.client.put(
            f"{self.notifications_url}{self.first_notification.id}/",
            {"is_read": True},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )

        self.first_notification.refresh_from_db()
        self.assertFalse(self.first_notification.is_read)
    def test_notification_deletion_is_disabled(self):
        self.client.force_authenticate(user=self.first_user)

        response = self.client.delete(
            f"{self.notifications_url}{self.first_notification.id}/"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )


class BusinessSuspensionLegacyImportMigrationTest(TransactionTestCase):
    migrate_from = [
        ("users", "0045_active_super_admin_only"),
    ]
    migrate_to = [
        ("users", "0046_businesssuspension_is_legacy_import"),
    ]

    legacy_marker = (
        "Legacy suspension imported during moderation audit rollout; "
        "the original reason and administrator were not recorded."
    )

    def setUp(self):
        super().setUp()
        self._migration_moved_back = False

        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        self._migration_moved_back = True

        try:
            old_apps = executor.loader.project_state(
                self.migrate_from
            ).apps
            HistoricalSuspension = old_apps.get_model(
                "users",
                "BusinessSuspension",
            )

            original_suspended_at = datetime(
                2020, 1, 2, 3, 4, 5, tzinfo=timezone.utc
            )
            original_unsuspended_at = datetime(
                2020, 2, 3, 4, 5, 6, tzinfo=timezone.utc
            )

            self.active_legacy_id = (
                HistoricalSuspension.objects.using("default").create(
                    business_name="Legacy Active Business",
                    school_name="",
                    reason=self.legacy_marker,
                    suspended_at=original_suspended_at,
                ).pk
            )

            self.closed_legacy_id = (
                HistoricalSuspension.objects.using("default").create(
                    business_name="Legacy Closed Business",
                    school_name="",
                    reason=self.legacy_marker,
                    suspended_at=original_suspended_at,
                    unsuspended_at=original_unsuspended_at,
                    unsuspension_reason="Historical unsuspension",
                ).pk
            )

            self.normal_id = (
                HistoricalSuspension.objects.using("default").create(
                    business_name="Ordinary Business",
                    school_name="",
                    reason="Suspended after the audit system was introduced.",
                    suspended_at=original_suspended_at,
                ).pk
            )

            MigrationExecutor(connection).migrate(self.migrate_to)

        except Exception:
            MigrationExecutor(connection).migrate(self.migrate_to)
            self._migration_moved_back = False
            raise

    def tearDown(self):
        try:
            if self._migration_moved_back:
                MigrationExecutor(connection).migrate(self.migrate_to)
                self._migration_moved_back = False
        finally:
            super().tearDown()

    def test_0046_marks_legacy_rows_and_clears_unknown_timestamps(self):
        apps = MigrationExecutor(connection).loader.project_state(
            self.migrate_to
        ).apps
        BusinessSuspension = apps.get_model(
            "users",
            "BusinessSuspension",
        )

        active_legacy = BusinessSuspension.objects.get(
            pk=self.active_legacy_id
        )
        self.assertTrue(active_legacy.is_legacy_import)
        self.assertIsNone(active_legacy.suspended_at)
        self.assertFalse(active_legacy.is_reconciled)
        self.assertEqual(active_legacy.reason, self.legacy_marker)

        closed_legacy = BusinessSuspension.objects.get(
            pk=self.closed_legacy_id
        )
        self.assertTrue(closed_legacy.is_legacy_import)
        self.assertIsNone(closed_legacy.suspended_at)
        self.assertFalse(closed_legacy.is_reconciled)
        self.assertIsNotNone(closed_legacy.unsuspended_at)
        self.assertEqual(
            closed_legacy.unsuspension_reason,
            "Historical unsuspension",
        )

        ordinary = BusinessSuspension.objects.get(
            pk=self.normal_id
        )
        self.assertFalse(ordinary.is_legacy_import)
        self.assertFalse(ordinary.is_reconciled)
        self.assertIsNotNone(ordinary.suspended_at)
        self.assertEqual(
            ordinary.reason,
            "Suspended after the audit system was introduced.",
        )
