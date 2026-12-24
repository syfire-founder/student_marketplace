from io import BytesIO
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import (
    IntegrityError,
    transaction,
    connection,
    close_old_connections,
)
from django.test import override_settings, TransactionTestCase
from PIL import Image
from unittest.mock import patch
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from .models import (
    BusinessProfile,
    Category,
    Conversation,
    ConversationPair,
    Product,
    School,
    Report,
    ListingImage,
    Message,
    Notification,
    AdminProfile,
    AdminSchoolAssignment,
    BusinessSuspension,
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

        # Generate a valid PNG image in memory.
        image_buffer = BytesIO()
        Image.new("RGB", (10, 10), color="white").save(
            image_buffer,
            format="PNG",
        )
        image_buffer.seek(0)

        uploaded_image = SimpleUploadedFile(
            "phone.png",
            image_buffer.read(),
            content_type="image/png",
        )

        data = {
            "name": "Phone",
            "description": "A test phone listing.",
            "price": 500,
            "category": self.category.id,
            "images": uploaded_image,
        }

        response = self.client.post(
            self.products_url,
            data,
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )
        self.assertEqual(Product.objects.count(), 3)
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

                self.assertEqual(
                    create_count["value"],
                    2,
                    "The test must successfully attempt the first image and fail on the second.",
                )

                self.assertFalse(
                    Product.objects.filter(name="Rollback Phone").exists(),
                    "The product must be rolled back when an image creation fails.",
                )

                self.assertFalse(
                    ListingImage.objects.filter(
                        product__name="Rollback Phone"
                    ).exists(),
                    "No image records should remain for the failed product.",
                )

                self.assertFalse(
                    storage.exists("listing_images/rollback-first.png"),
                    "The first uploaded image must be deleted after rollback.",
                )

                self.assertFalse(
                    storage.exists("listing_images/rollback-second.png"),
                    "The second image must not leave a physical file behind.",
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
            {
                "report_type": Report.PRODUCT,
                "business": self.business,
            },
            {
                "report_type": Report.BUSINESS,
                "product": self.product,
            },
            {
                "report_type": Report.PRODUCT,
            },
            {
                "report_type": Report.BUSINESS,
            },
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
        inactive_admin = self.create_admin(
            "permissions_inactive_regular_login",
            AdminProfile.SUPER_ADMIN,
            is_active=False,
        )

        response = self.client.post(
            self.regular_login_url,
            {
                "username": inactive_admin.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn("token", response.data)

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
        inactive_admin = self.create_admin(
            "permissions_inactive_admin",
            AdminProfile.SUPER_ADMIN,
            is_active=False,
        )

        response = self.client.post(
            self.admin_login_url,
            {
                "username": inactive_admin.username,
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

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
        inactive_admin = self.create_admin(
            "permissions_inactive_session",
            AdminProfile.SUPER_ADMIN,
            is_active=False,
        )
        self.client.force_authenticate(user=inactive_admin)

        response = self.client.get(self.session_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertNotIn("is_admin", response.data)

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

    def authenticate_as(self, user):
        self.client.force_authenticate(user=user)

    def create_inactive_super_admin(self, username):
        user = User.objects.create_user(
            username=username,
            password="StrongTestPassword!987",
            is_staff=True,
            is_active=True,
        )

        profile = AdminProfile.objects.create(
            user=user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=False,
        )

        return user, profile

    def test_super_admin_can_transfer_role_to_inactive_super_admin(self):
        target_user, target_profile = self.create_inactive_super_admin(
            "transfer_target"
        )

        self.authenticate_as(self.super_user)

        response = self.client.post(
            f"{self.url}{target_profile.id}/transfer-super-admin/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.super_profile.refresh_from_db()
        target_profile.refresh_from_db()
        self.super_user.refresh_from_db()
        target_user.refresh_from_db()

        self.assertFalse(self.super_profile.is_active)
        self.assertTrue(target_profile.is_active)

        self.assertTrue(self.super_user.is_active)
        self.assertTrue(target_user.is_active)

        self.assertEqual(
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN,
                is_active=True,
            ).count(),
            1,
        )
        # The former Super Admin must immediately lose admin access.
        self.authenticate_as(self.super_user)

        old_admin_response = self.client.get(self.url)

        self.assertEqual(
            old_admin_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # The new Super Admin must have admin access.
        self.authenticate_as(target_user)

        new_admin_response = self.client.get(self.url)

        self.assertEqual(
            new_admin_response.status_code,
            status.HTTP_200_OK,
        )

    def test_super_admin_cannot_transfer_role_to_school_admin(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            f"{self.url}{self.school_admin_profile.id}/transfer-super-admin/",
            {},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.super_profile.refresh_from_db()
        self.school_admin_profile.refresh_from_db()

        self.assertTrue(self.super_profile.is_active)
        self.assertEqual(
            self.school_admin_profile.role,
            AdminProfile.SCHOOL_ADMIN,
        )

    def test_school_admin_cannot_transfer_super_admin_role(self):
        target_user, target_profile = self.create_inactive_super_admin(
            "unauthorized_transfer_target"
        )

        self.authenticate_as(self.school_admin_user)

        response = self.client.post(
            f"{self.url}{target_profile.id}/transfer-super-admin/",
            {},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.super_profile.refresh_from_db()
        target_profile.refresh_from_db()

        self.assertTrue(self.super_profile.is_active)
        self.assertFalse(target_profile.is_active)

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

    def test_super_admin_cannot_create_another_active_super_admin(self):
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
            AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN,
                is_active=True,
            ).count(),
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

    def test_school_admin_cannot_be_promoted_while_another_super_admin_is_active(self):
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
        self.assertEqual(self.school_admin_profile.schools.count(), 1)
        self.assertTrue(self.school_admin_user.is_active)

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

    def test_deactivation_disables_admin_profile_but_preserves_user(self):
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

    def test_reactivation_does_not_reactivate_disabled_user(self):
        self.school_admin_profile.is_active = False
        self.school_admin_profile.save()
        self.school_admin_user.is_active = False
        self.school_admin_user.save()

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
        self.assertFalse(self.school_admin_user.is_active)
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
        self.assertFalse(
            User.objects.filter(pk=self.school_admin_user.pk).exists()
        )
        self.assertFalse(
            AdminProfile.objects.filter(pk=self.school_admin_profile.pk).exists()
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

        response = self.client.patch(
            f"{self.url}{self.school_admin_profile.id}/",
            {"is_superuser": True},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("is_superuser", response.data)

        self.school_admin_user.refresh_from_db()
        self.assertFalse(self.school_admin_user.is_superuser)
    def test_inactive_admin_profile_can_have_active_user(self):
        self.authenticate_as(self.super_user)

        response = self.client.post(
            self.url,
            {
                "username": "inactive_profile_admin",
                "password": "AnotherStrongPassword!987",
                "role": AdminProfile.SUPER_ADMIN,
                "is_active": False,
                "school_ids": [],
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            msg=str(response.data),
        )
        new_user = User.objects.get(username="inactive_profile_admin")
        new_profile = AdminProfile.objects.get(user=new_user)

        self.assertTrue(new_user.is_active)
        self.assertFalse(new_profile.is_active)
        self.assertFalse(new_user.is_superuser)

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
                # Give each worker its own PostgreSQL connection.
                connection.ensure_connection()

                # Prevent a locking defect from hanging the test indefinitely.
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout TO '10s'")

                client = APIClient()
                client.credentials(
                    HTTP_AUTHORIZATION=f"Token {token.key}"
                )

                # Start both requests as close together as possible.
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

        # Exactly one transfer must succeed.
        self.assertEqual(
            results.count(status.HTTP_200_OK),
            1,
            msg=f"Expected exactly one successful transfer; got {results}",
        )

        # The competing request must be rejected.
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

        # Exactly one of the two target profiles must now be active.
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

        # The original account must remain active; transferring the role
        # must not deactivate the underlying User account.
        self.assertTrue(current_user.is_active)


class BusinessModerationAPITest(APITestCase):

    def setUp(self):
        self.school_a = School.objects.create(name="Moderation University A")
        self.school_b = School.objects.create(name="Moderation University B")
        self.category = Category.objects.create(name="Moderation Category")

        self.super_admin = User.objects.create_user(
            username="moderation_super_admin",
            password="TestPassword123!",
        )
        AdminProfile.objects.create(
            user=self.super_admin,
            role=AdminProfile.SUPER_ADMIN,
        )

        self.school_admin = User.objects.create_user(
            username="moderation_school_admin",
            password="TestPassword123!",
        )
        school_profile = AdminProfile.objects.create(
            user=self.school_admin,
            role=AdminProfile.SCHOOL_ADMIN,
        )
        school_profile.schools.add(self.school_a)

        self.regular_user = User.objects.create_user(
            username="moderation_regular_user",
            password="TestPassword123!",
        )
        self.owner_a = User.objects.create_user(
            username="moderation_owner_a",
            password="TestPassword123!",
        )
        self.owner_b = User.objects.create_user(
            username="moderation_owner_b",
            password="TestPassword123!",
        )
        self.reporter = User.objects.create_user(
            username="moderation_reporter",
            password="TestPassword123!",
        )

        self.business_a = BusinessProfile.objects.create(
            user=self.owner_a,
            name="Business A",
            category=self.category,
            school=self.school_a,
        )
        self.business_b = BusinessProfile.objects.create(
            user=self.owner_b,
            name="Business B",
            category=self.category,
            school=self.school_b,
        )

        self.product_a = Product.objects.create(
            business=self.business_a,
            name="Product A",
        )

        self.base_url = "/api/business-moderation/"

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def test_super_admin_can_list_businesses_across_schools(self):
        self.authenticate(self.super_admin)

        response = self.client.get(self.base_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned_ids = {item["id"] for item in response.data}
        self.assertIn(self.business_a.id, returned_ids)
        self.assertIn(self.business_b.id, returned_ids)

    def test_school_admin_only_sees_assigned_school_businesses(self):
        self.authenticate(self.school_admin)

        response = self.client.get(self.base_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned_ids = {item["id"] for item in response.data}
        self.assertIn(self.business_a.id, returned_ids)
        self.assertNotIn(self.business_b.id, returned_ids)

    def test_school_admin_cannot_retrieve_other_school_business(self):
        self.authenticate(self.school_admin)

        response = self.client.get(
            f"{self.base_url}{self.business_b.id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_regular_user_cannot_access_moderation(self):
        self.authenticate(self.regular_user)

        response = self.client.get(self.base_url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    @patch("users.views._send_inbox_message", return_value=True)
    def test_suspend_creates_audit_and_actions_only_pending_reports(
        self,
        mock_message,
    ):
        business_report = Report.objects.create(
            reporter=self.reporter,
            report_type=Report.BUSINESS,
            business=self.business_a,
            reason="Business report",
        )
        product_report = Report.objects.create(
            reporter=self.reporter,
            report_type=Report.PRODUCT,
            product=self.product_a,
            reason="Product report",
        )
        reviewed_report = Report.objects.create(
            reporter=self.reporter,
            report_type=Report.BUSINESS,
            business=self.business_a,
            reason="Previously reviewed report",
            review_status=Report.REVIEWED,
            reviewed_by=self.super_admin,
        )

        self.authenticate(self.super_admin)

        response = self.client.post(
            f"{self.base_url}{self.business_a.id}/suspend/",
            {"reason": "Policy violation"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.business_a.refresh_from_db()
        business_report.refresh_from_db()
        product_report.refresh_from_db()
        reviewed_report.refresh_from_db()

        self.assertTrue(self.business_a.is_suspended)
        self.assertEqual(business_report.review_status, Report.ACTION_TAKEN)
        self.assertEqual(product_report.review_status, Report.ACTION_TAKEN)
        self.assertEqual(reviewed_report.review_status, Report.REVIEWED)

        self.assertEqual(response.data["pending_reports_actioned"], 2)
        self.assertEqual(
            BusinessSuspension.objects.filter(
                business=self.business_a,
                unsuspended_at__isnull=True,
            ).count(),
            1,
        )
        self.assertEqual(mock_message.call_count, 2)

    @patch("users.views._send_inbox_message", return_value=True)
    def test_repeated_suspend_does_not_create_duplicate_audit(
        self,
        mock_message,
    ):
        self.authenticate(self.super_admin)
        url = f"{self.base_url}{self.business_a.id}/suspend/"

        first_response = self.client.post(
            url,
            {"reason": "Policy violation"},
            format="json",
        )
        second_response = self.client.post(
            url,
            {"reason": "Repeated request"},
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
        self.assertEqual(mock_message.call_count, 1)

    @patch("users.views._send_inbox_message", return_value=True)
    def test_unsuspend_closes_audit_and_restores_business(
        self,
        mock_message,
    ):
        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])

        suspension = BusinessSuspension.objects.create(
            business=self.business_a,
            business_name=self.business_a.name,
            school=self.school_a,
            school_name=self.school_a.name,
            suspended_by=self.super_admin,
            reason="Original suspension",
        )

        self.authenticate(self.super_admin)

        response = self.client.post(
            f"{self.base_url}{self.business_a.id}/unsuspend/",
            {"unsuspension_reason": "Issue resolved"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.business_a.refresh_from_db()
        suspension.refresh_from_db()

        self.assertFalse(self.business_a.is_suspended)
        self.assertIsNotNone(suspension.unsuspended_at)
        self.assertEqual(suspension.unsuspended_by, self.super_admin)
        self.assertEqual(
            suspension.unsuspension_reason,
            "Issue resolved",
        )
        mock_message.assert_called_once()

    def test_super_admin_can_reconcile_missing_suspension_history(self):
        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])

        self.authenticate(self.super_admin)

        response = self.client.post(
            f"{self.base_url}{self.business_a.id}/reconcile-suspension/",
            {"reconciliation_note": "Historical suspension verified"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        suspension = BusinessSuspension.objects.get(
            business=self.business_a,
        )

        self.assertTrue(suspension.is_reconciled)
        self.assertEqual(suspension.reconciled_by, self.super_admin)
        self.assertEqual(
            suspension.reconciliation_note,
            "Historical suspension verified",
        )
        self.assertIsNone(suspension.suspended_by)
        self.assertIsNone(suspension.suspended_at)

    def test_school_admin_cannot_reconcile_suspension_history(self):
        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])

        self.authenticate(self.school_admin)

        response = self.client.post(
            f"{self.base_url}{self.business_a.id}/reconcile-suspension/",
            {"reconciliation_note": "Attempted reconciliation"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(
            BusinessSuspension.objects.filter(
                business=self.business_a,
            ).exists()
        )

    def test_reconciliation_rejects_existing_active_audit(self):
        self.business_a.is_suspended = True
        self.business_a.save(update_fields=["is_suspended"])

        BusinessSuspension.objects.create(
            business=self.business_a,
            business_name=self.business_a.name,
            school=self.school_a,
            school_name=self.school_a.name,
            suspended_by=self.super_admin,
            reason="Existing suspension",
        )

        self.authenticate(self.super_admin)

        response = self.client.post(
            f"{self.base_url}{self.business_a.id}/reconcile-suspension/",
            {"reconciliation_note": "Unnecessary reconciliation"},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            BusinessSuspension.objects.filter(
                business=self.business_a,
            ).count(),
            1,
        )
