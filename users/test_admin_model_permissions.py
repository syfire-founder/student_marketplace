from django.contrib import admin
from django.contrib.auth.models import Group, User
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from rest_framework.authtoken.models import TokenProxy

from users.models import (
    AdminProfile,
    BusinessProfile,
    BusinessFollow,
    CampusLocation,
    Category,
    Product,
    ProductFavorite,
    School,
)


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
class DjangoAdminModelPermissionTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

        self.school_a = School.objects.create(name="Admin Test School A")
        self.school_b = School.objects.create(name="Admin Test School B")

        self.category = Category.objects.create(name="Admin Test Category")

        self.location_a = CampusLocation.objects.create(
            school=self.school_a,
            name="Location A",
        )
        self.location_b = CampusLocation.objects.create(
            school=self.school_b,
            name="Location B",
        )

        self.super_user = self.make_user("model_super_admin")
        self.super_profile = AdminProfile.objects.create(
            user=self.super_user,
            role=AdminProfile.SUPER_ADMIN,
            is_active=True,
        )

        self.school_user = self.make_user("model_school_admin")
        self.school_profile = AdminProfile.objects.create(
            user=self.school_user,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=True,
        )
        self.school_profile.schools.add(self.school_a)

        self.business_user_a = self.make_user("model_business_a")
        self.business_a = BusinessProfile.objects.create(
            user=self.business_user_a,
            name="Business A",
            category=self.category,
            school=self.school_a,
            campus_location=self.location_a,
        )

        self.business_user_b = self.make_user("model_business_b")
        self.business_b = BusinessProfile.objects.create(
            user=self.business_user_b,
            name="Business B",
            category=self.category,
            school=self.school_b,
            campus_location=self.location_b,
        )

        self.product_a = Product.objects.create(
            business=self.business_a,
            name="Product A",
        )
        self.product_b = Product.objects.create(
            business=self.business_b,
            name="Product B",
        )

    def make_user(self, username):
        return User.objects.create_user(
            username=username,
            password="StrongTestPassword!987",
            is_active=True,
            is_staff=True,
        )

    def make_request(self, user):
        request = self.factory.get("/admin/")
        request.user = user
        return request

    def model_admin(self, model):
        return admin.site._registry[model]

    def test_authentication_models_are_not_registered(self):
        for model in (User, Group, TokenProxy):
            with self.subTest(model=model._meta.label):
                self.assertFalse(admin.site.is_registered(model))

    def test_super_admin_can_view_add_and_change_business_data(self):
        request = self.make_request(self.super_user)

        for model in (BusinessProfile, Product, CampusLocation, Category):
            model_admin = self.model_admin(model)
            with self.subTest(model=model._meta.label):
                self.assertTrue(model_admin.has_view_permission(request))
                self.assertTrue(model_admin.has_add_permission(request))
                self.assertTrue(model_admin.has_change_permission(request))
                self.assertFalse(model_admin.has_delete_permission(request))

    def test_school_admin_has_read_only_access_to_business_data(self):
        request = self.make_request(self.school_user)

        for model in (BusinessProfile, Product, CampusLocation):
            model_admin = self.model_admin(model)
            with self.subTest(model=model._meta.label):
                self.assertTrue(model_admin.has_view_permission(request))
                self.assertFalse(model_admin.has_add_permission(request))
                self.assertFalse(model_admin.has_change_permission(request))
                self.assertFalse(model_admin.has_delete_permission(request))

    def test_school_admin_product_filter_does_not_expose_other_businesses(self):
        request = self.make_request(self.school_user)
        model_admin = self.model_admin(Product)

        self.assertNotIn("business", model_admin.get_list_filter(request))

    def test_school_admin_campus_filter_does_not_expose_other_schools(self):
        request = self.make_request(self.school_user)
        model_admin = self.model_admin(CampusLocation)

        self.assertNotIn("school", model_admin.get_list_filter(request))

    def test_school_admin_cannot_view_business_owner_user_field(self):
        request = self.make_request(self.school_user)
        model_admin = self.model_admin(BusinessProfile)

        self.assertNotIn("user", model_admin.get_list_display(request))
        self.assertIn("user", model_admin.get_exclude(request))
        self.assertNotIn("user", model_admin.get_readonly_fields(request))

    def test_school_admin_readonly_fields_cover_all_editable_fields(self):
        request = self.make_request(self.school_user)

        expected_relationships = {
            BusinessProfile: {"category", "school", "campus_location"},
            Product: {"business"},
            CampusLocation: {"school"},
        }

        for model, relationships in expected_relationships.items():
            with self.subTest(model=model._meta.label):
                model_admin = self.model_admin(model)

                actual_readonly = set(
                    model_admin.get_readonly_fields(request)
                )

                expected_readonly = {
                    field.name
                    for field in model._meta.get_fields()
                    if (
                        getattr(field, "editable", False)
                        and not getattr(field, "auto_created", False)
                        and not (
                            model is BusinessProfile
                            and field.name == "user"
                        )
                    )
                }

                self.assertSetEqual(
                    actual_readonly,
                    expected_readonly,
                )

                for relationship in relationships:
                    self.assertIn(relationship, actual_readonly)

        self.assertNotIn(
            "user",
            self.model_admin(BusinessProfile).get_readonly_fields(request),
        )
    def test_school_admin_change_pages_render_without_editable_controls(self):
        self.client.force_login(self.school_user)

        test_records = (
            ("businessprofile", self.business_a, 'name="category"'),
            ("product", self.product_a, 'name="business"'),
            ("campuslocation", self.location_a, 'name="school"'),
        )

        for model_name, obj, forbidden_field in test_records:
            with self.subTest(model=model_name):
                response = self.client.get(
                    self.admin_change_url(model_name, obj)
                )

                self.assertEqual(response.status_code, 200)

                html = response.content.decode("utf-8")

                self.assertNotIn(forbidden_field, html)
    def test_school_admin_relationship_links_respect_destination_permissions(self):
        self.client.force_login(self.school_user)

        cases = (
            (
                "businessprofile",
                self.business_a,
                reverse("admin:users_category_change", args=[self.category.pk]),
                403,
            ),
            (
                "businessprofile",
                self.business_a,
                reverse(
                    "admin:users_campuslocation_change",
                    args=[self.location_a.pk],
                ),
                200,
            ),
            (
                "product",
                self.product_a,
                reverse(
                    "admin:users_businessprofile_change",
                    args=[self.business_a.pk],
                ),
                200,
            ),
        )

        for model_name, obj, destination_url, expected_status in cases:
            with self.subTest(model=model_name, destination=destination_url):
                source_response = self.client.get(
                    self.admin_change_url(model_name, obj)
                )
                self.assertEqual(source_response.status_code, 200)
                self.assertContains(source_response, destination_url)

                destination_response = self.client.get(destination_url)
                self.assertEqual(
                    destination_response.status_code,
                    expected_status,
                )

    def test_school_admin_cannot_open_cross_school_relationship_destination(self):
        self.client.force_login(self.school_user)

        destination_urls = (
            reverse(
                "admin:users_businessprofile_change",
                args=[self.business_b.pk],
            ),
            reverse(
                "admin:users_product_change",
                args=[self.product_b.pk],
            ),
            reverse(
                "admin:users_campuslocation_change",
                args=[self.location_b.pk],
            ),
        )

        for destination_url in destination_urls:
            with self.subTest(destination=destination_url):
                response = self.client.get(destination_url)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response["Location"],
                    reverse("admin:index"),
                )

    def test_super_admin_retains_full_business_filters_and_owner_column(self):
        request = self.make_request(self.super_user)

        self.assertIn(
            "business",
            self.model_admin(Product).get_list_filter(request),
        )
        self.assertIn(
            "school",
            self.model_admin(CampusLocation).get_list_filter(request),
        )
        self.assertIn(
            "user",
            self.model_admin(BusinessProfile).get_list_display(request),
        )

    def test_school_admin_cannot_access_global_categories(self):
        request = self.make_request(self.school_user)
        model_admin = self.model_admin(Category)

        self.assertFalse(model_admin.has_view_permission(request))
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))

    def test_unassigned_school_admin_cannot_access_any_school_data(self):
        unassigned_user = self.make_user("model_unassigned_school_admin")
        AdminProfile.objects.create(
            user=unassigned_user,
            role=AdminProfile.SCHOOL_ADMIN,
            is_active=True,
        )

        request = self.make_request(unassigned_user)

        test_cases = (
            (BusinessProfile, self.business_a),
            (Product, self.product_a),
            (CampusLocation, self.location_a),
        )

        for model, record in test_cases:
            model_admin = self.model_admin(model)

            with self.subTest(model=model._meta.label):
                self.assertFalse(
                    model_admin.get_queryset(request).exists()
                )
                self.assertFalse(
                    model_admin.has_view_permission(request, record)
                )

    def test_school_admin_business_queryset_is_limited_to_assigned_schools(self):
        request = self.make_request(self.school_user)
        queryset = self.model_admin(BusinessProfile).get_queryset(request)

        self.assertQuerySetEqual(
            queryset.order_by("pk"),
            [self.business_a],
        )

    def test_school_admin_product_queryset_is_limited_to_assigned_schools(self):
        request = self.make_request(self.school_user)
        queryset = self.model_admin(Product).get_queryset(request)

        self.assertQuerySetEqual(
            queryset.order_by("pk"),
            [self.product_a],
        )

    def test_school_admin_campus_location_queryset_is_limited_to_assigned_schools(self):
        request = self.make_request(self.school_user)
        queryset = self.model_admin(CampusLocation).get_queryset(request)

        self.assertQuerySetEqual(
            queryset.order_by("pk"),
            [self.location_a],
        )

    def test_school_admin_cannot_view_another_schools_business_by_object(self):
        request = self.make_request(self.school_user)
        model_admin = self.model_admin(BusinessProfile)

        self.assertTrue(model_admin.has_view_permission(request, self.business_a))
        self.assertFalse(model_admin.has_view_permission(request, self.business_b))

    def test_school_admin_cannot_view_another_schools_product_by_object(self):
        request = self.make_request(self.school_user)
        model_admin = self.model_admin(Product)

        self.assertTrue(model_admin.has_view_permission(request, self.product_a))
        self.assertFalse(model_admin.has_view_permission(request, self.product_b))

    def test_super_admin_queryset_includes_all_schools(self):
        request = self.make_request(self.super_user)

        for model, expected in (
            (BusinessProfile, {self.business_a.pk, self.business_b.pk}),
            (Product, {self.product_a.pk, self.product_b.pk}),
            (CampusLocation, {self.location_a.pk, self.location_b.pk}),
        ):
            queryset = self.model_admin(model).get_queryset(request)
            with self.subTest(model=model._meta.label):
                self.assertSetEqual(
                    set(queryset.values_list("pk", flat=True)),
                    expected,
                )

    def test_favorites_and_follows_are_not_registered(self):
        for model in (ProductFavorite, BusinessFollow):
            with self.subTest(model=model._meta.label):
                self.assertFalse(admin.site.is_registered(model))

    def admin_change_url(self, model_name, obj):
        return reverse(
            f"admin:users_{model_name}_change",
            args=[obj.pk],
        )

    def test_school_admin_can_open_assigned_record_detail_pages(self):
        self.client.force_login(self.school_user)

        for model_name, obj in (
            ("businessprofile", self.business_a),
            ("product", self.product_a),
            ("campuslocation", self.location_a),
        ):
            with self.subTest(model=model_name):
                response = self.client.get(
                    self.admin_change_url(model_name, obj)
                )
                self.assertEqual(response.status_code, 200)

    def test_school_admin_cannot_open_other_schools_record_detail_pages(self):
        self.client.force_login(self.school_user)

        for model_name, obj in (
            ("businessprofile", self.business_b),
            ("product", self.product_b),
            ("campuslocation", self.location_b),
        ):
            with self.subTest(model=model_name):
                response = self.client.get(
                    self.admin_change_url(model_name, obj)
                )

                admin_index_url = reverse("admin:index")

                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], admin_index_url)

                redirected_response = self.client.get(response["Location"])
                self.assertEqual(redirected_response.status_code, 200)
                self.assertNotContains(
                    redirected_response,
                    obj.name,
                )

    def test_school_admin_cannot_submit_changes_to_assigned_records(self):
        self.client.force_login(self.school_user)

        url = self.admin_change_url("businessprofile", self.business_a)
        response = self.client.post(url, {})

        self.assertEqual(response.status_code, 403)

    def test_school_admin_cannot_open_global_category_admin(self):
        self.client.force_login(self.school_user)

        response = self.client.get(
            reverse("admin:users_category_changelist")
        )

        self.assertEqual(response.status_code, 403)

    def test_super_admin_can_open_add_and_change_pages(self):
        self.client.force_login(self.super_user)

        for model_name, obj in (
            ("category", self.category),
            ("businessprofile", self.business_a),
            ("product", self.product_a),
            ("campuslocation", self.location_a),
        ):
            with self.subTest(model=model_name):
                add_url = reverse(f"admin:users_{model_name}_add")
                change_url = self.admin_change_url(model_name, obj)

                self.assertEqual(self.client.get(add_url).status_code, 200)
                self.assertEqual(self.client.get(change_url).status_code, 200)

    def test_super_admin_cannot_open_delete_pages(self):
        self.client.force_login(self.super_user)

        for model_name, obj in (
            ("category", self.category),
            ("businessprofile", self.business_a),
            ("product", self.product_a),
            ("campuslocation", self.location_a),
        ):
            with self.subTest(model=model_name):
                delete_url = reverse(
                    f"admin:users_{model_name}_delete",
                    args=[obj.pk],
                )
                response = self.client.get(delete_url)
                self.assertEqual(response.status_code, 403)

    def test_super_admin_has_no_delete_permission_for_registered_models(self):
        request = self.factory.get("/admin/")
        request.user = self.super_user

        for model in (Category, BusinessProfile, Product, CampusLocation):
            with self.subTest(model=model._meta.label):
                model_admin = admin.site._registry[model]
                self.assertFalse(
                    model_admin.has_delete_permission(request)
                )

    def test_school_admin_has_no_delete_permission_for_scoped_models(self):
        request = self.factory.get("/admin/")
        request.user = self.school_user

        for model in (BusinessProfile, Product, CampusLocation):
            with self.subTest(model=model._meta.label):
                model_admin = admin.site._registry[model]
                self.assertFalse(
                    model_admin.has_delete_permission(request)
                )
