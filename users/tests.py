from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import override_settings
from PIL import Image
from unittest.mock import patch
from rest_framework import status
from rest_framework.test import APITestCase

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
