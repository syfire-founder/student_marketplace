from django.contrib import admin
from .models import BusinessProfile, Category, Product, CampusLocation
from .models import ProductFavorite, BusinessFollow
from .models import AdminProfile, AdminSchoolAssignment

@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("id", "name")


@admin.register(BusinessProfile)
class BusinessProfileAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "category")
    list_filter = ("category",)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "business", "price", "created_at")
    list_filter = ("business",)


admin.site.register(ProductFavorite)
admin.site.register(BusinessFollow)


@admin.register(CampusLocation)
class CampusLocationAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "school", "is_other")
    list_filter = ("school", "is_other")
    search_fields = ("name", "school__name")




@admin.register(AdminProfile)
class AdminProfileAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "role",
        "is_active",
        "created_by",
        "created_at",
    )
    list_filter = ("role", "is_active")
    search_fields = ("user__username", "user__email")


@admin.register(AdminSchoolAssignment)
class AdminSchoolAssignmentAdmin(admin.ModelAdmin):
    list_display = (
        "admin_profile",
        "school",
        "assigned_by",
        "created_at",
    )
    list_filter = ("school",)
    search_fields = (
        "admin_profile__user__username",
        "school__name",
    )
    

# Register your models here.
