from django import forms
from django.contrib import admin
from django.contrib.auth.models import Group, User
from rest_framework.authtoken.models import TokenProxy

from users.models import (
    BusinessFollow,
    BusinessProfile,
    CampusLocation,
    Category,
    Product,
    ProductFavorite,
    UserProfile,
)
from users.permissions import get_active_admin_profile


class BluuBaseRoleModelAdmin(admin.ModelAdmin):
    """
    Django admin permissions controlled by the active BluuBase AdminProfile.

    Super Admin:
        View, add and change permitted records across all schools.

    School Admin:
        View records belonging to assigned schools only.

    Deletion:
        Disabled for every role.
    """

    school_scoped_models = {
        BusinessProfile: "school_id",
        Product: "business__school_id",
        CampusLocation: "school_id",
    }

    def get_admin_profile(self, request):
        return get_active_admin_profile(request.user)

    def is_super_admin(self, request):
        profile = self.get_admin_profile(request)
        return bool(
            profile
            and profile.role == "super_admin"
        )

    def is_school_admin(self, request):
        profile = self.get_admin_profile(request)
        return bool(
            profile
            and profile.role == "school_admin"
        )

    def get_list_filter(self, request):
        filters = list(super().get_list_filter(request))

        if self.is_school_admin(request):
            if self.model is Product:
                filters = [item for item in filters if item != "business"]
            elif self.model is CampusLocation:
                filters = [item for item in filters if item != "school"]

        return tuple(filters)

    def get_list_display(self, request):
        display = list(super().get_list_display(request))

        if self.is_school_admin(request) and self.model is BusinessProfile:
            display = [item for item in display if item != "user"]

        return tuple(display)

    def get_exclude(self, request, obj=None):
        excluded = list(super().get_exclude(request, obj) or ())

        if (
            self.is_school_admin(request)
            and self.model is BusinessProfile
            and "user" not in excluded
        ):
            excluded.append("user")

        return tuple(excluded) if excluded else None

    def has_module_permission(self, request):
        if self.is_super_admin(request):
            return True

        return (
            self.model in self.school_scoped_models
            and self.is_school_admin(request)
        )

    def has_view_permission(self, request, obj=None):
        if self.is_super_admin(request):
            return True

        if not self.is_school_admin(request):
            return False

        if self.model not in self.school_scoped_models:
            return False

        if obj is None:
            return True

        profile = self.get_admin_profile(request)
        school_ids = profile.schools.values_list("pk", flat=True)

        lookup = self.school_scoped_models[self.model]
        school_id = obj

        if "__" in lookup:
            school_id = getattr(obj, "business", None)
            school_id = getattr(school_id, "school_id", None)
        else:
            school_id = getattr(obj, "school_id", None)

        return school_id in school_ids

    def has_add_permission(self, request):
        return self.is_super_admin(request)

    def has_change_permission(self, request, obj=None):
        return self.is_super_admin(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        queryset = super().get_queryset(request)

        if self.is_super_admin(request):
            return queryset

        if not self.is_school_admin(request):
            return queryset.none()

        lookup = self.school_scoped_models.get(self.model)

        if lookup is None:
            return queryset.none()

        profile = self.get_admin_profile(request)
        school_ids = profile.schools.values_list("pk", flat=True)

        return queryset.filter(**{
            lookup.replace("_id", "__in"): school_ids
        })

    def get_readonly_fields(self, request, obj=None):
        if self.is_school_admin(request):
            return tuple(
                field.name
                for field in self.model._meta.get_fields()
                if (
                    getattr(field, "editable", False)
                    and not getattr(field, "auto_created", False)
                    and not (
                        self.model is BusinessProfile
                        and field.name == "user"
                    )
                )
            )

        return super().get_readonly_fields(request, obj)


@admin.register(Category)
class CategoryAdmin(BluuBaseRoleModelAdmin):
    list_display = ("id", "name")


class BusinessProfileAdminForm(forms.ModelForm):
    class Meta:
        model = BusinessProfile
        fields = "__all__"

    def clean(self):
        cleaned_data = super().clean()
        user = cleaned_data.get("user")
        school = cleaned_data.get("school")
        campus_location = cleaned_data.get("campus_location")

        if user is not None and school is not None:
            try:
                user_profile = UserProfile.objects.get(user=user)
            except UserProfile.DoesNotExist:
                self.add_error(
                    "user",
                    "The business owner must have an account profile "
                    "with a selected school.",
                )
            else:
                if user_profile.school_id is None:
                    self.add_error(
                        "user",
                        "The business owner's account must have a school selected.",
                    )
                elif user_profile.school_id != school.pk:
                    self.add_error(
                        "school",
                        "The business school must match the owner's account school.",
                    )

        if (
            school is not None
            and campus_location is not None
            and campus_location.school_id != school.pk
        ):
            self.add_error(
                "campus_location",
                "Choose a campus location belonging to the selected school.",
            )

        return cleaned_data


@admin.register(BusinessProfile)
class BusinessProfileAdmin(BluuBaseRoleModelAdmin):
    form = BusinessProfileAdminForm
    list_display = ("id", "user", "category")
    list_filter = ("category",)


@admin.register(Product)
class ProductAdmin(BluuBaseRoleModelAdmin):
    list_display = ("id", "name", "business", "price", "created_at")
    list_filter = ("business",)


@admin.register(CampusLocation)
class CampusLocationAdmin(BluuBaseRoleModelAdmin):
    list_display = ("id", "name", "school", "is_other")
    list_filter = ("school", "is_other")
    search_fields = ("name", "school__name")


# Engagement records and authentication records are deliberately
# unavailable through the Django admin interface.
for protected_model in (ProductFavorite, BusinessFollow, User, Group, TokenProxy):
    if admin.site.is_registered(protected_model):
        admin.site.unregister(protected_model)
